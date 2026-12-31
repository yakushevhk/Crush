#!/usr/bin/env python3
"""Paired physical proof for attachment chip keyboard deletion and focus."""
import base64,hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from cell_sgr_compare import parse_cells
from tui_file_paste import PNG,WAV,escaped,paste_text

def rows(raw,indices):
 lines=raw.splitlines();return [parse_cells(lines[i]) if i<len(lines) else [] for i in indices]
def cap(session,out,side,name):
 raw=capture_sgr(session,out/f'{side}-{name}.sgr.txt')
 return {'cursor':cursor_state(session),'rows':rows(raw,[23,24,25,26])}
def make_project(root,port):
 project=bp.make_project(root,port)
 cfg=json.loads((project/'crush.json').read_text());cfg['providers']['local']['models'][0]['capabilities']={'vision':True,'audio':True};(project/'crush.json').write_text(json.dumps(cfg))
 (project/'img one.png').write_bytes(PNG);(project/'sound.wav').write_bytes(WAV)
 return project
def launch(binary,side,project,root,kind):
 data=root/f'data-{kind}-{side}';data.mkdir()
 session,_=bp.launch(binary,side,project,data,60,30,f'ak{kind[:3]}{side}',global_data=root/f'global-{kind}-{side}')
 if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} {kind} no landing')
 paste_text(session,escaped(project/'img one.png'));time.sleep(.35);paste_text(session,escaped(project/'sound.wav'));time.sleep(.35)
 bp.send(session,'x');time.sleep(.25)
 return session
def run(binary,side,project,root,out):
 result={}
 session=launch(binary,side,project,root,'delete')
 try:
  result['delete_base']=cap(session,out,side,'delete-base')
  bp.send(session,'C-r');time.sleep(.25);result['delete_mode']=cap(session,out,side,'delete-mode')
  bp.send(session,'1');time.sleep(.25);result['after_digit']=cap(session,out,side,'after-digit')
  bp.send(session,'C-r');time.sleep(.2);result['delete_all_mode']=cap(session,out,side,'delete-all-mode')
  bp.send(session,'r');time.sleep(.25);result['after_delete_all']=cap(session,out,side,'after-delete-all')
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 session=launch(binary,side,project,root,'focus')
 try:
  result['focus_base']=cap(session,out,side,'focus-base')
  subprocess.run(['tmux','send-keys','-t',session,'M-a'],check=True);time.sleep(.25);result['focus_first']=cap(session,out,side,'focus-first')
  subprocess.run(['tmux','send-keys','-t',session,'Right'],check=True);time.sleep(.2);result['focus_second']=cap(session,out,side,'focus-second')
  subprocess.run(['tmux','send-keys','-t',session,'BSpace'],check=True);time.sleep(.25);result['after_focus_remove']=cap(session,out,side,'after-focus-remove')
  bp.send(session,'z');time.sleep(.25);result['after_focus_type']=cap(session,out,side,'after-focus-type')
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 return result
def cursor_match(a,b):
 if a.get('visible') or b.get('visible'):return a==b
 return a.get('visible') is False and b.get('visible') is False
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_keys.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='attachment-keys-proof-'));out=pathlib.Path('docs/ux/attachment-keys');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  project=make_project(root,server.server_port)
  up=run(upbin,'upstream',project,root,out)
  blood=run(bloodbin,'blood',project,root,out)
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};reports={}
 for state in up:
  comparisons[f'{state}_cursor_exact']=cursor_match(up[state]['cursor'],blood[state]['cursor'])
  for i,(a,b) in enumerate(zip(up[state]['rows'],blood[state]['rows'])):
   cmp=compare_rows(a,b);reports[f'{state}_row{i}']=cmp;comparisons[f'{state}_row{i}_canonical_cell_sgr_exact']=cmp['cells']==0
 # Behavioral checks independent of color comparison.
 def text(result,state):return '\n'.join(''.join(ch for ch,_ in row) for row in result[state]['rows'])
 comparisons['digit_removes_second_chip']='img one.png' in text(up,'after_digit') and 'sound.wav' not in text(up,'after_digit')
 comparisons['delete_all_clears_chips']='sound.wav' not in text(up,'after_delete_all') and 'img one.png' not in text(up,'after_delete_all')
 comparisons['focus_remove_keeps_first_selected']='img one.png' in text(up,'after_focus_remove') and 'sound.wav' not in text(up,'after_focus_remove')
 comparisons['ordinary_key_returns_to_editor']= 'xz' in text(up,'after_focus_type')
 report={'date':'2026-12-31','purpose':'Prove attachment chip keyboard deletion and focus lifecycle against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions at 60x30 with synthetic PNG/WAV file paths pasted in separate settled paste events. Rows 23-26 and tmux hardware cursor state are compared exactly while visible and by visibility while hidden as canonical cells plus SGR state for ctrl+r delete mode, indexed deletion, ctrl+r+r delete-all, alt+a focus, Right selection, Backspace removal, and ordinary-key return to editing.','scope_limitations':['Mouse hit-testing/hover, attachment preview dialog, width truncation/N-more behavior, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'upstream_states':up,'blood_states':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-keys-proof-2026-12-31.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
