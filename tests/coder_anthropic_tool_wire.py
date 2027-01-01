#!/usr/bin/env python3
"""Paired physical wire proof for Anthropic tool_use/tool_result round trips."""
import hashlib, json, os, pathlib, re, shutil, subprocess, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp


def sha256(path): return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def event(obj):
    return ('event: '+obj['type']+'\n'+'data: '+json.dumps(obj,separators=(',',':'))+'\n\n').encode()


def message_start():
    return event({"type":"message_start","message":{"id":"msg_synthetic","type":"message","role":"assistant","model":"synthetic-model","content":[],"stop_reason":None,"usage":{"input_tokens":10,"output_tokens":0}}})


def text_stream(text):
    return b''.join([
        message_start(),
        event({"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}),
        event({"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":text}}),
        event({"type":"content_block_stop","index":0}),
        event({"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":2}}),
        event({"type":"message_stop"}),
    ])


def tool_stream(calls):
    out=[message_start()]
    for index,(tool_id,name,args) in enumerate(calls):
        out.append(event({"type":"content_block_start","index":index,"content_block":{"type":"tool_use","id":tool_id,"name":name,"input":{}}}))
        encoded=json.dumps(args,separators=(',',':'))
        out.append(event({"type":"content_block_delta","index":index,"delta":{"type":"input_json_delta","partial_json":encoded}}))
        out.append(event({"type":"content_block_stop","index":index}))
    out.extend([
        event({"type":"message_delta","delta":{"stop_reason":"tool_use"},"usage":{"output_tokens":5}}),
        event({"type":"message_stop"}),
    ])
    return b''.join(out)


