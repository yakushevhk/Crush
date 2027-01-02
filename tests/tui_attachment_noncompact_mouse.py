#!/usr/bin/env python3
"""Paired physical proof for noncompact chat attachment width packing and mouse hit bounds."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from cell_sgr_compare import parse_cells
from tui_file_paste import PNG,escaped,paste_text

def raw(session,seq):subprocess.run(['tmux','send-keys','-t',session,'-l',seq],check=True)
def click(session,col,row):raw(session,f'\x1b[<0;{col};{row}M');time.sleep(.04);raw(session,f'\x1b[<0;{col};{row}m')
def chip_row(lines):
 for i,line in enumerate(lines):
  plain=''.join(ch for ch,_ in parse_cells(line))
  if 'a0.png' in plain:return i,plain
 raise AssertionError('attachment row not found')
def cap(session,out,side,name):
 rawout=capture_sgr(session,out/f'{side}-{name}.sgr.txt')
 lines=rawout.splitlines();ri,plain=chip_row(lines)
 return {'cursor':cursor_state(session),'attachment_row':parse_cells(lines[ri]),'row_index':ri,'dialog_rows':[parse_cells(lines[i]) for i in range(10,19) if i<len(lines)],'plain':plain}
def make_project(root,port):
 project=bp.make_project(root,port);cfg=json.loads((project/'crush.json').read_text());cfg['providers']['local']['models'][0]['capabilities']={'vision':True,'audio':True};(project/'crush.json').write_text(json.dumps(cfg))
 for name in [f'{n}0.png' for n in 'abcdef']:(project/name).write_bytes(PNG)
 return project
def run(binary,side,project,root,out):
 data=root/f'data-{side}';data.mkdir(parents=True);session,_=bp.launch(binary,side,project,data,120,30,'anc'+side[:2],global_data=root/f'global-{side}')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  bp.type_prompt(session,"!printf 'chat-ready\\n'");time.sleep(.8)
  for name in [f'{n}0.png' for n in 'abcdef']:
   paste_text(session,escaped(project/name));time.sleep(.24)
  time.sleep(.15);result={'base':cap(session,out,side,'base')}
  row=result['base']['row_index']+1
  plain=result['base']['plain']
  fifth_col=plain.find('e0.png')+3
  click(session,fifth_col,row);time.sleep(.35);result['fifth_open']=cap(session,out,side,'fifth-open')
  bp.send(session,'Escape');time.sleep(.2)
  hidden_col=len(plain)-4
  click(session,hidden_col,row);time.sleep(.25);result['more_click']=cap(session,out,side,'more-click')
  return result
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def cursor_match(a,b):
 if a.get('visible') or b.get('visible'):return a==b
 return a.get('visible') is False and b.get('visible') is False
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_noncompact_mouse.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='attachment-noncompact-'));out=pathlib.Path('docs/ux/attachment-noncompact-mouse');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  project=make_project(root,server.server_port)
  up=run(upbin,'upstream',project,root,out);blood=run(bloodbin,'blood',project,root,out)
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};reports={}
 for state in up:
  comparisons[f'{state}_cursor_exact']=cursor_match(up[state]['cursor'],blood[state]['cursor'])
  cmp=compare_rows(up[state]['attachment_row'],blood[state]['attachment_row']);reports[f'{state}_attachment_row']=cmp;comparisons[f'{state}_attachment_row_canonical_cell_sgr_exact']=cmp['cells']==0
  for i,(a,b) in enumerate(zip(up[state]['dialog_rows'],blood[state]['dialog_rows'])):
   cmp=compare_rows(a,b);reports[f'{state}_dialog_row{i}']=cmp;comparisons[f'{state}_dialog_row{i}_canonical_cell_sgr_exact']=cmp['cells']==0
 def text(result,state):return ''.join(ch for ch,_ in result[state]['attachment_row'])
 def alltext(result,state):return text(result,state)+'\n'+'\n'.join(''.join(ch for ch,_ in row) for row in result[state]['dialog_rows'])
 comparisons['noncompact_width_hides_sixth_chip']='f0.png' not in text(up,'base') and '1 more' in text(up,'base')
 comparisons['fifth_visible_chip_preview_opens']='e0.png' in alltext(up,'fifth_open') and 'esc exit' in alltext(up,'fifth_open')
 comparisons['more_hint_click_does_not_open_or_remove']='esc exit' not in alltext(up,'more_click') and 'a0.png' in text(up,'more_click')
 report={'date':'2027-01-02','purpose':'Prove attachment width packing and mouse hit bounds in noncompact 120x30 chat layout against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions enter chat with a synchronous bang shell item, then paste six equal-width PNG attachments. The attachment row is located dynamically; canonical terminal cells plus SGR state are compared for that row and central preview-dialog rows. A click on the fifth visible chip probes preview behavior, and a click inside the N-more hint probes non-hit behavior.','scope_limitations':['Only 120x30 noncompact geometry and equal-width PNG fixtures are proven. Exact x positions are discovered from rendered text rather than fixed. Other widths, Unicode filenames, resize transitions, drag selection, native clipboard, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'upstream':up,'blood':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-noncompact-mouse-proof-2027-01-02.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
