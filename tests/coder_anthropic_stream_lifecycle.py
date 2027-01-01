#!/usr/bin/env python3
"""Paired physical proof for Anthropic stream terminal/retry/finish lifecycle."""
import hashlib, json, os, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_tool_wire as cw


def sha256(path): return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def has_tool_result(payload):
    return any(
        isinstance(message.get('content'), list) and any(
            isinstance(block, dict) and block.get('type') == 'tool_result'
            for block in message['content']
        )
        for message in payload.get('messages', [])
    )


def single_tool_stream(partial=None, close_block=True, reason='tool_use', include_reason=True, include_stop=True):
    out = [
        cw.message_start(),
        cw.event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':'toolu_view','name':'view','input':{}}}),
    ]
    if partial is None:
        partial = json.dumps({'file_path':'a.txt'}, separators=(',',':'))
    out.append(cw.event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':partial}}))
    if close_block:
        out.append(cw.event({'type':'content_block_stop','index':0}))
    if include_reason:
        out.append(cw.event({'type':'message_delta','delta':{'stop_reason':reason},'usage':{'output_tokens':5}}))
    if include_stop:
        out.append(cw.event({'type':'message_stop'}))
    return b''.join(out)


def partial_text_stream(text, include_stop=False):
    out = [
        cw.message_start(),
        cw.event({'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}}),
        cw.event({'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':text}}),
        cw.event({'type':'content_block_stop','index':0}),
        cw.event({'type':'message_delta','delta':{'stop_reason':'end_turn'},'usage':{'output_tokens':3}}),
    ]
    if include_stop:
        out.append(cw.event({'type':'message_stop'}))
    return b''.join(out)


def text_then_tool_stream():
    return b''.join([
        cw.message_start(),
        cw.event({'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}}),
        cw.event({'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':'one'}}),
        cw.event({'type':'content_block_stop','index':0}),
        cw.event({'type':'content_block_start','index':1,'content_block':{'type':'tool_use','id':'toolu_view','name':'view','input':{}}}),
        cw.event({'type':'content_block_delta','index':1,'delta':{'type':'input_json_delta','partial_json':'{"file_path":"a.txt"}'}}),
        cw.event({'type':'content_block_stop','index':1}),
        cw.event({'type':'message_delta','delta':{'stop_reason':'tool_use'},'usage':{'output_tokens':5}}),
        cw.event({'type':'message_stop'}),
    ])


class Handler(BaseHTTPRequestHandler):
    payloads = []
    errors = []
    scenario = ''
    tool_requests = 0
    lock = threading.Lock()

    def log_message(self, *args): pass

    def do_POST(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get('content-length','0'))))
            with type(self).lock:
                type(self).payloads.append(payload)
                if payload.get('tools'):
                    type(self).tool_requests += 1
                    tool_index = type(self).tool_requests
                else:
                    tool_index = 0
            if not payload.get('tools'):
                raw = cw.text_stream('title')
            elif has_tool_result(payload):
                raw = cw.text_stream('\n\n  end' if self.scenario == 'multimessage_whitespace' else 'done')
            elif self.scenario == 'missing_message_stop' and tool_index == 1:
                raw = single_tool_stream(include_stop=False)
            elif self.scenario == 'missing_stop_reason' and tool_index == 1:
                raw = single_tool_stream(include_reason=False)
            elif self.scenario == 'malformed_missing_close':
                raw = single_tool_stream(partial='{"file_path":"a.txt"')
            elif self.scenario == 'truncated_string':
                raw = single_tool_stream(partial='{"file_path":"a.t')
            elif self.scenario == 'empty_args':
                raw = single_tool_stream(partial='')
            elif self.scenario == 'max_tokens_open_tool':
                raw = single_tool_stream(close_block=False, reason='max_tokens')
            elif self.scenario == 'partial_text_retry':
                raw = partial_text_stream('he') if tool_index == 1 else partial_text_stream('hello', include_stop=True)
            elif self.scenario == 'replacement_text_retry':
                raw = partial_text_stream('abc') if tool_index == 1 else partial_text_stream('xy', include_stop=True)
            elif self.scenario == 'multimessage_whitespace':
                raw = text_then_tool_stream()
            else:
                raw = cw.tool_stream([('toolu_view','view',{'file_path':'a.txt'})])
            self.send_response(200)
            self.send_header('content-type','text/event-stream')
            self.send_header('content-length',str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except Exception as exc:
            type(self).errors.append(repr(exc))
            try:
                self.send_response(500); self.end_headers()
            except Exception:
                pass


def make_project(root, port):
    project = bp.make_project(root, port)
    cfg = json.loads((project/'crush.json').read_text())
    cfg['providers']['local']['type'] = 'anthropic'
    cfg['providers']['local']['base_url'] = f'http://127.0.0.1:{port}'
    (project/'crush.json').write_text(json.dumps(cfg))
    (project/'a.txt').write_text('alpha\nbeta\ngamma\n')
    return project


def normalize_json(value, project, data):
    text = json.dumps(value, sort_keys=True, separators=(',',':'))
    text = text.replace(str(project), '<PROJECT>').replace(str(data), '<DATA>')
    text = re.sub(r'\[REDACTED:([a-z-]+)#[0-9a-f]{6}\]', r'[REDACTED:\1#ID]', text)
    return json.loads(text)


def run_side(binary, root, port):
    root.mkdir(parents=True)
    project = make_project(root, port)
    data = root/'data'; data.mkdir()
    env = os.environ.copy()
    env.update({'CRUSH_DISABLE_METRICS':'1','CRUSH_DISABLE_PROVIDER_AUTO_UPDATE':'1','HTTPS_PROXY':'http://127.0.0.1:1','NO_PROXY':'127.0.0.1,localhost'})
    before = len(Handler.payloads)
    started = time.monotonic()
    proc = subprocess.run([binary,'--cwd',str(project),'--data-dir',str(data),'run','-q','x'], cwd=project, env=env, capture_output=True, text=True, timeout=35, stdin=subprocess.DEVNULL)
    duration = time.monotonic()-started
    payloads = [p for p in Handler.payloads[before:] if p.get('tools')]
    return proc, payloads, project, data, duration


def payload_kinds(payloads):
    rows=[]
    for payload in payloads:
        kinds=[]
        for message in payload.get('messages',[]):
            content=message.get('content')
            if isinstance(content,list):
                kinds.extend(block.get('type') for block in content if isinstance(block,dict))
            else:
                kinds.append('text')
        rows.append(kinds)
    return rows


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: coder_anthropic_stream_lifecycle.py UPSTREAM_BINARY BLOOD_BINARY')
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix='crush-anthropic-stream-lifecycle-'))
    Handler.payloads=[]; Handler.errors=[]
    server = ThreadingHTTPServer(('127.0.0.1',0), Handler); server.daemon_threads=True
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    scenarios = [
        'missing_message_stop',
        'missing_stop_reason',
        'malformed_missing_close',
        'truncated_string',
        'empty_args',
        'max_tokens_open_tool',
        'partial_text_retry',
        'replacement_text_retry',
        'multimessage_whitespace',
    ]
    results={}
    comparisons={'server_errors_empty':True}
    try:
        for scenario in scenarios:
            Handler.scenario = scenario
            Handler.tool_requests = 0
            up_proc,up_payloads,up_project,up_data,up_duration = run_side(upstream_bin, root/(scenario+'up'), server.server_port)
            Handler.tool_requests = 0
            blood_proc,blood_payloads,blood_project,blood_data,blood_duration = run_side(blood_bin, root/(scenario+'bl'), server.server_port)
            up_norm=[normalize_json(p,up_project,up_data) for p in up_payloads]
            blood_norm=[normalize_json(p,blood_project,blood_data) for p in blood_payloads]
            kinds=payload_kinds(up_norm)
            initial_count=sum(1 for row in kinds if 'tool_result' not in row)
            result_count=sum(1 for row in kinds if 'tool_result' in row)
            results[scenario]={
                'upstream':{'returncode':up_proc.returncode,'stdout':up_proc.stdout,'stderr':up_proc.stderr,'payloads':up_norm,'duration_seconds':up_duration},
                'blood':{'returncode':blood_proc.returncode,'stdout':blood_proc.stdout,'stderr':blood_proc.stderr,'payloads':blood_norm,'duration_seconds':blood_duration},
                'initial_payload_count':initial_count,
                'tool_result_payload_count':result_count,
            }
            comparisons.update({
                scenario+'_returncodes_zero':up_proc.returncode==0 and blood_proc.returncode==0,
                scenario+'_stdout_exact':up_proc.stdout==blood_proc.stdout,
                scenario+'_stderr_empty':not up_proc.stderr and not blood_proc.stderr,
                scenario+'_all_decoded_payloads_exact':up_norm==blood_norm,
                scenario+'_payload_count_exact':len(up_norm)==len(blood_norm),
            })
            if scenario.startswith('missing_'):
                comparisons[scenario+'_retried_after_incomplete_stream']=initial_count==2 and result_count==1
                comparisons[scenario+'_upstream_backoff_measured']=3.5 <= up_duration <= 8.5
                comparisons[scenario+'_blood_backoff_measured']=3.5 <= blood_duration <= 8.5
                comparisons[scenario+'_stdout_done']=up_proc.stdout==blood_proc.stdout=='done\n'
            elif scenario == 'max_tokens_open_tool':
                comparisons[scenario+'_truncates_before_tool_execution']=initial_count==1 and result_count==0
                comparisons[scenario+'_stdout_newline_exact']=up_proc.stdout==blood_proc.stdout=='\n'
            elif scenario == 'partial_text_retry':
                comparisons[scenario+'_retried_after_incomplete_stream']=initial_count==2 and result_count==0
                comparisons[scenario+'_upstream_backoff_measured']=3.5 <= up_duration <= 8.5
                comparisons[scenario+'_blood_backoff_measured']=3.5 <= blood_duration <= 8.5
                comparisons[scenario+'_stdout_retry_reset_exact']=up_proc.stdout==blood_proc.stdout=='hello\n'
            elif scenario == 'replacement_text_retry':
                comparisons[scenario+'_retried_after_incomplete_stream']=initial_count==2 and result_count==0
                comparisons[scenario+'_upstream_backoff_measured']=3.5 <= up_duration <= 8.5
                comparisons[scenario+'_blood_backoff_measured']=3.5 <= blood_duration <= 8.5
                comparisons[scenario+'_stdout_replacement_exact']=up_proc.stdout==blood_proc.stdout=='abc\nxy\n'
            elif scenario == 'multimessage_whitespace':
                comparisons[scenario+'_no_retry_needed']=initial_count==1 and result_count==1
                comparisons[scenario+'_stdout_whitespace_exact']=up_proc.stdout==blood_proc.stdout=='one\n\n  end\n'
            else:
                comparisons[scenario+'_no_retry_needed']=initial_count==1 and result_count==1
                comparisons[scenario+'_stdout_done']=up_proc.stdout==blood_proc.stdout=='done\n'
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root,ignore_errors=True)
    comparisons['server_errors_empty']=not Handler.errors
    artifact={
        'date':'2027-01-01',
        'purpose':'Prove Anthropic stream terminal-signal retry, malformed tool-input repair interaction, max_tokens open-tool finish mapping, and answer-printer whitespace/replacement lifecycle against exact upstream revision b97e2cce1646ced0bcce9429ddc1ac8035cd56e9.',
        'method':'Paired noninteractive loopback runs in separate equal-shape synthetic projects. The deterministic server emits correct event:/data: SSE frames with scenario-controlled missing terminal signals, malformed input_json_delta payloads, a max_tokens stream that ends before content_block_stop, and text-plus-tool multi-message whitespace. Complete decoded tool-bearing request sequences are compared after normalizing only machine-specific project/data paths.',
        'scope_limitations':['Covers deterministic noninteractive CLI streams only. UI retry notices and interactive reset breadth beyond the newly wired stream-reset event, auth refresh, retry exhaustion wording, cancellation during retry, provider-specific headers on stream errors, thinking/reasoning blocks, beta/OAuth, broader parallel scheduling, and real authenticated Anthropic behavior remain open.'],
        'upstream_sha256':sha256(upstream_bin),'blood_sha256':sha256(blood_bin),
        'scenarios':results,
        'comparisons':comparisons,'passed':all(comparisons.values()),
    }
    path=pathlib.Path('docs/ux/coder-anthropic-stream-lifecycle-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
    print(json.dumps({'passed':artifact['passed'],'failed':[k for k,v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1

if __name__=='__main__': sys.exit(main())
