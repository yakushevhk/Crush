#!/usr/bin/env python3
"""Paired wire proof for signed/zero max_background_jobs resolution."""
import hashlib, json, os, pathlib, shutil, subprocess, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import coder_anthropic_tool_wire as cw
from coder_job_list_wire import normalize
from coder_job_cap_wire import last_tool_result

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


def make_project(root,port,setting):
    project=cw.make_project(root,port)
    cfg=json.loads((project/'crush.json').read_text())
    cfg['permissions']={'safe_commands':['python3 capjob.py first','python3 capjob.py second']}
    cfg['options']={'max_background_jobs':setting}
    (project/'crush.json').write_text(json.dumps(cfg))
    (project/'capjob.py').write_text('import pathlib,sys,time\npathlib.Path(sys.argv[1]+"-started").write_text("yes")\nprint(sys.argv[1]+"-start", flush=True)\ntime.sleep(4)\n')
    return project


def run_side(binary,root,port,setting):
    root.mkdir(parents=True)
    project=make_project(root,port,setting)
    data=root/'data';data.mkdir()
    env=os.environ.copy();env.update({'CRUSH_DISABLE_METRICS':'1','CRUSH_DISABLE_PROVIDER_AUTO_UPDATE':'1','HTTPS_PROXY':'http://127.0.0.1:1','NO_PROXY':'127.0.0.1,localhost'})
    before=len(Handler.payloads)
    proc=subprocess.run([binary,'--cwd',str(project),'--data-dir',str(data),'run','-q','x'],cwd=project,env=env,capture_output=True,text=True,timeout=20,stdin=subprocess.DEVNULL)
    return proc,[p for p in Handler.payloads[before:] if p.get('tools')],project,data


def run_case(binary,root,port,setting):
    proc,payloads,project,data=run_side(binary,root,port,setting)
    norm=[normalize(p,project,data) for p in payloads]
    second=last_tool_result(norm,'toolu_second')
    return {'proc':proc,'payloads':norm,'project':project,'second':second,'text':(second.get('content') or [{}])[0].get('text','')}


def main():
    if len(sys.argv)!=3:raise SystemExit('usage: coder_job_cap_resolution_wire.py UPSTREAM_BINARY BLOOD_BINARY')
    upstream_bin,blood_bin=sys.argv[1:3]
    root=pathlib.Path(tempfile.mkdtemp(prefix='crush-job-cap-resolution-'))
    Handler.payloads=[];Handler.errors=[]
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    cases={}
    try:
        for setting in (0,-1):
            cases[str(setting)]={
                'upstream':run_case(upstream_bin,root/f'up{setting}',server.server_port,setting),
                'blood':run_case(blood_bin,root/f'blood{setting}',server.server_port,setting),
            }
    finally:
        server.shutdown();server.server_close();thread.join(3)
    comparisons={'server_errors_empty':not Handler.errors}
    details={}
    for setting,pair in cases.items():
        up=pair['upstream'];blood=pair['blood']
        prefix='zero' if setting=='0' else 'negative'
        details[setting]={
            'upstream':{'returncode':up['proc'].returncode,'stdout':up['proc'].stdout,'stderr':up['proc'].stderr,'payloads':up['payloads'],'second_result':up['second'],'first_started':(up['project']/'first-started').exists(),'second_started':(up['project']/'second-started').exists()},
            'blood':{'returncode':blood['proc'].returncode,'stdout':blood['proc'].stdout,'stderr':blood['proc'].stderr,'payloads':blood['payloads'],'second_result':blood['second'],'first_started':(blood['project']/'first-started').exists(),'second_started':(blood['project']/'second-started').exists()},
        }
        comparisons[prefix+'_returncodes_zero']=up['proc'].returncode==0 and blood['proc'].returncode==0
        comparisons[prefix+'_stdout_exact']=up['proc'].stdout==blood['proc'].stdout=='done\n'
        comparisons[prefix+'_stderr_empty']=not up['proc'].stderr and not blood['proc'].stderr
        comparisons[prefix+'_three_payloads_each']=len(up['payloads'])==3 and len(blood['payloads'])==3
        comparisons[prefix+'_all_decoded_payloads_exact']=up['payloads']==blood['payloads']
        comparisons[prefix+'_second_tool_result_exact']=up['second']==blood['second']
        comparisons[prefix+'_both_started_upstream']=(up['project']/'first-started').exists() and (up['project']/'second-started').exists()
        comparisons[prefix+'_both_started_blood']=(blood['project']/'first-started').exists() and (blood['project']/'second-started').exists()
    artifact={
        'date':'2027-01-01',
        'purpose':'Prove upstream signed/zero max_background_jobs resolution against exact upstream revision '+UPSTREAM_SHA+'.',
        'method':'Paired noninteractive loopback Anthropic runs for explicit JSON values 0 and -1. The model starts two explicit background jobs; complete decoded request wires, final tool_result blocks, process start markers, stdout/stderr/exit status are compared after machine-path normalization.',
        'scope_limitations':['Covers explicit JSON zero and negative resolution to the upstream default. Omitted/default fifty, crushrc negative parsing, positive non-one values, global 500 exhaustion, concurrency, scope inheritance, interactive rendering, and pruning remain open.'],
        'upstream_sha256':sha256(upstream_bin),'blood_sha256':sha256(blood_bin),
        'cases':details,'comparisons':comparisons,'passed':all(comparisons.values()),
    }
    pathlib.Path('docs/ux/coder-job-cap-resolution-wire-proof-2027-01-01.json').write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
    shutil.rmtree(root,ignore_errors=True)
    print(json.dumps({'passed':artifact['passed'],'failed':[k for k,v in comparisons.items() if not v],'upstream_zero':cases['0']['upstream']['text'],'blood_zero':cases['0']['blood']['text'],'upstream_negative':cases['-1']['upstream']['text'],'blood_negative':cases['-1']['blood']['text']}))
    return 0 if artifact['passed'] else 1

if __name__=='__main__':sys.exit(main())
