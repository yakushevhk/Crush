#!/usr/bin/env python3
"""Paired physical proof for mixed parallel/nonparallel encounter-order dispatch."""
import hashlib, json, os, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_file_tool_wire as filewire
import tui_agent_subprocess as base
from coder_parallel_fetch_wire import ParallelFetchHandler

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
MARK_COMMAND = "python3 -c 'import time,pathlib;time.sleep(0.45);pathlib.Path(\"mixed-time.txt\").write_text(str(time.monotonic_ns()))'"


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class MixedHandler(ParallelFetchHandler):
    def do_GET(self):
        if self.path.startswith('/slow-a'):
            delay=0.7; body=b'fetch a\n'
        elif self.path.startswith('/fast-b'):
            delay=0.05; body=b'fetch b\n'
        else:
            self.send_response(404); self.send_header('content-length','0'); self.end_headers(); return
        started=time.monotonic(); time.sleep(delay)
        self.send_response(200); self.send_header('content-type','text/plain; charset=utf-8'); self.send_header('content-length',str(len(body))); self.end_headers()
        try: self.wfile.write(body)
        except BrokenPipeError: pass
        ended=time.monotonic()
        with type(self).fetch_lock:
            type(self).fetch_events.append({'path':self.path.split('?',1)[0],'started':started,'ended':ended})

    def do_POST(self):
        length=int(self.headers.get('content-length','0'))
        payload=json.loads(self.rfile.read(length))
        with type(self).chat_lock: type(self).chat_payloads.append(payload)
        tool_count=sum(1 for m in payload.get('messages',[]) if m.get('role')=='tool')
        if tool_count==0:
            port=self.server.server_port
            a=json.dumps({'url':f'http://127.0.0.1:{port}/slow-a','format':'text'},separators=(',',':'))
            b=json.dumps({'url':f'http://127.0.0.1:{port}/fast-b','format':'text'},separators=(',',':'))
            bash=json.dumps({'command':MARK_COMMAND,'description':'Mixed blocking bash'},separators=(',',':'))
            self.send_headers(); self.write(base.sse_chunk({'role':'assistant'}))
            chunks=[
                base.sse_chunk({'tool_calls':[{'id':'fetch_a','type':'function','index':0,'function':{'name':'fetch','arguments':''}}]}),
                base.sse_chunk({'tool_calls':[{'index':0,'function':{'arguments':a}}]}),
                base.sse_chunk({'tool_calls':[{'id':'blocking_bash','type':'function','index':1,'function':{'name':'bash','arguments':''}}]}),
                base.sse_chunk({'tool_calls':[{'index':1,'function':{'arguments':bash}}]}),
                base.sse_chunk({'tool_calls':[{'id':'fetch_b','type':'function','index':2,'function':{'name':'fetch','arguments':''}}]}),
                base.sse_chunk({'tool_calls':[{'index':2,'function':{'arguments':b}}]}),
            ]
            for chunk in chunks: self.write(chunk)
            self.write(base.sse_chunk({},'tool_calls'))
            self.write(base.sse_chunk({},usage={'prompt_tokens':4,'completion_tokens':5,'total_tokens':9}))
            self.write('data: [DONE]\n\n')
            return
        body=self.finish_payload('mixed done').encode()
        self.send_response(200); self.send_header('content-type','text/event-stream'); self.send_header('content-length',str(len(body))); self.end_headers(); self.wfile.write(body)


def run_side(binary, side_root, port):
    side_root.mkdir(parents=True)
    project=bp.make_project(side_root,port); data=side_root/'data'; data.mkdir()
    env=os.environ.copy(); env.update({'CRUSH_DISABLE_METRICS':'1','CRUSH_DISABLE_PROVIDER_AUTO_UPDATE':'1','HTTPS_PROXY':'http://127.0.0.1:1','NO_PROXY':'127.0.0.1,localhost'})
    before_p=len(MixedHandler.chat_payloads); before_e=len(MixedHandler.fetch_events)
    start=time.monotonic()
    proc=subprocess.run([binary,'--cwd',str(project),'--data-dir',str(data),'--yolo','run','-q','x'],cwd=project,env=env,capture_output=True,text=True,timeout=15,stdin=subprocess.DEVNULL)
    elapsed=time.monotonic()-start
    with MixedHandler.chat_lock: payloads=[p for p in MixedHandler.chat_payloads[before_p:] if p.get('tools')]
    with MixedHandler.fetch_lock: events=list(MixedHandler.fetch_events[before_e:])
    marker=project/'mixed-time.txt'
    bash_done=int(marker.read_text())/1e9 if marker.exists() else 0.0
    return proc,payloads,events,project,data,elapsed,bash_done


def event(events,path):
    for e in events:
        if e['path']==path:return e
    return {'started':0.0,'ended':0.0}


