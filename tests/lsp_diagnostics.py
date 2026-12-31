#!/usr/bin/env python3
"""End-to-end synthetic LSP diagnostics proof for the Blood Crush binary."""
import json, os, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

FAKE_LSP = r'''#!/usr/bin/env python3
import json, os, sys

def read_message():
    headers = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        name, value = line.decode("ascii").split(":", 1)
        headers[name.lower()] = value.strip()
    length = int(headers.get("content-length", "0"))
    return json.loads(sys.stdin.buffer.read(length))

def write_message(payload):
    raw = json.dumps(payload, separators=(",", ":")).encode()
    sys.stdout.buffer.write(b"Content-Length: " + str(len(raw)).encode() + b"\r\n\r\n" + raw)
    sys.stdout.buffer.flush()

while True:
    msg = read_message()
    if msg is None:
        break
    method = msg.get("method")
    if method == "initialize":
        write_message({"jsonrpc":"2.0","id":msg["id"],"result":{"capabilities":{}}})
    elif method == "textDocument/didOpen":
        uri = msg["params"]["textDocument"]["uri"]
        write_message({"jsonrpc":"2.0","method":"textDocument/publishDiagnostics","params":{"uri":uri,"diagnostics":[{"range":{"start":{"line":0,"character":4},"end":{"line":0,"character":5}},"severity":1,"source":"fake-lsp","message":"synthetic semantic error " + os.environ.get("FAKE_LSP_ENV", "missing") + " cwd " + os.getcwd()}]}})
    elif method == "textDocument/documentSymbol":
        write_message({"jsonrpc":"2.0","id":msg["id"],"result":[{"name":"synthetic_symbol","kind":12,"range":{"start":{"line":0,"character":0},"end":{"line":1,"character":9}},"selectionRange":{"start":{"line":0,"character":4},"end":{"line":0,"character":20}},"children":[{"name":"helper","kind":6,"range":{"start":{"line":1,"character":4},"end":{"line":1,"character":9}},"selectionRange":{"start":{"line":1,"character":4},"end":{"line":1,"character":9}},"children":[]}]}]})
    elif method == "textDocument/prepareCallHierarchy":
        item={"name":"synthetic_symbol","kind":12,"uri":uri,"range":{"start":{"line":0,"character":4},"end":{"line":0,"character":20}},"selectionRange":{"start":{"line":0,"character":4},"end":{"line":0,"character":20}}}
        write_message({"jsonrpc":"2.0","id":msg["id"],"result":[item]})
    elif method == "callHierarchy/incomingCalls":
        uri = "file://" + os.path.join(os.getcwd(), "pkg", "target.py")
        caller={"name":"module","kind":2,"uri":uri,"range":{"start":{"line":3,"character":0},"end":{"line":3,"character":22}},"selectionRange":{"start":{"line":3,"character":6},"end":{"line":3,"character":22}}}
        write_message({"jsonrpc":"2.0","id":msg["id"],"result":[{"from":caller,"fromRanges":[{"start":{"line":3,"character":6},"end":{"line":3,"character":22}}]}]})
    elif method == "callHierarchy/outgoingCalls":
        write_message({"jsonrpc":"2.0","id":msg["id"],"result":[]})
    elif method == "textDocument/rename":
        uri = "file://" + os.path.join(os.getcwd(), "pkg", "target.py")
        edit={"changes":{uri:[{"range":{"start":{"line":0,"character":4},"end":{"line":0,"character":20}},"newText":msg["params"].get("newName","renamed_symbol")},{"range":{"start":{"line":3,"character":6},"end":{"line":3,"character":22}},"newText":msg["params"].get("newName","renamed_symbol")}]}}
        write_message({"jsonrpc":"2.0","id":msg["id"],"result":edit})
    elif method == "textDocument/definition":
        if uri.endswith("sample.py"):
            write_message({"jsonrpc":"2.0","id":msg["id"],"error":{"code":-32602,"message":"no identifier found at position"}})
            continue
        uri = "file://" + os.path.join(os.getcwd(), "pkg", "target.py")
        write_message({"jsonrpc":"2.0","id":msg["id"],"result":[{"uri":uri,"range":{"start":{"line":0,"character":4},"end":{"line":0,"character":20}}}]})
    elif method == "textDocument/references":
        if uri.endswith("sample.py"):
            write_message({"jsonrpc":"2.0","id":msg["id"],"error":{"code":-32602,"message":"no identifier found at position"}})
            continue
        uri = "file://" + os.path.join(os.getcwd(), "pkg", "target.py")
        write_message({"jsonrpc":"2.0","id":msg["id"],"result":[{"uri":uri,"range":{"start":{"line":0,"character":4},"end":{"line":0,"character":20}}},{"uri":uri,"range":{"start":{"line":2,"character":8},"end":{"line":2,"character":20}}}]})
    elif method == "shutdown":
        write_message({"jsonrpc":"2.0","id":msg["id"],"result":None})
    elif method == "exit":
        break
'''

