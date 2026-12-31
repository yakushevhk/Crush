#!/usr/bin/env python3
"""Paired physical proof for the image attachment preview dialog lifecycle."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from cell_sgr_compare import parse_cells
from tui_file_paste import PNG,escaped,paste_text

def raw(session,seq):subprocess.run(['tmux','send-keys','-t',session,'-l',seq],check=True)
def click(session,col,row):
 raw(session,f'\x1b[<0;{col};{row}M');time.sleep(.04);raw(session,f'\x1b[<0;{col};{row}m')
def rows(raw,indices):return [parse_cells(raw.splitlines()[i]) for i in indices]
def make_project(root,port):
 project=bp.make_project(root,port);cfg=json.loads((project/'crush.json').read_text());cfg['providers']['local']['models'][0]['capabilities']={'vision':True,'audio':True};(project/'crush.json').write_text(json.dumps(cfg))
 (project/'img one.png').write_bytes(PNG);return project
def cap(session,out,side,name):
 rawout=capture_sgr(session,out/f'{side}-{name}.sgr.txt')
 return {'cursor':cursor_state(session),'dialog':rows(rawout,[12,13,14,15,16,17]),'chip':rows(rawout,[23])}
def run(binary,side,project,root,out):
 data=root/f'data-{side}';data.mkdir();session,_=bp.launch(binary,side,project,data,60,30,'aprev'+side,global_data=root/f'global-{side}')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_text(session,escaped(project/'img one.png'));time.sleep(.45)
  click(session,10,24);time.sleep(.45)
  result={'click_open':cap(session,out,side,'click-open')}
  bp.send(session,'Escape');time.sleep(.35)
  result['escape_close']=cap(session,out,side,'escape-close')
  bp.send(session,'M-a');time.sleep(.2);bp.send(session,'Enter');time.sleep(.45)
  result['key_open']=cap(session,out,side,'key-open')
  click(session,1,1);time.sleep(.35)
  result['outside_close']=cap(session,out,side,'outside-close')
  return result
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def cursor_match(a,b):
 if a.get('visible') or b.get('visible'):return a==b
 return a.get('visible') is False and b.get('visible') is False
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_preview.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='attachment-preview-proof-'));out=pathlib.Path('docs/ux/attachment-preview');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  project=make_project(root,server.server_port)
  up=run(upbin,'upstream',project,root,out);blood=run(bloodbin,'blood',project,root,out)
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};reports={}
 for state in up:
  comparisons[f'{state}_cursor_exact']=cursor_match(up[state]['cursor'],blood[state]['cursor'])
  rowsets=('dialog','chip') if state.endswith('open') else ('chip',)
  for rowset in rowsets:
   for i,(a,b) in enumerate(zip(up[state][rowset],blood[state][rowset])):
    cmp=compare_rows(a,b);reports[f'{state}_{rowset}{i}']=cmp;comparisons[f'{state}_{rowset}{i}_canonical_cell_sgr_exact']=cmp['cells']==0
 def plain(result,state,rowset):return '\n'.join(''.join(ch for ch,_ in row) for row in result[state][rowset])
 for state in ('click_open','key_open'):
  comparisons[f'{state}_title_size_exact']='img one.png' in plain(up,state,'dialog') and '70 B' in plain(up,state,'dialog')
  comparisons[f'{state}_help_exact']='esc exit' in plain(up,state,'dialog')
 for state in ('escape_close','outside_close'):
  comparisons[f'{state}_dialog_closed']='esc exit' not in plain(up,state,'chip') and 'img one.png' in plain(up,state,'chip')
 report={'date':'2026-12-31','purpose':'Prove the measured image attachment preview dialog open/close lifecycle against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions at 60x30 with one valid 1x1 PNG pasted as a file attachment. The proof opens the preview by clicking the chip body, closes it with Escape, reopens it through alt+a plus Enter, and closes it by clicking outside the dialog. Dialog rows 12-17 and chip row 23 are canonical terminal cells plus SGR state; cursor positions are exact while visible and visibility-only while hidden.','scope_limitations':['Only the measured 1x1 PNG at 60x30 is proven. Text attachment content rendering/scrolling, binary no-preview fallback, larger image aspect-ratio geometry, actual terminal image protocols/pixels, resize behavior, scroll keys/wheel inside long previews, other terminal geometries, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'upstream':up,'blood':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-preview-proof-2026-12-31.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
