#!/usr/bin/env python3
"""Paired wire proof for job_output without shell_id listing running/exited jobs."""
import hashlib, json, os, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import coder_anthropic_tool_wire as cw

UPSTREAM_SHA='b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'

def sha256(path): return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

class Handler(BaseHTTPRequestHandler):
    payloads=[];errors=[]
    def log_message(self,*args): pass
    def do_POST(self):
        try:
            payload=json.loads(self.rfile.read(int(self.headers.get('content-length','0'))))
            type(self).payloads.append(payload)
            count=sum(1 for message in payload.get('messages',[]) for block in (message.get('content') if isinstance(message.get('content'),list) else []) if isinstance(block,dict) and block.get('type')=='tool_result')
            if payload.get('tools') and count==0:
                raw=cw.tool_stream([('toolu_long','bash',{'command':'python3 listlong.py','description':'Long job','run_in_background':True})])
            elif payload.get('tools') and count==1:
                raw=cw.tool_stream([('toolu_quick','bash',{'command':'python3 listquick.py','description':'','run_in_background':True})])
            elif payload.get('tools') and count==2:
                time.sleep(2.0)
                raw=cw.tool_stream([('toolu_list','job_output',{})])
            else:
                raw=cw.text_stream('done')
            self.send_response(200);self.send_header('content-type','text/event-stream');self.send_header('content-length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        except Exception as exc:
            type(self).errors.append(repr(exc))
            try:self.send_response(500);self.end_headers()
            except Exception:pass


def make_project(root,port):
    project=cw.make_project(root,port)
    cfg=json.loads((project/'crush.json').read_text())
    cfg['permissions']={'safe_commands':['python3 listlong.py','python3 listquick.py']}
    (project/'crush.json').write_text(json.dumps(cfg))
    (project/'listlong.py').write_text('import time\nprint("long-start", flush=True)\ntime.sleep(10)\n')
    (project/'listquick.py').write_text('import pathlib,time\nprint("quick-start", flush=True)\ntime.sleep(1.5)\npathlib.Path("quick-done").write_text("yes")\n')
    return project


def normalize_text(text):
    text=re.sub(r'running for [0-9]+s','running for <n>s',text)
    text=re.sub(r'after [0-9]+s','after <n>s',text)
    return text


def normalize(value,project,data):
    if isinstance(value,str): return normalize_text(value.replace(str(project),'<PROJECT>').replace(str(data),'<DATA>'))
    if isinstance(value,list): return [normalize(v,project,data) for v in value]
    if isinstance(value,dict): return {k:normalize(v,project,data) for k,v in value.items()}
    return value


def run_side(binary,root,port):
    root.mkdir(parents=True)
    project=make_project(root,port)
    data=root/'data';data.mkdir()
    env=os.environ.copy();env.update({'CRUSH_DISABLE_METRICS':'1','CRUSH_DISABLE_PROVIDER_AUTO_UPDATE':'1','HTTPS_PROXY':'http://127.0.0.1:1','NO_PROXY':'127.0.0.1,localhost'})
    before=len(Handler.payloads)
    proc=subprocess.run([binary,'--cwd',str(project),'--data-dir',str(data),'run','-q','x'],cwd=project,env=env,capture_output=True,text=True,timeout=25,stdin=subprocess.DEVNULL)
    return proc,[p for p in Handler.payloads[before:] if p.get('tools')],project,data


def tool_results(payload):
    return [block for msg in payload.get('messages',[]) for block in (msg.get('content') if isinstance(msg.get('content'),list) else []) if isinstance(block,dict) and block.get('type')=='tool_result']


def last_tool_result(payloads):
    for payload in reversed(payloads):
        found = tool_results(payload)
        if found:
            return found[-1]
    return {}


def main():
    if len(sys.argv)!=3:raise SystemExit('usage: coder_job_list_wire.py UPSTREAM_BINARY BLOOD_BINARY')
    upstream_bin,blood_bin=sys.argv[1:3]
    root=pathlib.Path(tempfile.mkdtemp(prefix='crush-job-list-wire-'))
    Handler.payloads=[];Handler.errors=[]
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        up_proc,up_payloads,up_project,up_data=run_side(upstream_bin,root/'up',server.server_port)
        blood_proc,blood_payloads,blood_project,blood_data=run_side(blood_bin,root/'blood',server.server_port)
    finally:
        server.shutdown();server.server_close();thread.join(3)
    up_norm=[normalize(p,up_project,up_data) for p in up_payloads]
    blood_norm=[normalize(p,blood_project,blood_data) for p in blood_payloads]
    up_list=last_tool_result(up_norm)
    blood_list=last_tool_result(blood_norm)
    up_text=(up_list.get('content') or [{}])[0].get('text','')
    blood_text=(blood_list.get('content') or [{}])[0].get('text','')
    comparisons={
        'server_errors_empty':not Handler.errors,
        'returncodes_zero':up_proc.returncode==0 and blood_proc.returncode==0,
        'stdout_exact':up_proc.stdout==blood_proc.stdout=='done\n',
        'stderr_empty':not up_proc.stderr and not blood_proc.stderr,
        'four_payloads_each':len(up_norm)==4 and len(blood_norm)==4,
        'all_decoded_payloads_exact_after_duration_mask':up_norm==blood_norm,
        'list_tool_result_exact':up_list==blood_list,
        'list_has_two_lines':len(up_text.splitlines())==2 and len(blood_text.splitlines())==2,
        'running_and_exited_statuses_upstream':'running for <n>s' in up_text and 'exited 0 after <n>s' in up_text,
        'running_and_exited_statuses_blood':'running for <n>s' in blood_text and 'exited 0 after <n>s' in blood_text,
        'quick_completed_both':(up_project/'quick-done').exists() and (blood_project/'quick-done').exists(),
    }
    artifact={
        'date':'2027-01-01',
        'purpose':'Prove job_output without shell_id lists running and naturally exited jobs in upstream order/format against exact upstream revision '+UPSTREAM_SHA+'.',
        'method':'Paired noninteractive loopback runs. The server starts a long described job, then a short undescribed job that outlives the one-second fast-failure window, waits two seconds, and calls job_output with an empty object. Complete decoded request sequences are compared after normalizing only machine paths and wall-clock duration digits because paired processes execute sequentially.',
        'scope_limitations':['Covers two ASCII single-line commands at one timing shape. Multiline/redacted commands, 80-cell truncation/Unicode width, exact response metadata visibility, many-job ordering ties, retention pruning, foreign-session scope, concurrent completion races, interactive rendering, and pixel parity remain open.'],
        'upstream_sha256':sha256(upstream_bin),'blood_sha256':sha256(blood_bin),
        'upstream':{'returncode':up_proc.returncode,'stdout':up_proc.stdout,'stderr':up_proc.stderr,'payloads':up_norm,'list_text':up_text},
        'blood':{'returncode':blood_proc.returncode,'stdout':blood_proc.stdout,'stderr':blood_proc.stderr,'payloads':blood_norm,'list_text':blood_text},
        'comparisons':comparisons,'passed':all(comparisons.values()),
    }
    pathlib.Path('docs/ux/coder-job-list-wire-proof-2027-01-01.json').write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
    shutil.rmtree(root,ignore_errors=True)
    print(json.dumps({'passed':artifact['passed'],'failed':[k for k,v in comparisons.items() if not v],'upstream_list':up_text,'blood_list':blood_text}))
    return 0 if artifact['passed'] else 1

if __name__=='__main__':sys.exit(main())