def main():
    if len(sys.argv)!=3: raise SystemExit('usage: coder_parallel_mixed_wire.py UPSTREAM_BINARY BLOOD_BINARY')
    upstream_bin,blood_bin=sys.argv[1:3]
    root=pathlib.Path(tempfile.mkdtemp(prefix='crush-parallel-mixed-'))
    server=ThreadingHTTPServer(('127.0.0.1',0),MixedHandler); server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    try:
        MixedHandler.chat_payloads=[]; MixedHandler.fetch_events=[]
        up_proc,up_payloads,up_events,up_project,up_data,up_elapsed,up_bash_done=run_side(upstream_bin,root/'up',server.server_port)
        blood_proc,blood_payloads,blood_events,blood_project,blood_data,blood_elapsed,blood_bash_done=run_side(blood_bin,root/'bl',server.server_port)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root,ignore_errors=True)
    up_norm=[filewire.normalize_json(p,up_project,up_data) for p in up_payloads]
    blood_norm=[filewire.normalize_json(p,blood_project,blood_data) for p in blood_payloads]
    up_tools=[m for p in up_norm[1:] for m in p.get('messages',[]) if m.get('role')=='tool']
    blood_tools=[m for p in blood_norm[1:] for m in p.get('messages',[]) if m.get('role')=='tool']
    expected=['fetch_a','blocking_bash','fetch_b']
    def stats(events,bash_done,elapsed):
        a=event(events,'/slow-a'); b=event(events,'/fast-b')
        return {'a':a,'b':b,'bash_done':bash_done,'b_start_after_bash_done':b['started']-bash_done if b['started'] and bash_done else -99,'b_start_delay':b['started']-a['started'] if a['started'] and b['started'] else -99,'a_overlap_after_bash_done':a['ended']-bash_done if a['ended'] and bash_done else -99,'elapsed':elapsed}
    up_stats=stats(up_events,up_bash_done,up_elapsed); blood_stats=stats(blood_events,blood_bash_done,blood_elapsed)
    structural={
        'returncodes_equal_zero':up_proc.returncode==0 and blood_proc.returncode==0,
        'payload_count_exact':len(up_payloads)==2 and len(blood_payloads)==2,
        'all_requests_exact':up_norm==blood_norm,
        'tool_message_order_exact':[m.get('tool_call_id') for m in up_tools]==expected and [m.get('tool_call_id') for m in blood_tools]==expected,
        'upstream_two_fetches_and_marker':len(up_events)==2 and up_bash_done>0,
        'blood_two_fetches_and_marker':len(blood_events)==2 and blood_bash_done>0,
        'upstream_second_parallel_waits_for_bash':up_stats['b_start_after_bash_done']>-0.06,
        'blood_second_parallel_waits_for_bash':blood_stats['b_start_after_bash_done']>-0.06,
        'upstream_first_parallel_continues_during_bash':up_stats['a_overlap_after_bash_done']>0.1,
        'blood_first_parallel_continues_during_bash':blood_stats['a_overlap_after_bash_done']>0.1,
        'upstream_b_start_delayed':up_stats['b_start_delay']>0.3,
        'blood_b_start_delayed':blood_stats['b_start_delay']>0.3,
    }
    structural['passed']=all(structural.values())
    artifact={
        'date':'2027-01-01','upstream_revision':UPSTREAM_SHA,
        'purpose':'Prove mixed parallel/nonparallel encounter-order dispatch for fetch,bash,fetch in one assistant message.',
        'method':'Two noninteractive --yolo runs against one deterministic loopback server. fetch-a sleeps 0.7s; blocking bash sleeps 0.45s and records Python monotonic completion time; fetch-b sleeps 0.05s. Upstream semantics require fetch-a to continue concurrently while bash blocks dispatch of fetch-b. Complete decoded provider payloads are compared after machine-specific path normalization.',
        'scope_limitations':['Covers one fetch,bash,fetch batch in --yolo mode. Permission-mediated mixed batches, cancellation, hooks, validation/repair ordering, MCP/subagent tools, TUI mixed rendering, process restart, and pixel parity remain open.'],
        'upstream_binary':upstream_bin,'blood_binary':blood_bin,'upstream_sha256':sha256(upstream_bin),'blood_sha256':sha256(blood_bin),
        'upstream_stats':up_stats,'blood_stats':blood_stats,
        'upstream_stdout':up_proc.stdout[-1000:],'blood_stdout':blood_proc.stdout[-1000:],'upstream_stderr':up_proc.stderr[-1000:],'blood_stderr':blood_proc.stderr[-1000:],
        'upstream_payloads':up_norm,'blood_payloads':blood_norm,
        'structural':structural,'passed':structural['passed'],
    }
    pathlib.Path('docs/ux/coder-parallel-mixed-wire-proof-2027-01-01.json').write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
    print(json.dumps({'passed':artifact['passed'],'failed':[k for k,v in structural.items() if not v],'upstream':up_stats,'blood':blood_stats}))
    return 0 if artifact['passed'] else 1

if __name__=='__main__': sys.exit(main())
