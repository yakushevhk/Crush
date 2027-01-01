#!/usr/bin/env python3
"""Paired wire proof for job_kill empty/unknown/already-exited edge lifecycle."""
import hashlib, json, os, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_tool_wire as cw


def sha256(path): return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class Handler(BaseHTTPRequestHandler):
    payloads=[];errors=[];scenario='';lock=threading.Lock()
    def log_message(self,*args): pass
    def do_POST(self):
        try:
            payload=json.loads(self.rfile.read(int(self.headers.get('content-length','0'))))
            with type(self).lock:type(self).payloads.append(payload)
            tool_results=sum(1 for message in payload.get('messages',[]) for block in (message.get('content') if isinstance(message.get('content'),list) else []) if isinstance(block,dict) and block.get('type')=='tool_result')
            scenario=type(self).scenario
            raw=cw.text_stream('done')
            if payload.get('tools') and tool_results==0:
                if scenario=='missing': raw=cw.tool_stream([('toolu_missing','job_kill',{})])
                elif scenario=='empty': raw=cw.tool_stream([('toolu_empty','job_kill',{'shell_id':''})])
                elif scenario=='unknown': raw=cw.tool_stream([('toolu_unknown','job_kill',{'shell_id':'999'})])
                elif scenario=='exited': raw=cw.tool_stream([('toolu_start','bash',{'command':'python3 quickjob.py','description':'Quick job','run_in_background':True})])
            elif payload.get('tools') and scenario=='exited' and tool_results==1:
                time.sleep(2.0)
                raw=cw.tool_stream([('toolu_kill_exited','job_kill',{'shell_id':'001'})])
            self.send_response(200);self.send_header('content-type','text/event-stream');self.send_header('content-length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        except Exception as exc:
            type(self).errors.append(repr(exc))
            try:self.send_response(500);self.end_headers()
            except Exception:pass


def make_project(root,port):
    project=cw.make_project(root,port)
    cfg=json.loads((project/'crush.json').read_text())
    cfg['permissions']={'safe_commands':['python3 quickjob.py']}
    (project/'crush.json').write_text(json.dumps(cfg))
    (project/'quickjob.py').write_text('import pathlib, time\nprint("quick-start", flush=True)\ntime.sleep(1.5)\npathlib.Path("quick-done").write_text("yes")\n')
    return project


def normalize_json(value,project,data):
    text=json.dumps(value,sort_keys=True,separators=(',',':'))
    text=text.replace(str(project),'<PROJECT>').replace(str(data),'<DATA>')
    text=re.sub(r'\[REDACTED:([a-z-]+)#[0-9a-f]{6}\]',r'[REDACTED:\1#ID]',text)
    return json.loads(text)


def run_side(binary,root,port,scenario):
    root.mkdir(parents=True)
    project=make_project(root,port)
    data=root/'data';data.mkdir()
    env=os.environ.copy();env.update({'CRUSH_DISABLE_METRICS':'1','CRUSH_DISABLE_PROVIDER_AUTO_UPDATE':'1','HTTPS_PROXY':'http://127.0.0.1:1','NO_PROXY':'127.0.0.1,localhost'})
    before=len(Handler.payloads)
    proc=subprocess.run([binary,'--cwd',str(project),'--data-dir',str(data),'run','-q','x'],cwd=project,env=env,capture_output=True,text=True,timeout=25,stdin=subprocess.DEVNULL)
    payloads=[p for p in Handler.payloads[before:] if p.get('tools')]
    return proc,payloads,project,data


def tool_results(payload):
    return [block for msg in payload.get('messages',[]) for block in (msg.get('content') if isinstance(msg.get('content'),list) else []) if isinstance(block,dict) and block.get('type')=='tool_result']


def last_tool_result(payloads):
    for payload in reversed(payloads):
        found = tool_results(payload)
        if found:
            return found[-1]
    return {}


def main():
    if len(sys.argv)!=3:raise SystemExit('usage: coder_job_kill_edge_wire.py UPSTREAM_BINARY BLOOD_BINARY')
    upstream_bin,blood_bin=sys.argv[1:3]
    root=pathlib.Path(tempfile.mkdtemp(prefix='crush-job-kill-edge-wire-'))
    Handler.payloads=[];Handler.errors=[]
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    results={};comparisons={'server_errors_empty':True}
    try:
        for scenario in ('missing','empty','unknown','exited'):
            Handler.scenario=scenario
            up_proc,up_payloads,up_project,up_data=run_side(upstream_bin,root/(scenario+'up'),server.server_port,scenario)
            blood_proc,blood_payloads,blood_project,blood_data=run_side(blood_bin,root/(scenario+'bl'),server.server_port,scenario)
            up_norm=[normalize_json(p,up_project,up_data) for p in up_payloads]
            blood_norm=[normalize_json(p,blood_project,blood_data) for p in blood_payloads]
            expected_count=3 if scenario=='exited' else 2
            up_last=last_tool_result(up_norm)
            blood_last=last_tool_result(blood_norm)
            results[scenario]={
                'upstream':{'returncode':up_proc.returncode,'stdout':up_proc.stdout,'stderr':up_proc.stderr,'payloads':up_norm,'quick_done':(up_project/'quick-done').exists()},
                'blood':{'returncode':blood_proc.returncode,'stdout':blood_proc.stdout,'stderr':blood_proc.stderr,'payloads':blood_norm,'quick_done':(blood_project/'quick-done').exists()},
                'upstream_last_tool_result':up_last,
                'blood_last_tool_result':blood_last,
            }
            comparisons.update({
                scenario+'_returncodes_zero':up_proc.returncode==0 and blood_proc.returncode==0,
                scenario+'_stdout_exact':up_proc.stdout==blood_proc.stdout=='done\n',
                scenario+'_stderr_empty':not up_proc.stderr and not blood_proc.stderr,
                scenario+'_payload_count_exact':len(up_norm)==expected_count and len(blood_norm)==expected_count,
                scenario+'_all_decoded_payloads_exact':up_norm==blood_norm,
                scenario+'_last_tool_result_exact':up_last==blood_last,
            })
            if scenario=='exited':
                comparisons[scenario+'_quick_completed_both']=(up_project/'quick-done').exists() and (blood_project/'quick-done').exists()
                comparisons[scenario+'_kill_success_text']=up_last.get('content',[{}])[0].get('text')=='Background shell 001 terminated successfully' and not up_last.get('is_error')
    finally:
        server.shutdown();server.server_close();thread.join(3);shutil.rmtree(root,ignore_errors=True)
    comparisons['server_errors_empty']=not Handler.errors
    artifact={
        'date':'2027-01-01',
        'purpose':'Prove job_kill missing/empty/unknown shell-ID validation and already-exited-shell success/forgetting lifecycle against exact upstream revision b97e2cce1646ced0bcce9429ddc1ac8035cd56e9.',
        'method':'Paired noninteractive loopback Anthropic runs in equal synthetic projects. Missing, empty, and unknown shell IDs are streamed directly as job_kill tool calls. In the exited scenario the first response starts a short safe background job that outlives the upstream one-second fast-failure window; the server waits two seconds before issuing job_kill so the process has already exited naturally. Complete decoded request sequences, process exit status/stdout/stderr, final tool_result blocks, and filesystem completion markers are compared after normalizing only machine-specific project/data paths and redaction IDs.',
        'scope_limitations':['Covers noninteractive single-job edge cases. Interactive transcript rendering for these rows, foreign-session scope, foreground unreachable shells, repeated kill during still-exiting timeout, process-cap/retention, concurrent jobs, job reports, cancellation races, and pixel parity remain open.'],
        'upstream_sha256':sha256(upstream_bin),'blood_sha256':sha256(blood_bin),
        'scenarios':results,'comparisons':comparisons,'passed':all(comparisons.values()),
    }
    path=pathlib.Path('docs/ux/coder-job-kill-edge-wire-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
    print(json.dumps({'passed':artifact['passed'],'failed':[k for k,v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1

if __name__=='__main__':sys.exit(main())
