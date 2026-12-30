#!/usr/bin/env python3
"""Synthetic auto-discovered LSP server test; loopback/local processes only."""
import json, os, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from mock_edit_test_resume import sse_response_body, tool_message

FAKE_PYLSP = r'''#!/usr/bin/env python3
import json, sys

def read_message():
    headers={}
    while True:
        line=sys.stdin.buffer.readline()
        if not line: return None
        if line in (b"\r\n",b"\n"): break
        k,v=line.decode().split(":",1); headers[k.lower()]=v.strip()
    length=int(headers.get("content-length","0"))
    if not length: return None
    return json.loads(sys.stdin.buffer.read(length))

def write(payload):
    raw=json.dumps(payload,separators=(",",":")).encode()
    sys.stdout.buffer.write(b"Content-Length: "+str(len(raw)).encode()+b"\r\n\r\n"+raw); sys.stdout.buffer.flush()

while True:
    msg=read_message()
    if msg is None: break
    method=msg.get("method")
    if method=="initialize": write({"jsonrpc":"2.0","id":msg["id"],"result":{"capabilities":{}}})
    elif method=="textDocument/didOpen":
        uri=msg["params"]["textDocument"]["uri"]
        write({"jsonrpc":"2.0","method":"textDocument/publishDiagnostics","params":{"uri":uri,"diagnostics":[{"range":{"start":{"line":0,"character":1},"end":{"line":0,"character":2}},"severity":1,"source":"auto-pylsp","message":"auto discovered diagnostic"}]}})
    elif method=="shutdown": write({"jsonrpc":"2.0","id":msg["id"],"result":None})
    elif method=="exit": break
'''

class Provider:
    def __init__(self): self.requests=[]; self.errors=[]; self.agent_requests=0; self.done=threading.Event(); self.ready=threading.Event()
    def serve(self):
        outer=self
        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                try:
                    body=json.loads(self.rfile.read(int(self.headers.get('content-length','0')))); outer.requests.append(body)
                    if body.get('tools'):
                        outer.agent_requests+=1; count=outer.agent_requests
                        if count==1: msg=tool_message('auto_lsp','lsp_diagnostics',{'file_path':'sample.py'})
                        elif count==2:
                            text=json.dumps(body)
                            assert 'auto discovered diagnostic' in text,text
                            assert 'auto-pylsp' in text,text
                            msg={'role':'assistant','content':'auto-lsp-complete'}
                        else: raise AssertionError('unexpected request')
                    else: count=0; msg={'role':'assistant','content':'title'}
                    raw=sse_response_body(msg,body['model'],count)
                    self.send_response(200); self.send_header('content-type','text/event-stream'); self.send_header('content-length',str(len(raw))); self.end_headers(); self.wfile.write(raw)
                    if count==2: outer.done.set()
                except Exception as exc:
                    outer.errors.append(repr(exc)); outer.done.set()
                    raw=json.dumps({'error':{'message':repr(exc)}}).encode(); self.send_response(500); self.send_header('content-length',str(len(raw))); self.end_headers(); self.wfile.write(raw)
            def log_message(self,*args): pass
        self.server=HTTPServer(('127.0.0.1',0),H); self.port=self.server.server_port; self.ready.set()
        while not self.done.is_set(): self.server.handle_request()
        self.server.server_close()

def main():
    binary=pathlib.Path(sys.argv[1] if len(sys.argv)>1 else '/tmp/crush-blood-dev').resolve()
    tmp=pathlib.Path(tempfile.mkdtemp(prefix='crush-lsp-autodiscovery-'))
    try:
        project,data,bin_dir=tmp/'project',tmp/'data',tmp/'bin'
        project.mkdir(); data.mkdir(); bin_dir.mkdir()
        (project/'sample.py').write_text('x = 1\n'); (project/'.git').mkdir()
        fake=bin_dir/'pylsp'; fake.write_text(FAKE_PYLSP); fake.chmod(0o755)
        provider=Provider(); thread=threading.Thread(target=provider.serve,daemon=True); thread.start(); provider.ready.wait(5)
        (project/'crush.json').write_text(json.dumps({
            'providers': {'local': {'type':'openai-compat','base_url':f'http://127.0.0.1:{provider.port}/v1','api_key':'synthetic','models':[{'id':'synthetic-model'}]}},
            'models': {'large': {'provider':'local','model':'synthetic-model'}},
        }))
        env=os.environ.copy(); env['CRUSH_DATA_DIR']=str(data); env['PATH']=str(bin_dir)+os.pathsep+env.get('PATH','')
        started=time.perf_counter()
        proc=subprocess.run([str(binary),'--cwd',str(project),'--data-dir',str(data),'run','--yolo','check auto lsp'],text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env,timeout=30)
        thread.join(8)
        checks={'exit_zero':proc.returncode==0,'final_answer':'auto-lsp-complete' in proc.stdout,'two_agent_requests':provider.agent_requests==2,'mock_errors_empty':not provider.errors}
        report={'scenario':'lsp_autodiscovery','passed':all(checks.values()),'checks':checks,'raw':{'wall_ms':round((time.perf_counter()-started)*1000,3),'stdout':proc.stdout,'stderr':proc.stderr,'provider_errors':provider.errors,'agent_requests':provider.agent_requests,'final_wire_messages':provider.requests[-1].get('messages',[]) if provider.requests else []}}
        print(json.dumps(report,indent=2,sort_keys=True)); return 0 if report['passed'] else 1
    finally: shutil.rmtree(tmp,ignore_errors=True)
if __name__=='__main__': raise SystemExit(main())
