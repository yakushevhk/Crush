#!/usr/bin/env python3
"""Paired physical proof for attachment chip mouse hover and remove-hit behavior."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from cell_sgr_compare import parse_cells
from tui_file_paste import PNG,WAV,escaped,paste_text

def raw(session,seq):subprocess.run(['tmux','send-keys','-t',session,'-l',seq],check=True)
def move(session,col,row):raw(session,f'\x1b[<35;{col};{row}M')
def click(session,col,row):
 raw(session,f'\x1b[<0;{col};{row}M');time.sleep(.04);raw(session,f'\x1b[<0;{col};{row}m')
def rows(raw):return [parse_cells(raw.splitlines()[i]) for i in [23,24,25]]
def make_project(root,port):
 project=bp.make_project(root,port);cfg=json.loads((project/'crush.json').read_text());cfg['providers']['local']['models'][0]['capabilities']={'vision':True,'audio':True};(project/'crush.json').write_text(json.dumps(cfg))
 (project/'img one.png').write_bytes(PNG);(project/'sound.wav').write_bytes(WAV);return project
def cap(session,out,side,name):
 rawout=capture_sgr(session,out/f'{side}-{name}.sgr.txt')
 return {'cursor':cursor_state(session),'rows':rows(rawout)}
def run(binary,side,project,root,out):
 data=root/f'data-{side}';data.mkdir();session,_=bp.launch(binary,side,project,data,60,30,'amouse'+side,global_data=root/f'global-{side}')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_text(session,escaped(project/'img one.png'));time.sleep(.3)
  paste_text(session,escaped(project/'sound.wav'));time.sleep(.35)
  bp.send(session,'x');time.sleep(.2)
  result={'base':cap(session,out,side,'base')}
  move(session,10,24);time.sleep(.25);result['hover_name']=cap(session,out,side,'hover-name')
  move(session,19,24);time.sleep(.25);result['hover_remove']=cap(session,out,side,'hover-remove')
  move(session,10,25);time.sleep(.25);result['hover_leave']=cap(session,out,side,'hover-leave')
  move(session,19,24);time.sleep(.12)
  click(session,19,24);time.sleep(.35);result['after_remove']=cap(session,out,side,'after-remove')
  return result
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def cursor_match(a,b):
 if a.get('visible') or b.get('visible'):return a==b
 return a.get('visible') is False and b.get('visible') is False
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_mouse.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='attachment-mouse-proof-'));out=pathlib.Path('docs/ux/attachment-mouse');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  project=make_project(root,server.server_port)
  up=run(upbin,'upstream',project,root,out);blood=run(bloodbin,'blood',project,root,out)
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};reports={}
 for state in up:
  comparisons[f'{state}_cursor_exact']=cursor_match(up[state]['cursor'],blood[state]['cursor'])
  for i,(a,b) in enumerate(zip(up[state]['rows'],blood[state]['rows'])):
   cmp=compare_rows(a,b);reports[f'{state}_row{i}']=cmp;comparisons[f'{state}_row{i}_canonical_cell_sgr_exact']=cmp['cells']==0
 def plain(result,state):return '\n'.join(''.join(ch for ch,_ in row) for row in result[state]['rows'])
 comparisons['hover_name_uses_focus_colors']=up['hover_name']['rows'][0][1][1].get('bg')==72
 comparisons['hover_remove_uses_destructive_background']=up['hover_remove']['rows'][0][17][1].get('bg')==204
 comparisons['hover_leave_restores_normal_colors']=up['hover_leave']['rows'][0]==up['base']['rows'][0]
 comparisons['click_remove_deletes_first_chip']='img one.png' not in plain(up,'after_remove') and 'sound.wav' in plain(up,'after_remove')
 report={'date':'2026-12-31','purpose':'Prove attachment chip mouse hover styling, hit testing, and click removal against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions at 60x30 with two settled pasted file attachments. Synthetic SGR mouse-motion events probe the filename region, remove-button region, and row-exit behavior; a synthetic SGR click probes remove-button deletion. Rows 23-25 are canonical terminal cells plus SGR state; cursor positions are exact while visible and visibility-only while hidden.','scope_limitations':['Only one measured 60x30 geometry is proven. Clicking the chip body opens the upstream preview dialog, but preview behavior is not yet implemented and is not claimed. Drag selection, click-to-focus details, compressed/overflow chip hit bounds, touch/pixel mouse reports, resize interaction, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'upstream':up,'blood':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-mouse-proof-2026-12-31.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
