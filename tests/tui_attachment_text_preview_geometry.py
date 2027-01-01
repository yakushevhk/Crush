#!/usr/bin/env python3
"""Paired physical proof for text preview width geometry and resize reflow."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from tui_attachment_text_preview import dialog_rows
from tui_large_paste import paste_text

def raw(session,seq):subprocess.run(['tmux','send-keys','-t',session,'-l',seq],check=True)
def click(session,col,row):
 raw(session,f'\x1b[<0;{col};{row}M');time.sleep(.04);raw(session,f'\x1b[<0;{col};{row}m')
def cap(session,out,side,name):
 rawout=capture_sgr(session,out/f'{side}-{name}.sgr.txt')
 return {'cursor':cursor_state(session),'dialog':dialog_rows(rawout)}
def launch_run(binary,side,project,root,out,widths):
 data=root/f'data-{side}';data.mkdir();session,_=bp.launch(binary,side,project,data,30,30,'apg'+side,global_data=root/f'global-{side}')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_text(session,'\n'.join(['A'*150,'wrap words '+('word '*25).strip()]+[f'line{i}' for i in range(3,12)]));time.sleep(.35)
  click(session,8,24);time.sleep(.45)
  result={}
  for width in widths:
   subprocess.run(['tmux','resize-window','-t',session,'-x',str(width),'-y','30'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   time.sleep(.55)
   result[f'w{width}']=cap(session,out,side,f'w{width}')
  return result
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def cursor_match(a,b):
 if a.get('visible') or b.get('visible'):return a==b
 return a.get('visible') is False and b.get('visible') is False
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_text_preview_geometry.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='attachment-preview-geometry-proof-'));out=pathlib.Path('docs/ux/attachment-text-preview-geometry');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve();widths=[30,40,41,42,60,80,100,120]
 try:
  project=bp.make_project(root,server.server_port)
  up=launch_run(upbin,'upstream',project,root,out,widths);blood=launch_run(bloodbin,'blood',project,root,out,widths)
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};reports={}
 for state in up:
  comparisons[f'{state}_cursor_exact']=cursor_match(up[state]['cursor'],blood[state]['cursor'])
  comparisons[f'{state}_row_count_exact']=len(up[state]['dialog'])==len(blood[state]['dialog'])
  comparisons[f'{state}_outer_width_exact']=bool(up[state]['dialog'] and blood[state]['dialog'] and len(up[state]['dialog'][0])==len(blood[state]['dialog'][0]))
  for i,(a,b) in enumerate(zip(up[state]['dialog'],blood[state]['dialog'])):
   cmp=compare_rows(a,b);reports[f'{state}_dialog_row{i}']=cmp;comparisons[f'{state}_dialog_row{i}_canonical_cell_sgr_exact']=cmp['cells']==0
 widths_seen={state:(len(up[state]['dialog'][0]) if up[state]['dialog'] else 0) for state in up}
 report={'date':'2026-12-31','purpose':'Prove dynamic text attachment preview width, hard/word-wrap reflow, centering, and resize behavior against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions begin at 30x30, paste the same long ASCII fixture, open the preview once, then resize through widths 30, 40, 41, 42, 60, 80, 100, and 120 while keeping height 30. Dialog rectangles are auto-detected from their actual border positions and compared as canonical terminal cells plus SGR state.','scope_limitations':['Only upward resize at height 30 with ASCII content is proven. Downward resize oscillation, short-height clamping, Unicode/grapheme content, syntax-highlighted arbitrary files, scroll-position preservation semantics, image geometry, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'widths_seen':widths_seen,'upstream':up,'blood':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-text-preview-geometry-proof-2026-12-31.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
