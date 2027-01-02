#!/usr/bin/env python3
"""Paired physical proof for same-paste multi-file attachment completion ordering."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_file_paste import PNG,escaped,paste_text

def make_project(root,port):
    project=bp.make_project(root,port)
    cfg=json.loads((project/'crush.json').read_text())
    cfg['providers']['local']['models'][0]['capabilities']={'vision':True,'audio':True}
    (project/'crush.json').write_text(json.dumps(cfg))
    for name,size in [('smalla.png',0),('smallb.png',0),('equala.png',0),('equalb.png',0),('equalc.png',0),('tinysecond.png',0),('largefirst.png',1_000_000)]:
        (project/name).write_bytes(PNG+bytes(size))
    return project

def capture_order(project,session,names):
    txt=subprocess.check_output(['tmux','capture-pane','-p','-t',session],text=True)
    positions=[]
    for name in names:
        positions.append((txt.find(name),name))
    order=tuple(name for pos,name in sorted(positions) if pos>=0)
    return order,txt

def run_case(binary,side,project,root,case,names,reps):
    rows=[]
    for rep in range(reps):
        data=root/f'data-{case}-{side}-{rep}';data.mkdir()
        session,_=bp.launch(binary,side,project,data,60,30,f'po{case[:5]}{side[:2]}{rep}',global_data=root/f'global-{case}-{side}-{rep}')
        try:
            if not bp.wait_text(session,'NORMAL',timeout=7)[0]:
                raise RuntimeError(f'{side} {case} no landing')
            paste_text(session,' '.join(escaped(project/name) for name in names))
            time.sleep(.55)
            order,txt=capture_order(project,session,names)
            rows.append({'order':order,'all_paths_visible':len(order)==len(names),'warning_visible':'Cannot attach' in txt or 'too big' in txt})
        finally:
            subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return rows

def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def main():
    if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_same_paste_order.py UPSTREAM_BIN BLOOD_BIN')
    root=pathlib.Path(tempfile.mkdtemp(prefix='same-paste-order-proof-'))
    server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    upstream_bin=pathlib.Path(sys.argv[1]).resolve();blood_bin=pathlib.Path(sys.argv[2]).resolve()
    cases={
      'small_equal':(['smalla.png','smallb.png'],4),
      'large_then_tiny':(['largefirst.png','tinysecond.png'],3),
      'tiny_then_large':(['tinysecond.png','largefirst.png'],3),
      'three_equal':(['equala.png','equalb.png','equalc.png'],4),
    }
    try:
        project=make_project(root,server.server_port)
        upstream={case:run_case(upstream_bin,'upstream',project,root,case,names,reps) for case,(names,reps) in cases.items()}
        blood={case:run_case(blood_bin,'blood',project,root,case,names,reps) for case,(names,reps) in cases.items()}
    finally:
        server.shutdown();server.server_close();thread.join(3);shutil.rmtree(root,ignore_errors=True)
    comparisons={}
    for case,(names,reps) in cases.items():
        expected=set(names)
        comparisons[f'{case}_upstream_valid_permutations']=all(row['all_paths_visible'] and set(row['order'])==expected and len(row['order'])==len(names) and not row['warning_visible'] for row in upstream[case])
        comparisons[f'{case}_blood_valid_permutations']=all(row['all_paths_visible'] and set(row['order'])==expected and len(row['order'])==len(names) and not row['warning_visible'] for row in blood[case])
    for case in ['large_then_tiny','tiny_then_large']:
        comparisons[f'{case}_upstream_small_completes_first']=all(row['order']==('tinysecond.png','largefirst.png') for row in upstream[case])
        comparisons[f'{case}_blood_small_completes_first']=all(row['order']==('tinysecond.png','largefirst.png') for row in blood[case])
    report={
      'date':'2027-01-02',
      'purpose':'Physically compare same-paste multi-file attachment completion ordering in pinned upstream and Blood.',
      'method':'Paired real tmux sessions at 60x30 paste several existing PNG paths in one bracketed paste. The visual chip order is recorded over repeated fresh sessions. Equal-file order is validated as a permutation rather than paired exactly because upstream uses tea.Batch and Bubble Tea explicitly gives no ordering guarantee; size-separated two-file cases are deterministic in practice and are compared exactly.',
      'upstream_semantics':'internal/ui/model/ui.go appends one handleFilePathPaste command per path and returns tea.Batch; charm.land/bubbletea/v2 commands.go documents Batch as concurrent with no ordering guarantees.',
      'scope_limitations':['This proof covers completion-order semantics for existing image files. Upstream explicitly makes same-paste completion order unspecified, so the artifact preserves the measured distributions but validates complete permutations rather than requiring equal scheduler noise; exact scheduler-distribution parity is not claimed. Fully asynchronous reads and breadth beyond eight simultaneous FIFO reads are covered by the dedicated async-read proof. Pixel parity is not claimed.'],
      'upstream_sha256':sha(upstream_bin),
      'blood_sha256':sha(blood_bin),
      'cases':{case:{'names':cases[case][0],'upstream':upstream[case],'blood':blood[case]} for case in cases},
      'comparisons':comparisons,
      'passed':all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-attachment-same-paste-order-proof-2027-01-02.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
    print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}))
    return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
