#!/usr/bin/env python3
"""Paired wire proof for max_background_jobs per-session running-job cap."""
import hashlib, json, os, pathlib, shutil, subprocess, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import coder_anthropic_tool_wire as cw
from coder_job_list_wire import normalize, run_side as unused_run_side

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
                raw=cw.tool_stream([('toolu_first','bash',{'command':'python3 capjob.py first','description':'First job','run_in_background':True})])
            elif payload.get('tools') and count==1:
                raw=cw.tool_stream([('toolu_second','bash',{'command':'python3 capjob.py second','description':'Second job','run_in_background':True})])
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
    cfg['permissions']={'safe_commands':['python3 capjob.py first','python3 capjob.py second']}
    cfg['options']={'max_background_jobs':1}
    (project/'crush.json').write_text(json.dumps(cfg))
    (project/'capjob.py').write_text('import pathlib,sys,time\npathlib.Path(sys.argv[1]+"-started").write_text("yes")\nprint(sys.argv[1]+"-start", flush=True)\ntime.sleep(8)\npathlib.Path(sys.argv[1]+"-finished").write_text("bad")\n')
    return project


def run_side(binary,root,port):
    root.mkdir(parents=True)
    project=make_project(root,port)
    data=root/'data';data.mkdir()
    env=os.environ.copy();env.update({'CRUSH_DISABLE_METRICS':'1','CRUSH_DISABLE_PROVIDER_AUTO_UPDATE':'1','HTTPS_PROXY':'http://127.0.0.1:1','NO_PROXY':'127.0.0.1,localhost'})
    before=len(Handler.payloads)
    proc=subprocess.run([binary,'--cwd',str(project),'--data-dir',str(data),'run','-q','x'],cwd=project,env=env,capture_output=True,text=True,timeout=25,stdin=subprocess.DEVNULL)
    return proc,[p for p in Handler.payloads[before:] if p.get('tools')],project,data


def last_tool_result(payloads, tool_use_id):
    for payload in reversed(payloads):
        for msg in payload.get('messages',[]):
            content=msg.get('content') if isinstance(msg.get('content'),list) else []
            for block in content:
                if isinstance(block,dict) and block.get('type')=='tool_result' and block.get('tool_use_id')==tool_use_id:
                    return block
    return {}


def main():
    if len(sys.argv)!=3:raise SystemExit('usage: coder_job_cap_wire.py UPSTREAM_BINARY BLOOD_BINARY')
    upstream_bin,blood_bin=sys.argv[1:3]
    root=pathlib.Path(tempfile.mkdtemp(prefix='crush-job-cap-wire-'))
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
    up_second=last_tool_result(up_norm,'toolu_second')
    blood_second=last_tool_result(blood_norm,'toolu_second')
    up_text=(up_second.get('content') or [{}])[0].get('text','')
    blood_text=(blood_second.get('content') or [{}])[0].get('text','')
    comparisons={
        'server_errors_empty':not Handler.errors,
        'returncodes_zero':up_proc.returncode==0 and blood_proc.returncode==0,
        'stdout_exact':up_proc.stdout==blood_proc.stdout=='done\n',
        'stderr_empty':not up_proc.stderr and not blood_proc.stderr,
        'three_payloads_each':len(up_norm)==3 and len(blood_norm)==3,
        'all_decoded_payloads_exact':up_norm==blood_norm,
        'second_tool_result_exact':up_second==blood_second,
        'cap_error_exact_upstream':up_text=='Failed to start background shell: maximum number of running background jobs in this session (1) reached. Please terminate or wait for some jobs to complete',
        'cap_error_exact_blood':blood_text=='Failed to start background shell: maximum number of running background jobs in this session (1) reached. Please terminate or wait for some jobs to complete',
        'second_not_started_upstream':not (up_project/'second-started').exists(),
        'second_not_started_blood':not (blood_project/'second-started').exists(),
    }
    artifact={
        'date':'2027-01-01',
        'purpose':'Prove configured per-session max_background_jobs cap against exact upstream revision '+UPSTREAM_SHA+'.',
        'method':'Paired noninteractive loopback Anthropic runs with options.max_background_jobs=1. The model starts one eight-second background job and immediately attempts a second; complete decoded request wires, final tool_result blocks, stdout/stderr/exit status, and filesystem markers are compared after machine-path normalization.',
        'scope_limitations':['Covers per-session cap 1 with two explicit background jobs. Config zero/negative/default 50, global 500 cap, per-session cap above 500, foreground jobs occupying slots, killed-still-exiting slot semantics, concurrent starts, subagent scope, interactive rendering, and pixel parity remain open.'],
        'upstream_sha256':sha256(upstream_bin),'blood_sha256':sha256(blood_bin),
        'upstream':{'returncode':up_proc.returncode,'stdout':up_proc.stdout,'stderr':up_proc.stderr,'payloads':up_norm,'second_result':up_second},
        'blood':{'returncode':blood_proc.returncode,'stdout':blood_proc.stdout,'stderr':blood_proc.stderr,'payloads':blood_norm,'second_result':blood_second},
        'comparisons':comparisons,'passed':all(comparisons.values()),
    }
    pathlib.Path('docs/ux/coder-job-cap-wire-proof-2027-01-01.json').write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
    shutil.rmtree(root,ignore_errors=True)
    print(json.dumps({'passed':artifact['passed'],'failed':[k for k,v in comparisons.items() if not v],'upstream_second':up_text,'blood_second':blood_text}))
    return 0 if artifact['passed'] else 1

if __name__=='__main__':sys.exit(main())
