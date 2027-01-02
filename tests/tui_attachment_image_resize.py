#!/usr/bin/env python3
"""Paired physical proof for attachment image preview resize reflow."""
import hashlib,json,pathlib,shutil,struct,subprocess,sys,tempfile,threading,time,zlib
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from tui_attachment_text_preview import dialog_rows
from tui_attachment_preview import click
from tui_file_paste import escaped,paste_text
from tui_attachment_image_geometry import png,expected_image

def cap(session,out,side,name):
 rawout=capture_sgr(session,out/f'{side}-{name}.sgr.txt')
 return {'cursor':cursor_state(session),'dialog':dialog_rows(rawout)}

def resize(session,width,height):
 subprocess.run(['tmux','resize-window','-t',session,'-x',str(width),'-y',str(height)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def launch_run(binary,side,project,root,out):
 data=root/f'data-{side}';data.mkdir();session,_=bp.launch(binary,side,project,data,60,30,'air'+side,global_data=root/f'global-{side}')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_text(session,escaped(project/'wide.png'));time.sleep(.45)
  click(session,10,24);time.sleep(1.8)
  result={'initial':cap(session,out,side,'initial')}
  for index,width in enumerate([30,40,60,80,120,60]):
   resize(session,width,30);time.sleep(.6)
   result[f'w{width}_{index}']=cap(session,out,side,f'w{width}-{index}')
  # Return to width 60, then exercise height-driven row constraints and restore.
  for height in [12,10,30]:
   resize(session,60,height);time.sleep(.6)
   result[f'h{height}']=cap(session,out,side,f'h{height}')
  return result
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def cursor_match(a,b):
 if a.get('visible') or b.get('visible'):return a==b
 return a.get('visible') is False and b.get('visible') is False

def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_image_resize.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='attachment-image-resize-proof-'));out=pathlib.Path('docs/ux/attachment-image-resize');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  project=bp.make_project(root,server.server_port);cfg=json.loads((project/'crush.json').read_text());cfg['providers']['local']['models'][0]['capabilities']={'vision':True,'audio':True};(project/'crush.json').write_text(json.dumps(cfg))
  (project/'wide.png').write_bytes(png(1000,100))
  up=launch_run(upbin,'upstream',project,root,out);blood=launch_run(bloodbin,'blood',project,root,out)
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};reports={};geometry={}
 state_dims={'initial':(60,30),'w30_0':(30,30),'w40_1':(40,30),'w60_2':(60,30),'w80_3':(80,30),'w120_4':(120,30),'w60_5':(60,30),'h12':(60,12),'h10':(60,10),'h30':(60,30)}
 for state in up:
  comparisons[f'{state}_cursor_exact']=cursor_match(up[state]['cursor'],blood[state]['cursor'])
  comparisons[f'{state}_row_count_exact']=len(up[state]['dialog'])==len(blood[state]['dialog'])
  comparisons[f'{state}_outer_width_exact']=bool(up[state]['dialog'] and blood[state]['dialog'] and len(up[state]['dialog'][0])==len(blood[state]['dialog'][0]))
  width,height=state_dims[state]
  expected=expected_image(1000,100,width,height)
  geometry[state]={'expected':expected,'upstream_outer_width':len(up[state]['dialog'][0]) if up[state]['dialog'] else 0,'blood_outer_width':len(blood[state]['dialog'][0]) if blood[state]['dialog'] else 0,'upstream_outer_height':len(up[state]['dialog']),'blood_outer_height':len(blood[state]['dialog'])}
  comparisons[f'{state}_upstream_expected_geometry']=bool(up[state]['dialog'] and len(up[state]['dialog'])==expected['outer_height'] and len(up[state]['dialog'][0])==expected['outer_width'])
  comparisons[f'{state}_blood_expected_geometry']=bool(blood[state]['dialog'] and len(blood[state]['dialog'])==expected['outer_height'] and len(blood[state]['dialog'][0])==expected['outer_width'])
  for i,(a,b) in enumerate(zip(up[state]['dialog'],blood[state]['dialog'])):
   cmp=compare_rows(a,b);reports[f'{state}_dialog_row{i}']=cmp;comparisons[f'{state}_dialog_row{i}_canonical_cell_sgr_exact']=cmp['cells']==0
 report={'date':'2027-01-02','purpose':'Prove attachment image preview width/height resize reflow against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions begin at 60x30 with a deterministic 1000x100 PNG preview open, resize through widths 30, 40, 60, 80, 120, and back to 60 at height 30, then through heights 12, 10, and back to 30 at width 60. Dialog rectangles are auto-detected from actual border positions and compared as canonical terminal cells plus SGR state.','scope_limitations':['Only the measured solid-color PNG and xterm/tmux fallback cell size are proven. Kitty/tmux image bytes and actual pixels, negotiated cell-pixel sizes, rapid resize oscillation/intermediate frames, narrow below 30 columns, very short heights below 10 rows, other aspect ratios, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'geometry':geometry,'upstream':up,'blood':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-image-resize-proof-2027-01-02.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