class AnthropicToolHandler(BaseHTTPRequestHandler):
    payloads=[]
    errors=[]
    calls=[]
    lock=threading.Lock()
    def log_message(self,*args): pass
    def do_POST(self):
        try:
            payload=json.loads(self.rfile.read(int(self.headers.get('content-length','0'))))
            with type(self).lock:type(self).payloads.append(payload)
            tool_results=sum(1 for message in payload.get('messages',[]) for block in (message.get('content') if isinstance(message.get('content'),list) else []) if isinstance(block,dict) and block.get('type')=='tool_result')
            if payload.get('tools') and tool_results==0:
                raw=tool_stream(type(self).calls)
            else:
                raw=text_stream('done')
            self.send_response(200)
            self.send_header('content-type','text/event-stream')
            self.send_header('content-length',str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except Exception as exc:
            type(self).errors.append(repr(exc))
            try:self.send_response(500);self.end_headers()
            except Exception:pass


def make_project(root,port):
    project=bp.make_project(root,port)
    cfg=json.loads((project/'crush.json').read_text())
    cfg['providers']['local']['type']='anthropic'
    cfg['providers']['local']['base_url']=f'http://127.0.0.1:{port}'
    (project/'crush.json').write_text(json.dumps(cfg))
    (project/'a.txt').write_text('alpha\nbeta\ngamma\n')
    (project/'b.txt').write_text('one\ntwo\n')
    return project


def normalize_json(value,project,data):
    text=json.dumps(value,sort_keys=True,separators=(',',':'))
    text=text.replace(str(project),'<PROJECT>').replace(str(data),'<DATA>')
    text=re.sub(r'\[REDACTED:([a-z-]+)#[0-9a-f]{6}\]',r'[REDACTED:\1#ID]',text)
    return json.loads(text)


def run_side(binary,root,port):
    root.mkdir(parents=True)
    project=make_project(root,port)
    data=root/'data';data.mkdir()
    env=os.environ.copy();env.update({'CRUSH_DISABLE_METRICS':'1','CRUSH_DISABLE_PROVIDER_AUTO_UPDATE':'1','HTTPS_PROXY':'http://127.0.0.1:1','NO_PROXY':'127.0.0.1,localhost'})
    before=len(AnthropicToolHandler.payloads)
    proc=subprocess.run([binary,'--cwd',str(project),'--data-dir',str(data),'run','-q','x'],cwd=project,env=env,capture_output=True,text=True,timeout=20,stdin=subprocess.DEVNULL)
    payloads=[p for p in AnthropicToolHandler.payloads[before:] if p.get('tools')]
    return proc,payloads,project,data


def main():
    if len(sys.argv)!=3:raise SystemExit('usage: coder_anthropic_tool_wire.py UPSTREAM_BINARY BLOOD_BINARY')
    upstream_bin,blood_bin=sys.argv[1:3]
    root=pathlib.Path(tempfile.mkdtemp(prefix='crush-anthropic-tool-wire-'))
    AnthropicToolHandler.payloads=[];AnthropicToolHandler.errors=[]
    server=ThreadingHTTPServer(('127.0.0.1',0),AnthropicToolHandler);server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    scenarios={
        'single':[('toolu_view','view',{'file_path':'a.txt'})],
        'parallel':[('toolu_view_a','view',{'file_path':'a.txt'}),('toolu_view_b','view',{'file_path':'b.txt'})],
    }
    results={}
    comparisons={'server_errors_empty':True}
    try:
        for name,calls in scenarios.items():
            AnthropicToolHandler.calls=calls
            before=len(AnthropicToolHandler.payloads)
            up_proc,up_payloads,up_project,up_data=run_side(upstream_bin,root/(name+'up'),server.server_port)
            blood_proc,blood_payloads,blood_project,blood_data=run_side(blood_bin,root/(name+'bl'),server.server_port)
            scenario_payloads=AnthropicToolHandler.payloads[before:]
            up_norm=[normalize_json(p,up_project,up_data) for p in up_payloads]
            blood_norm=[normalize_json(p,blood_project,blood_data) for p in blood_payloads]
            second_tool_results=[]
            if len(up_norm)>1:
                second_tool_results=[block for msg in up_norm[1].get('messages',[]) for block in (msg.get('content') if isinstance(msg.get('content'),list) else []) if isinstance(block,dict) and block.get('type')=='tool_result']
            results[name]={
                'upstream':{'returncode':up_proc.returncode,'stdout':up_proc.stdout,'stderr':up_proc.stderr,'payloads':up_norm},
                'blood':{'returncode':blood_proc.returncode,'stdout':blood_proc.stdout,'stderr':blood_proc.stderr,'payloads':blood_norm},
                'tool_result_count':len(second_tool_results),
            }
            comparisons.update({
                name+'_returncodes_zero':up_proc.returncode==0 and blood_proc.returncode==0,
                name+'_stdout_exact':up_proc.stdout==blood_proc.stdout=='done\n',
                name+'_stderr_empty':not up_proc.stderr and not blood_proc.stderr,
                name+'_two_agent_payloads_each':len(up_payloads)==2 and len(blood_payloads)==2,
                name+'_all_decoded_payloads_exact':up_norm==blood_norm,
                name+'_tool_result_count_exact':len(second_tool_results)==len(calls),
                name+'_tool_result_content_is_text_array':bool(second_tool_results and all(isinstance(block.get('content'),list) and block['content'][0].get('type')=='text' for block in second_tool_results)),
                name+'_tool_result_cache_control_present':bool(second_tool_results and ((len(second_tool_results)==2 and second_tool_results[0].get('cache_control') is None and second_tool_results[1].get('cache_control',{}).get('type')=='ephemeral') if name=='parallel' else second_tool_results[-1].get('cache_control',{}).get('type')=='ephemeral')),
            })
    finally:
        server.shutdown();server.server_close();thread.join(3);shutil.rmtree(root,ignore_errors=True)
    comparisons['server_errors_empty']=not AnthropicToolHandler.errors
    artifact={
        'date':'2027-01-01',
        'purpose':'Prove Anthropic tool_use streaming adaptation and tool_result retransmission against exact upstream revision b97e2cce1646ced0bcce9429ddc1ac8035cd56e9.',
        'method':'Paired noninteractive loopback runs in separate equal-shape synthetic projects. The deterministic server streams one Anthropic tool_use block for view in the first scenario and two parallel view blocks in the second, then a text completion after tool results. Complete decoded agent request sequences are compared after normalizing only machine-specific project/data paths.',
        'scope_limitations':['Covers one safe view tool round trip and one measured parallel two-view round trip. Broader parallel ordering/scheduling, malformed input_json_delta, tool media/error outputs, cache warmer/retry behavior, thinking/reasoning, beta/OAuth, and real authenticated Anthropic service behavior remain open.'],
        'upstream_sha256':sha256(upstream_bin),'blood_sha256':sha256(blood_bin),
        'scenarios':results,
        'comparisons':comparisons,'passed':all(comparisons.values()),
    }
    path=pathlib.Path('docs/ux/coder-anthropic-tool-wire-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
    print(json.dumps({'passed':artifact['passed'],'failed':[k for k,v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1

if __name__=='__main__':sys.exit(main())
