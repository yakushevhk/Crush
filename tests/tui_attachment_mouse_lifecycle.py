#!/usr/bin/env python3
"""Paired physical proof for attachment mouse click timing, double-click guard, and compressed hit bounds."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from cell_sgr_compare import parse_cells
from tui_file_paste import PNG,escaped,paste_text
LONG='abcdefghijklmnopqrstuvwxyz.png'

def raw(session,seq):subprocess.run(['tmux','send-keys','-t',session,'-l',seq],check=True)
def press(session,col,row):raw(session,f'\x1b[<0;{col};{row}M')
def release(session,col,row):raw(session,f'\x1b[<0;{col};{row}m')
def click(session,col,row):press(session,col,row);time.sleep(.04);release(session,col,row)
def move(session,col,row):raw(session,f'\x1b[<35;{col};{row}M')
def rows(rawout):return [parse_cells(rawout.splitlines()[i]) if i<len(rawout.splitlines()) else [] for i in list(range(10,19))+[23]]
def cap(session,out,side,name):
 rawout=capture_sgr(session,out/f'{side}-{name}.sgr.txt')
 return {'cursor':cursor_state(session),'rows':rows(rawout),'raw':rawout}
def plain_row(result,state,row_index=9):
 row=result[state]['rows'][row_index]
 return ''.join(ch for ch,_ in row)
def plain_all(result,state):return '\n'.join(''.join(ch for ch,_ in row) for row in result[state]['rows'])
def make_project(root,port):
 project=bp.make_project(root,port);cfg=json.loads((project/'crush.json').read_text());cfg['providers']['local']['models'][0]['capabilities']={'vision':True,'audio':True};(project/'crush.json').write_text(json.dumps(cfg))
 for name in ['aaa.png','bbb.png','a0.png','b0.png','c0.png','d0.png','e0.png','f0.png','a.png','b.png',LONG]:(project/name).write_bytes(PNG)
 return project
def launch(binary,side,project,root,case,width):
 data=root/f'data-{case}-{side}';data.mkdir(parents=True)
 return bp.launch(binary,side,project,data,width,30,f'aml{case[:3]}{side[:2]}',global_data=root/f'global-{case}-{side}')[0]
def paste_many(session,project,names):
 for name in names:
  paste_text(session,escaped(project/name));time.sleep(.24)
def remove_x(result,state='base'):
 row=result[state]['rows'][9]
 for i,(ch,_style) in enumerate(row):
  if ch=='✕':return i+1
 raise AssertionError('no remove button in attachment row')
def run_double(binary,side,project,root,out):
 session=launch(binary,side,project,root,'double',60)
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_many(session,project,['aaa.png','bbb.png']);time.sleep(.15)
  result={'base':cap(session,out,side,'double-base')}
  col=remove_x(result)
  press(session,col,24);time.sleep(.15);result['first_press_before_release']=cap(session,out,side,'double-first-press')
  release(session,col,24);time.sleep(.08)
  click(session,col,24);time.sleep(.18);result['fast_second_click']=cap(session,out,side,'double-fast-second')
  time.sleep(.46);click(session,col,24);time.sleep(.2);result['delayed_third_click']=cap(session,out,side,'double-delayed-third')
  return result
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def run_overflow(binary,side,project,root,out):
 session=launch(binary,side,project,root,'overflow',60)
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_many(session,project,[f'{n}0.png' for n in 'abcdef']);time.sleep(.15)
  result={'base':cap(session,out,side,'overflow-base')}
  click(session,34,24);time.sleep(.35);result['third_open']=cap(session,out,side,'overflow-third-open')
  bp.send(session,'Escape');time.sleep(.2)
  move(session,50,24);time.sleep(.18);result['hover_more']=cap(session,out,side,'overflow-hover-more')
  click(session,50,24);time.sleep(.25);result['more_click']=cap(session,out,side,'overflow-more-click')
  click(session,20,24);time.sleep(.35);result['second_open']=cap(session,out,side,'overflow-second-open')
  return result
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def run_compressed(binary,side,project,root,out):
 session=launch(binary,side,project,root,'compressed',30)
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_many(session,project,[LONG,'a.png','b.png']);time.sleep(.15)
  result={'base':cap(session,out,side,'compressed-base')}
  col=remove_x(result)
  click(session,col,24);time.sleep(.25);result['compressed_remove']=cap(session,out,side,'compressed-remove')
  click(session,5,24);time.sleep(.35);result['compressed_open']=cap(session,out,side,'compressed-open')
  return result
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def cursor_match(a,b):
 if a.get('visible') or b.get('visible'):return a==b
 return a.get('visible') is False and b.get('visible') is False
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_mouse_lifecycle.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='attachment-mouse-lifecycle-'));out=pathlib.Path('docs/ux/attachment-mouse-lifecycle');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  project=make_project(root,server.server_port)
  up={
   'double':run_double(upbin,'upstream',project,root,out),
   'overflow':run_overflow(upbin,'upstream',project,root,out),
   'compressed':run_compressed(upbin,'upstream',project,root,out),
  }
  blood={
   'double':run_double(bloodbin,'blood',project,root,out),
   'overflow':run_overflow(bloodbin,'blood',project,root,out),
   'compressed':run_compressed(bloodbin,'blood',project,root,out),
  }
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};reports={}
 for case in up:
  for state in up[case]:
   comparisons[f'{case}_{state}_cursor_exact']=cursor_match(up[case][state]['cursor'],blood[case][state]['cursor'])
   for i,(a,b) in enumerate(zip(up[case][state]['rows'],blood[case][state]['rows'])):
    if i < 9 and 'open' not in state:continue
    cmp=compare_rows(a,b);reports[f'{case}_{state}_row{i}']=cmp;comparisons[f'{case}_{state}_row{i}_canonical_cell_sgr_exact']=cmp['cells']==0
 def upplain(case,state):return plain_all(up[case],state)
 comparisons['first_chip_removed_on_press_before_release']='aaa.png' not in upplain('double','first_press_before_release') and 'bbb.png' in upplain('double','first_press_before_release')
 comparisons['fast_second_click_is_guarded']='bbb.png' in upplain('double','fast_second_click')
 comparisons['delayed_same_cell_click_removes_next_chip']='bbb.png' not in upplain('double','delayed_third_click')
 comparisons['third_visible_chip_preview_opens']='c0.png' in upplain('overflow','third_open') and 'esc exit' in upplain('overflow','third_open')
 comparisons['more_hint_click_does_not_open_or_remove']='esc exit' not in upplain('overflow','more_click') and 'a0.png' in upplain('overflow','more_click')
 comparisons['second_visible_chip_preview_opens']='b0.png' in upplain('overflow','second_open') and 'esc exit' in upplain('overflow','second_open')
 comparisons['compressed_remove_hits_first_chip']=LONG not in upplain('compressed','compressed_remove')
 comparisons['compressed_body_click_opens_remaining_chip']='a.png' in upplain('compressed','compressed_open') and 'esc exit' in upplain('compressed','compressed_open')
 report={'date':'2027-01-02','purpose':'Prove attachment mouse press timing, double-click activation guard, visible/overflow hit bounds, and compressed first-chip hit testing against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions. At 60x30, two equal-width chips probe removal immediately after press before release, a fast repeated same-cell click, and a delayed same-cell click; six equal-width chips probe third/second visible-chip preview clicks and N-more hover/click inactivity. At 30x30, a compressed long first chip is located by its rendered remove glyph and probed, followed by a body click on the remaining compressed chip. Rows 10-18 and 23-25 are canonical terminal cells plus SGR state; cursor positions are exact while visible and visibility-only while hidden.','scope_limitations':['Only the measured geometries and simple PNG fixtures are proven. Right/middle buttons, drag selection, touch/pixel reports, resize interaction, compressed hit positions at additional widths, Unicode filenames, narrow landing/editor clipping outside the preview dialog rows, native clipboard, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'upstream':up,'blood':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-mouse-lifecycle-proof-2027-01-02.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
