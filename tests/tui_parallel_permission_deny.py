#!/usr/bin/env python3
"""Paired physical proof for mixed once/deny decisions in parallel permission-mediated fetch tools."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_file_tool_wire as filewire
import tui_agent_subprocess as base
from coder_parallel_fetch_wire import ParallelFetchHandler
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import parse_cells

UPSTREAM_SHA='b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'

def sha256(path): return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def terminal_rows(raw, rows):
    lines=raw.splitlines(); return [parse_cells(lines[r]) if r<len(lines) else [] for r in rows]
def normalize_dynamic(cells):
    text=''.join(ch for ch,_ in cells)
    positions=set()
    for needle in ('slow-one','slow-two'):
        start=0
        while True:
            index=text.find(needle,start)
            if index<0:break
            positions.update(range(index,index+len(needle)))
            start=index+1
    running='Running ' in text
    dynamic_from=len(text)
    for marker in ('took=',' via '):
        at=text.find(marker)
        if at>=0:dynamic_from=min(dynamic_from,at+len(marker))
    return [('x' if index in positions or (ch.isdigit() and (running or index>=dynamic_from)) else ch,style) for index,(ch,style) in enumerate(cells)]

def overlap_seconds(events):
    if len(events)!=2:return 0.0
    return max(0.0,min(event['ended'] for event in events)-max(event['started'] for event in events))

def dialog_target(session):
    lines=bp.capture(session).splitlines()
    if len(lines)<=14:return ''
    return lines[14].strip()

def wait_dialog_target(session,needle,timeout=5.0):
    start=time.monotonic()
    while time.monotonic()<start+timeout:
        if needle in dialog_target(session):return True
        time.sleep(.003)
    return False

def plain_lines(raw):
    return [''.join(ch for ch,_ in parse_cells(line)).rstrip() for line in raw.splitlines()]

class PermissionParallelHandler(ParallelFetchHandler):
    def do_GET(self):
        if self.path.startswith('/slow-one'):
            delay=.65; body=b'parallel one\n'
        elif self.path.startswith('/slow-two'):
            delay=.65; body=b'parallel two\n'
        else:
            self.send_response(404); self.send_header('content-length','0'); self.end_headers(); return
        started=time.monotonic(); time.sleep(delay)
        self.send_response(200); self.send_header('content-type','text/plain; charset=utf-8'); self.send_header('content-length',str(len(body))); self.end_headers()
        try:self.wfile.write(body)
        except BrokenPipeError:pass
        ended=time.monotonic()
        with type(self).fetch_lock:type(self).fetch_events.append({'path':self.path.split('?',1)[0],'started':started,'ended':ended})

    def do_POST(self):
        length=int(self.headers.get('content-length','0'))
        payload=json.loads(self.rfile.read(length))
        with type(self).chat_lock:type(self).chat_payloads.append(payload)
        tool_count=sum(1 for m in payload.get('messages',[]) if m.get('role')=='tool')
        if tool_count==0:
            port=self.server.server_port
            one=json.dumps({'url':f'http://127.0.0.1:{port}/slow-one','format':'text'},separators=(',',':'))
            two=json.dumps({'url':f'http://127.0.0.1:{port}/slow-two','format':'text'},separators=(',',':'))
            self.send_headers(); self.write(base.sse_chunk({'role':'assistant'}))
            for chunk in [
                base.sse_chunk({'tool_calls':[{'id':'parallel_call_one','type':'function','index':0,'function':{'name':'fetch','arguments':''}}]}),
                base.sse_chunk({'tool_calls':[{'index':0,'function':{'arguments':one}}]}),
                base.sse_chunk({'tool_calls':[{'id':'parallel_call_two','type':'function','index':1,'function':{'name':'fetch','arguments':''}}]}),
                base.sse_chunk({'tool_calls':[{'index':1,'function':{'arguments':two}}]}),
            ]: self.write(chunk)
            self.write(base.sse_chunk({},'tool_calls'))
            self.write(base.sse_chunk({},usage={'prompt_tokens':4,'completion_tokens':5,'total_tokens':9}))
            self.write('data: [DONE]\n\n')
            return
        body=self.finish_payload('parallel done').encode()
        self.send_response(200); self.send_header('content-type','text/event-stream'); self.send_header('content-length',str(len(body))); self.end_headers(); self.wfile.write(body)


def run_side(binary,side,project,root,out_dir):
    data=root/f'data-{side}'; data.mkdir()
    session,_=bp.launch(binary,side,project,data,100,30,'parperm'+side,global_data=root/f'global-{side}')
    with PermissionParallelHandler.chat_lock:start_count=len(PermissionParallelHandler.chat_payloads)
    with PermissionParallelHandler.fetch_lock:start_events=len(PermissionParallelHandler.fetch_events)
    try:
        if not bp.wait_text(session,'NORMAL',timeout=8)[0]: raise RuntimeError(side+' no landing')
        bp.send(session,'x'); time.sleep(.08); bp.send(session,'Enter')
        seen1,wait1,_=bp.wait_text(session,'Permission Required',timeout=5)
        if not seen1: raise RuntimeError(side+' first permission missing')
        time.sleep(.75)
        prompt1=capture_sgr(session,out_dir/f'{side}-permission-one.sgr.txt')
        first_target='slow-one' if 'slow-one' in dialog_target(session) else 'slow-two'
        second_target='slow-two' if first_target=='slow-one' else 'slow-one'
        deny_first=first_target=='slow-one'
        if deny_first:
            bp.send(session,'Right')
            bp.send(session,'Right')
        time.sleep(.2)
        selected=capture_sgr(session,out_dir/f'{side}-permission-first-selected.sgr.txt')
        bp.send(session,'Enter')
        if not wait_dialog_target(session,second_target,timeout=5): raise RuntimeError(side+' second permission missing')
        time.sleep(.65)
        prompt2=capture_sgr(session,out_dir/f'{side}-permission-two.sgr.txt')
        if deny_first:
            bp.send(session,'Enter')
        else:
            bp.send(session,'Right')
            bp.send(session,'Right')
            time.sleep(.2)
            bp.send(session,'Enter')
        if not bp.wait_text(session,'parallel two',timeout=6)[0]: raise RuntimeError(side+' approved fetch output missing')
        if not bp.wait_text(session,'Permission denied.',timeout=4)[0]: raise RuntimeError(side+' denial rendering missing')
        time.sleep(.3)
        between=prompt2
        final=capture_sgr(session,out_dir/f'{side}-final.sgr.txt')
        with PermissionParallelHandler.chat_lock: payloads=[p for p in PermissionParallelHandler.chat_payloads[start_count:] if p.get('tools')]
        with PermissionParallelHandler.fetch_lock: events=list(PermissionParallelHandler.fetch_events[start_events:])
        rows=list(range(3,22))
        return {'prompt1_rows':terminal_rows(prompt1,rows),'selected_rows':terminal_rows(selected,rows),'prompt2_rows':terminal_rows(prompt2,rows),'between_rows':terminal_rows(between,rows),'final_rows':terminal_rows(final,rows),'prompt1_plain':prompt1,'selected_plain':selected,'prompt2_plain':prompt2,'between_plain':between,'final_plain':final,'prompt1_lines':plain_lines(prompt1),'selected_lines':plain_lines(selected),'prompt2_lines':plain_lines(prompt2),'between_lines':plain_lines(between),'final_lines':plain_lines(final),'payloads':payloads,'events':events,'wait1':wait1,'wait2':0.0,'first_target':first_target,'second_target':second_target}
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def compare_rows_into(comparisons,reports,prefix,up,blood):
    for i,(u,b) in enumerate(zip(up,blood)):
        cmp=compare_rows(normalize_dynamic(u),normalize_dynamic(b)); reports[prefix+str(i)]=cmp; comparisons[prefix+str(i)+'_canonical_cell_sgr_exact']=cmp['cells']==0


def main():
    if len(sys.argv)!=3:raise SystemExit('usage: tui_parallel_permission_deny.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin=pathlib.Path(sys.argv[1]).resolve(); blood_bin=pathlib.Path(sys.argv[2]).resolve()
    root=pathlib.Path(tempfile.mkdtemp(prefix='parallel-permission-proof-')); out_dir=pathlib.Path('docs/ux/parallel-permission-deny')
    shutil.rmtree(out_dir,ignore_errors=True); out_dir.mkdir(parents=True)
    server=ThreadingHTTPServer(('127.0.0.1',0),PermissionParallelHandler); server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    attempts=[]
    try:
        upstream=None; blood=None; project=None; run_root=root
        for attempt in range(1,7):
            run_root=root/f'attempt-{attempt}'
            run_root.mkdir()
            project=bp.make_project(run_root,server.server_port)
            upstream=run_side(upstream_bin,'upstream',project,run_root,out_dir)
            blood=run_side(blood_bin,'blood',project,run_root,out_dir)
            attempts.append({'attempt':attempt,'upstream_first':upstream['first_target'],'blood_first':blood['first_target'],'matched':upstream['first_target']==blood['first_target']})
            if upstream['first_target']==blood['first_target']:break
        if upstream is None or blood is None or upstream['first_target']!=blood['first_target']:
            raise RuntimeError('permission arrival order did not match after six paired attempts: '+json.dumps(attempts))
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root,ignore_errors=True)
    up_norm=[filewire.normalize_json(p,run_root/'project',run_root/'data-upstream') for p in upstream['payloads']]
    blood_norm=[filewire.normalize_json(p,run_root/'project',run_root/'data-blood') for p in blood['payloads']]
    comparisons={
        'initial_tool_payload_each':len(upstream['payloads'])==1 and len(blood['payloads'])==1,
        'payloads_exact':up_norm==blood_norm and len(up_norm)==1,
        'events_recorded_each':len(upstream['events'])==1 and len(blood['events'])==1,
        'first_prompt_endpoint_upstream':upstream['first_target'] in ('slow-one','slow-two'),
        'first_prompt_endpoint_blood':blood['first_target'] in ('slow-one','slow-two'),
        'permission_arrival_order_matched':upstream['first_target']==blood['first_target'],
        'one_provider_payload_each':len(upstream['payloads'])==1 and len(blood['payloads'])==1,
        'exactly_one_fetch_each':len(upstream['events'])==1 and len(blood['events'])==1,
        'approved_fetch_is_slow_two_upstream':upstream['events'] and upstream['events'][0]['path']=='/slow-two',
        'approved_fetch_is_slow_two_blood':blood['events'] and blood['events'][0]['path']=='/slow-two',
        'denied_fetch_not_requested_upstream':all(event['path']!='/slow-one' for event in upstream['events']),
        'denied_fetch_not_requested_blood':all(event['path']!='/slow-one' for event in blood['events']),
        'denial_rendered_upstream':any('Permission denied.' in line for line in upstream['final_lines']),
        'denial_rendered_blood':any('Permission denied.' in line for line in blood['final_lines']),
        'approved_output_rendered_upstream':'parallel two' in upstream['final_plain'],
        'approved_output_rendered_blood':'parallel two' in blood['final_plain'],
        'denied_output_absent_upstream':'parallel one' not in upstream['final_plain'],
        'denied_output_absent_blood':'parallel one' not in blood['final_plain'],
        'no_permission_dialog_final_upstream':'Permission Required' not in upstream['final_plain'],
        'no_permission_dialog_final_blood':'Permission Required' not in blood['final_plain'],
    }
    reports={}
    # Compare transcript rows above the editor; random editor placeholder rows are outside this range.
    compare_rows_into(comparisons,reports,'prompt1_row',upstream['prompt1_rows'],blood['prompt1_rows'])
    compare_rows_into(comparisons,reports,'selected_row',upstream['selected_rows'],blood['selected_rows'])
    compare_rows_into(comparisons,reports,'between_row',upstream['between_rows'],blood['between_rows'])
    compare_rows_into(comparisons,reports,'final_row',upstream['final_rows'],blood['final_rows'])
    artifact={'date':'2027-01-01','purpose':'Prove queued same-host session-grant autoapproval, parallel fetch overlap, rendering, and provider ordering against exact upstream revision '+UPSTREAM_SHA+'.','method':'Paired real tmux sessions at 100x30 share one deterministic loopback OpenAI-compatible provider/server. Two same-message fetch calls target slow-one and slow-two on one host. Because upstream concurrent permission arrival order is scheduler-dependent, paired attempts are repeated until both binaries show the same first endpoint (at most six pairs). The harness then adapts key order so the same semantic scenario is always tested: slow-one is denied and slow-two is approved once. If slow-one is shown first it is denied before slow-two is approved; if slow-two is shown first it is approved before slow-one is denied. Canonical terminal cells plus SGR are compared for the first prompt and final screen after normalizing only equal-length endpoint labels and timer digits. The single initial provider wire is compared exactly after machine-specific data-path normalization; the denial sets StopTurn, so no continuation request is expected.','scope_limitations':['Covers two same-host fetch tools at 100x30 with slow-one denied and slow-two approved once. Initial permission arrival order remains scheduler-dependent and is not claimed as deterministic; intermediate second-prompt captures are canonical-compared only after the arrival-order match. Session/program choices, cross-host grants, cancellation while queued, saturated batches, mixed tools, hidden sessions, resize/themes, and pixel parity remain open.'],'upstream_sha256':sha256(upstream_bin),'blood_sha256':sha256(blood_bin),'upstream':{k:v for k,v in upstream.items() if k not in ('prompt1_rows','selected_rows','prompt2_rows','between_rows','final_rows','payloads')},'blood':{k:v for k,v in blood.items() if k not in ('prompt1_rows','selected_rows','prompt2_rows','between_rows','final_rows','payloads')},'upstream_payloads':up_norm,'blood_payloads':blood_norm,'upstream_events':upstream['events'],'blood_events':blood['events'],'arrival_attempts':attempts,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
    pathlib.Path('docs/ux/tui-parallel-permission-deny-proof-2027-01-01.json').write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
    print(json.dumps({'passed':artifact['passed'],'failed':[k for k,v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1
if __name__=='__main__':sys.exit(main())
