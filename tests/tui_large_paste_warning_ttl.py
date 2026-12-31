#!/usr/bin/env python3
"""Paired physical proof for oversize paste warning and five-second status TTL."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from cell_sgr_compare import parse_cells
MAX=5*1024*1024

def paste_huge(session,size):
 subprocess.run(['tmux','send-keys','-t',session,'-l','\x1b[200~'],check=True)
 chunk=16000
 left=size
 piece='x'*chunk
 while left>=chunk:
  subprocess.run(['tmux','send-keys','-t',session,'-l',piece],check=True,stdout=subprocess.DEVNULL)
  left-=chunk
 if left:subprocess.run(['tmux','send-keys','-t',session,'-l','x'*left],check=True,stdout=subprocess.DEVNULL)
 subprocess.run(['tmux','send-keys','-t',session,'-l','\x1b[201~'],check=True)
def row28(raw):
 lines=raw.splitlines();return parse_cells(lines[28]) if len(lines)>28 else []
def run(binary,side,project,root,out):
 data=root/f'data-{side}';data.mkdir();session,_=bp.launch(binary,side,project,data,60,30,'pttl'+side,global_data=root/f'global-{side}')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_huge(session,MAX+1);start=time.monotonic();time.sleep(.5)
  immediate=capture_sgr(session,out/f'{side}-immediate.sgr.txt')
  remaining=4.45-(time.monotonic()-start)
  if remaining>0:time.sleep(remaining)
  before=capture_sgr(session,out/f'{side}-before-expiry.sgr.txt')
  remaining=5.75-(time.monotonic()-start)
  if remaining>0:time.sleep(remaining)
  after=capture_sgr(session,out/f'{side}-after-expiry.sgr.txt')
  return {'cursor':cursor_state(session),'immediate':row28(immediate),'before':row28(before),'after':row28(after),'immediate_raw':immediate,'before_raw':before,'after_raw':after}
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def plain(row):return ''.join(ch for ch,_ in row)
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_large_paste_warning_ttl.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='paste-warning-ttl-proof-'));out=pathlib.Path('docs/ux/paste-warning-ttl');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  project=bp.make_project(root,server.server_port)
  up=run(upbin,'upstream',project,root,out);blood=run(bloodbin,'blood',project,root,out)
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};reports={}
 for state in ('immediate','before','after'):
  cmp=compare_rows(up[state],blood[state]);reports[state]=cmp;comparisons[f'{state}_warning_row_canonical_cell_sgr_exact']=cmp['cells']==0
 comparisons['immediate_warning_exact']='WARNING' in plain(up['immediate']) and 'Paste is too big (>5mb)' in plain(up['immediate'])
 comparisons['before_expiry_still_visible']='Paste is too big (>5mb)' in plain(up['before']) and 'Paste is too big (>5mb)' in plain(blood['before'])
 comparisons['after_five_seconds_expired']='Paste is too big (>5mb)' not in plain(up['after']) and 'Paste is too big (>5mb)' not in plain(blood['after'])
 comparisons['oversize_paste_not_attached']='paste_1.txt' not in up['immediate_raw'] and 'paste_1.txt' not in blood['immediate_raw']
 comparisons['cursor_exact']=up['cursor']==blood['cursor']
 report={'date':'2026-12-31','purpose':'Prove the exact >5MiB large-text paste warning and upstream five-second status TTL against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions at 60x30 receive a streamed bracketed paste of 5MiB+1 in 96KiB chunks. Captures are taken immediately, at roughly 4.45 seconds after the closing bracketed-paste marker, and at roughly 5.75 seconds. Row 28 is compared as canonical terminal cells plus SGR state.','scope_limitations':['Timing tolerance is intentionally coarse because the paired processes are sequential. Stale timer replacement sequences, keyed one-hour statuses, non-paste notices, resize/wide status layout, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'upstream':{k:up[k] for k in ('immediate','before','after')},'blood':{k:blood[k] for k in ('immediate','before','after')},'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-paste-warning-ttl-proof-2026-12-31.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
