#!/usr/bin/env python3
"""Paired physical proof for attachment filename/width truncation and N-more rendering."""
import base64,hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from cell_sgr_compare import parse_cells
from tui_file_paste import PNG,escaped,paste_text
LONG='abcdefghijklmnopqrstuvwxyz.png'
def rows(raw,indices):
 lines=raw.splitlines();return [parse_cells(lines[i]) if i<len(lines) else [] for i in indices]
def make_project(root,port):
 project=bp.make_project(root,port);cfg=json.loads((project/'crush.json').read_text());cfg['providers']['local']['models'][0]['capabilities']={'vision':True,'audio':True};(project/'crush.json').write_text(json.dumps(cfg))
 (project/LONG).write_bytes(PNG)
 for n in 'abcdef':(project/f'{n}.png').write_bytes(PNG)
 return project
def cap(session,out,side,name):
 raw=capture_sgr(session,out/f'{side}-{name}.sgr.txt')
 return {'cursor':cursor_state(session),'rows':rows(raw,[23,24,25,26])}
def run_case(binary,side,project,root,out,case,width,names,focus_rights=0):
 data=root/f'data-{case}-{side}';data.mkdir();session,_=bp.launch(binary,side,project,data,width,30,f'aw{case[:4]}{side}',global_data=root/f'global-{case}-{side}')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} {case} no landing')
  for name in names:paste_text(session,escaped(project/name));time.sleep(.22)
  bp.send(session,'x');time.sleep(.2)
  result={'base':cap(session,out,side,case+'-base')}
  if focus_rights:
   subprocess.run(['tmux','send-keys','-t',session,'M-a'],check=True);time.sleep(.2)
   for _ in range(focus_rights):subprocess.run(['tmux','send-keys','-t',session,'Right'],check=True);time.sleep(.06)
   time.sleep(.2);result['focused']=cap(session,out,side,case+'-focused')
  return result
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def cursor_match(a,b):
 if a.get('visible') or b.get('visible'):return a==b
 return a.get('visible') is False and b.get('visible') is False
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_width.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='attachment-width-proof-'));out=pathlib.Path('docs/ux/attachment-width');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 cases={
  'long60':(60,[LONG],0),
  'many60':(60,[f'{n}.png' for n in 'abcdef'],0),
  'many80':(80,[f'{n}.png' for n in 'abcdef'],0),
  'narrowfirst30':(30,[LONG,'a.png','b.png'],0),
  'focusclamp60':(60,[f'{n}.png' for n in 'abcdef'],5),
 }
 try:
  project=make_project(root,server.server_port)
  up={c:run_case(upbin,'upstream',project,root,out,c,*args) for c,args in cases.items()}
  blood={c:run_case(bloodbin,'blood',project,root,out,c,*args) for c,args in cases.items()}
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};reports={}
 for case in cases:
  for state in up[case]:
   comparisons[f'{case}_{state}_cursor_exact']=cursor_match(up[case][state]['cursor'],blood[case][state]['cursor'])
   for i,(a,b) in enumerate(zip(up[case][state]['rows'],blood[case][state]['rows'])):
    cmp=compare_rows(a,b);reports[f'{case}_{state}_row{i}']=cmp;comparisons[f'{case}_{state}_row{i}_canonical_cell_sgr_exact']=cmp['cells']==0
 def text(case,state='base'):return '\n'.join(''.join(ch for ch,_ in row) for row in up[case][state]['rows'])
 comparisons['long_filename_truncates_to_15_cells']='abcdefghijklmn…' in text('long60') and LONG not in text('long60')
 comparisons['many60_shows_three_plus_3_more']='3 more…' in text('many60') and 'd.png' not in text('many60')
 comparisons['many80_shows_five_plus_1_more']='1 more…' in text('many80') and 'f.png' not in text('many80')
 comparisons['focus_right_clamps_to_visible_chip']='3 more…' in text('focusclamp60','focused')
 report={'date':'2026-12-31','purpose':'Prove upstream attachment filename truncation, width packing, N-more rendering, and focus clamping against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions with separately settled paste events. Cases cover a >15-cell filename at 60 columns, six small chips at 60 and 80 columns, first-chip compression with terminal-edge clipping at 30 columns, and alt+a plus five Right keys to prove selection clamps at the visible chip boundary. Rows 23-26 are canonical terminal cells plus SGR state; cursor positions are exact while visible and visibility-only while hidden.','scope_limitations':['Mouse hit-testing/hover, attachment preview, Unicode filename width edge cases, concurrent same-paste ordering, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'upstream_cases':up,'blood_cases':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-width-proof-2026-12-31.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