def tool_message(call_id, name, arguments):
    return {"role":"assistant","content":None,"tool_calls":[{"id":call_id,"type":"function","function":{"name":name,"arguments":json.dumps(arguments)}}]}

class MockProvider:
    def __init__(self):
        self.requests=[]; self.errors=[]; self.agent_requests=0; self.done=threading.Event(); self.ready=threading.Event()
    def serve(self):
        outer=self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                try:
                    body=json.loads(self.rfile.read(int(self.headers.get('content-length','0'))))
                    outer.requests.append(body)
                    if not body.get('tools'):
                        msg={"role":"assistant","content":"synthetic-title"}
                        count=0
                    else:
                        outer.agent_requests += 1
                        count=outer.agent_requests
                        if count == 1:
                            msg=tool_message('call_lsp','lsp_diagnostics',{})
                        elif count == 2:
                            assert '<project_diagnostics>' in json.dumps(body), json.dumps(body)
                            assert 'pkg/sample.py' in json.dumps(body), json.dumps(body)
                            msg=tool_message('call_lsp_file','lsp_diagnostics',{'file_path':'pkg/sample.py'})
                        elif count == 3:
                            assert 'synthetic semantic error' in json.dumps(body), json.dumps(body)
                            assert 'fake-lsp' in json.dumps(body), json.dumps(body)
                            assert 'synthetic semantic error injected' in json.dumps(body), json.dumps(body)
                            assert 'pkg/sample.py' in json.dumps(body), json.dumps(body)
                            msg=tool_message('call_lsp_definition','lsp_definition',{'symbol':'synthetic_symbol','path':'pkg'})
                        elif count == 4:
                            assert 'Found 1 definition(s)' in json.dumps(body), json.dumps(body)
                            assert 'pkg/target.py:1' in json.dumps(body), json.dumps(body)
                            msg=tool_message('call_lsp_references','lsp_references',{'symbol':'synthetic_symbol','path':'pkg'})
                        elif count == 5:
                            assert 'Found 2 reference(s) in 1 file(s)' in json.dumps(body), json.dumps(body)
                            assert 'Line 1, Column 5' in json.dumps(body), json.dumps(body)
                            assert 'Line 3, Column 9' in json.dumps(body), json.dumps(body)
                            msg=tool_message('call_lsp_symbols','lsp_symbols',{'file_path':'pkg/target.py'})
                        elif count == 6:
                            assert 'Function synthetic_symbol (line 1)' in json.dumps(body), json.dumps(body)
                            assert 'Method helper (line 2)' in json.dumps(body), json.dumps(body)
                            msg=tool_message('call_lsp_replace','lsp_replace_symbol',{'symbol':'helper','file_path':'pkg/target.py','replacement':'    replaced = True','action':'replace'})
                        elif count == 7:
                            assert "Replaced symbol 'helper'" in json.dumps(body), json.dumps(body)
                            assert '(lines 2-2)' in json.dumps(body), json.dumps(body)
                            msg=tool_message('call_lsp_hierarchy','lsp_call_hierarchy',{'symbol':'synthetic_symbol','direction':'incoming','path':'pkg'})
                        elif count == 8:
                            assert "Call hierarchy for 'synthetic_symbol':" in json.dumps(body), json.dumps(body)
                            assert '1 caller(s)' in json.dumps(body), json.dumps(body)
                            assert 'pkg/target.py:4' in json.dumps(body), json.dumps(body)
                            msg=tool_message('call_lsp_rename','lsp_rename',{'symbol':'synthetic_symbol','new_name':'renamed_symbol','path':'pkg'})
                        elif count == 9:
                            assert "Renamed 'synthetic_symbol' to 'renamed_symbol' in 1 file(s)" in json.dumps(body), json.dumps(body)
                            msg={"role":"assistant","content":"lsp-complete"}
                        else:
                            raise AssertionError('unexpected request')
                    response={"id":"chatcmpl-x","object":"chat.completion","created":1,"model":body['model'],"choices":[{"index":0,"message":msg,"finish_reason":"stop"}],"usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}}
                    raw=json.dumps(response).encode()
                    self.send_response(200); self.send_header('content-type','application/json'); self.send_header('content-length',str(len(raw))); self.end_headers(); self.wfile.write(raw)
                    if body.get('tools') and count == 9: outer.done.set()
                except Exception as exc:
                    outer.errors.append(repr(exc)); outer.done.set()
                    raw=json.dumps({'error':{'message':repr(exc)}}).encode()
                    self.send_response(500); self.send_header('content-length',str(len(raw))); self.end_headers(); self.wfile.write(raw)
            def log_message(self,*args): pass
        self.server=HTTPServer(('127.0.0.1',0),Handler); self.port=self.server.server_port; self.ready.set()
        while not self.done.is_set(): self.server.handle_request()
        self.server.server_close()

def main():
    binary=pathlib.Path(sys.argv[1] if len(sys.argv)>1 else '/tmp/crush-blood-dev').resolve()
    tmp=pathlib.Path(tempfile.mkdtemp(prefix='crush-lsp-synthetic-'))
    try:
        project,data,config=tmp/'project',tmp/'data',tmp/'config'
        project.mkdir(); data.mkdir(); config.mkdir()
        (project/'pkg').mkdir(); (project/'pkg'/'sample.py').write_text('def broken(:\n    synthetic_symbol = 1\n')
        (project/'pkg'/'target.py').write_text('def synthetic_symbol():\n    pass\n\nuse = synthetic_symbol\n')
        fake=project/'fake_lsp.py'; fake.write_text(FAKE_LSP); fake.chmod(0o755)
        provider=MockProvider(); thread=threading.Thread(target=provider.serve,daemon=True); thread.start(); provider.ready.wait(5)
        (project/'lsp-root.marker').write_text('root')
        (project/'crush.json').write_text(json.dumps({
            'providers': {'local': {'type':'openai-compat','base_url':f'http://127.0.0.1:{provider.port}/v1','api_key':'synthetic','models':[{'id':'synthetic-model'}]}},
            'models': {'large': {'provider':'local','model':'synthetic-model'}},
            'lsp': {'fake': {'command':'python3','args':[str(fake)],'filetypes':['py'],'root_markers':['lsp-root.marker'],'timeout':5,'env':{'FAKE_LSP_ENV':'injected'}}},
            'options': {'enabled_tools': ['lsp_definition', 'lsp_references', 'lsp_symbols', 'lsp_replace_symbol', 'lsp_call_hierarchy', 'lsp_rename']},
        }))
        env=os.environ.copy(); env['CRUSH_DATA_DIR']=str(data); env['CRUSH_CONFIG_DIR']=str(config)
        started=time.perf_counter()
        proc=subprocess.run([str(binary),'--cwd',str(project),'--data-dir',str(data),'run','--yolo','check diagnostics'],text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env,timeout=30)
        wall_ms=round((time.perf_counter()-started)*1000,3)
        thread.join(8)
        checks={
            'root_marker_workspace':str(project) in json.dumps(provider.requests),
            'exit_zero':proc.returncode==0,
            'final_answer':'lsp-complete' in proc.stdout,
            'nine_agent_requests':provider.agent_requests==9,
            'rename_written':'def renamed_symbol():' in (project/'pkg'/'target.py').read_text() and 'use = renamed_symbol' in (project/'pkg'/'target.py').read_text(),
            'replacement_written':'    replaced = True' in (project/'pkg'/'target.py').read_text(),
            'mock_errors_empty':not provider.errors,
        }
        report={'scenario':'lsp_diagnostics','passed':all(checks.values()),'checks':checks,'raw':{'wall_ms':wall_ms,'stdout':proc.stdout,'stderr':proc.stderr,'provider_errors':provider.errors,'agent_requests':provider.agent_requests,'request_count':len(provider.requests),'final_wire_messages':provider.requests[-1].get('messages',[]) if provider.requests else []}}
        print(json.dumps(report,indent=2,sort_keys=True))
        return 0 if report['passed'] else 1
    finally:
        shutil.rmtree(tmp,ignore_errors=True)
if __name__=='__main__': raise SystemExit(main())
