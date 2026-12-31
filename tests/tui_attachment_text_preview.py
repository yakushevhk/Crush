#!/usr/bin/env python3
"""Paired physical proof for text attachment preview rendering and scrolling."""
import hashlib,json,pathlib,re,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from cell_sgr_compare import DEFAULT_STYLE
from tui_large_paste import paste_text

def raw(session,seq):subprocess.run(['tmux','send-keys','-t',session,'-l',seq],check=True)
def click(session,col,row):
 raw(session,f'\x1b[<0;{col};{row}M');time.sleep(.04);raw(session,f'\x1b[<0;{col};{row}m')

def parse_lines_carry(lines):
 rows=[];style=dict(DEFAULT_STYLE)
 for text in lines:
  out=[];i=0
  while i<len(text):
   if text[i]=='\x1b':
    match=re.match(r'\x1b\[([0-9;]*)m',text[i:])
    if match:
     parts=[int(x) if x else 0 for x in match.group(1).split(';')];j=0
     while j<len(parts):
      code=parts[j]
      if code==0:style=dict(DEFAULT_STYLE)
      elif code==1:style['bold']=True
      elif code==3:style['italic']=True
      elif code==4:style['underline']=True
      elif code==7:style['reverse']=True
      elif code==9:style['strike']=True
      elif code==22:style['bold']=False
      elif code==23:style['italic']=False
      elif code==24:style['underline']=False
      elif code==27:style['reverse']=False
      elif code==29:style['strike']=False
      elif 30<=code<=37:style['fg']=code-30
      elif 90<=code<=97:style['fg']=code-90+8
      elif code==39:style['fg']=None
      elif 40<=code<=47:style['bg']=code-40
      elif 100<=code<=107:style['bg']=code-100+8
      elif code==49:style['bg']=None
      elif code==38 and j+2<len(parts) and parts[j+1]==5:style['fg']=parts[j+2];j+=2
      elif code==48 and j+2<len(parts) and parts[j+1]==5:style['bg']=parts[j+2];j+=2
      j+=1
     i+=len(match.group(0));continue
   out.append((text[i],dict(style)));i+=1
  rows.append(out)
 return rows

def dialog_rows(raw):
 lines=raw.splitlines();parsed=parse_lines_carry(lines)
 top=None;bottom=None;left=None;right=None
 for i,line in enumerate(lines):
  plain=''.join(ch for ch,_ in parsed[i])
  if '╭' in plain:
   top=i;left=plain.index('╭');right=plain.index('╮')
  if left is not None and len(plain)>left and plain[left]=='╰':bottom=i
 if top is None or bottom is None:return []
 return [row[left:right+1] for row in parsed[top:bottom+1]]

def cap(session,out,side,name):
 rawout=capture_sgr(session,out/f'{side}-{name}.sgr.txt')
 return {'cursor':cursor_state(session),'dialog':dialog_rows(rawout)}

def launch_run(binary,side,project,root,out):
 data=root/f'data-{side}';data.mkdir();session,_=bp.launch(binary,side,project,data,60,30,'atxpv'+side,global_data=root/f'global-{side}')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_text(session,'\n'.join(f'short{i}' for i in range(1,12)));time.sleep(.3)
  click(session,10,24);time.sleep(.4)
  result={'short_open':cap(session,out,side,'short-open')}
  bp.send(session,'Escape');time.sleep(.25)
  paste_text(session,'\n'.join(f'line{i}' for i in range(1,41)));time.sleep(.35)
  click(session,30,24);time.sleep(.4)
  result['long_open']=cap(session,out,side,'long-open')
  for _ in range(3):bp.send(session,'Down');time.sleep(.08)
  time.sleep(.25);result['long_down3']=cap(session,out,side,'long-down3')
  bp.send(session,'PageDown');time.sleep(.3);result['long_pgdown']=cap(session,out,side,'long-pgdown')
  bp.send(session,'PageUp');time.sleep(.3);result['long_pgup']=cap(session,out,side,'long-pgup')
  raw(session,'\x1b[<65;30;10M');time.sleep(.3);result['long_wheel_down']=cap(session,out,side,'long-wheel-down')
  raw(session,'\x1b[<64;30;10M');time.sleep(.3);result['long_wheel_up']=cap(session,out,side,'long-wheel-up')
  raw(session,'\x1b[<65;30;10M\x1b[<65;30;10M\x1b[<65;30;10M');time.sleep(.3);result['long_wheel_rapid']=cap(session,out,side,'long-wheel-rapid')
  click(session,1,1);time.sleep(.3);result['outside_closed_chip']={'cursor':cursor_state(session),'raw':capture_sgr(session,out/f'{side}-outside-closed.sgr.txt')}
  raw(session,'\x12r');time.sleep(.25)
  paste_text(session,'\n'.join(['A'*100,'wrap words '+('word '*12).strip()]+[f'line{i}' for i in range(3,12)]));time.sleep(.35)
  click(session,10,24);time.sleep(.4)
  result['wrap_open']=cap(session,out,side,'wrap-open')
  bp.send(session,'Escape');time.sleep(.25)
  raw(session,'\x12r');time.sleep(.25)
  paste_text(session,'\n\n\talpha\r\n\tbeta gamma\r\n'+'\r\n'.join(f'norm{i}' for i in range(3,12))+'\n\n');time.sleep(.35)
  click(session,10,24);time.sleep(.4)
  result['normalized_open']=cap(session,out,side,'normalized-open')
  return result
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def cursor_match(a,b):
 if a.get('visible') or b.get('visible'):return a==b
 return a.get('visible') is False and b.get('visible') is False
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_text_preview.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='attachment-text-preview-proof-'));out=pathlib.Path('docs/ux/attachment-text-preview');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  project=bp.make_project(root,server.server_port)
  up=launch_run(upbin,'upstream',project,root,out);blood=launch_run(bloodbin,'blood',project,root,out)
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};reports={}
 for state in ('short_open','long_open','long_down3','long_pgdown','long_pgup','long_wheel_down','long_wheel_up','long_wheel_rapid','wrap_open','normalized_open'):
  comparisons[f'{state}_cursor_exact']=cursor_match(up[state]['cursor'],blood[state]['cursor'])
  comparisons[f'{state}_row_count_exact']=len(up[state]['dialog'])==len(blood[state]['dialog'])
  for i,(a,b) in enumerate(zip(up[state]['dialog'],blood[state]['dialog'])):
   cmp=compare_rows(a,b);reports[f'{state}_dialog_row{i}']=cmp;comparisons[f'{state}_dialog_row{i}_canonical_cell_sgr_exact']=cmp['cells']==0
 def plain(result,state):return '\n'.join(''.join(ch for ch,_ in row) for row in result[state]['dialog'])
 comparisons['short_size_and_unscrolled_help_exact']='78 B' in plain(up,'short_open') and 'esc exit' in plain(up,'short_open') and 'scroll' not in plain(up,'short_open')
 comparisons['long_size_and_scroll_help_exact']='paste_2.txt' in plain(up,'long_open') and '270 B' in plain(up,'long_open') and '↑/↓ scroll • esc exit' in plain(up,'long_open')
 comparisons['long_initial_line_window_exact']='line1' in plain(up,'long_open') and 'line23' in plain(up,'long_open') and 'line24' not in plain(up,'long_open')
 comparisons['long_down3_line_window_exact']='line4' in plain(up,'long_down3') and 'line26' in plain(up,'long_down3') and 'line27' not in plain(up,'long_down3')
 comparisons['long_pgdown_clamps_to_bottom']='line18' in plain(up,'long_pgdown') and 'line40' in plain(up,'long_pgdown') and 'line17' not in plain(up,'long_pgdown')
 comparisons['long_pgup_returns_to_top']='line1' in plain(up,'long_pgup') and 'line23' in plain(up,'long_pgup')
 comparisons['long_wheel_down_scrolls_three']='line4' in plain(up,'long_wheel_down') and 'line26' in plain(up,'long_wheel_down')
 comparisons['long_wheel_up_returns_to_top']='line1' in plain(up,'long_wheel_up') and 'line23' in plain(up,'long_wheel_up')
 comparisons['rapid_wheel_coalesces_to_one_step']=''.join(ch for ch,_ in up['long_wheel_rapid']['dialog'][3]).strip().startswith('│ line4')
 comparisons['wrap_long_words_exact']='A'*49 in plain(up,'wrap_open') and 'AA' in plain(up,'wrap_open') and 'wrap words word word word word word word word' in plain(up,'wrap_open') and 'word word word word word' in plain(up,'wrap_open')
 comparisons['normalize_space_exact']='    alpha' in plain(up,'normalized_open') and '    beta gamma' in plain(up,'normalized_open') and 'norm11' in plain(up,'normalized_open')
 comparisons['outside_click_closes_dialog']='paste_2.txt' in up['outside_closed_chip']['raw'] and '↑/↓ scroll' not in up['outside_closed_chip']['raw']
 comparisons['outside_close_cursor_exact']=cursor_match(up['outside_closed_chip']['cursor'],blood['outside_closed_chip']['cursor'])
 report={'date':'2026-12-31','purpose':'Prove text attachment preview geometry, content, help, scrolling, and close lifecycle against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions at 60x30. An 11-line paste opens a short preview, then a 40-line paste opens a scrolling preview. Dialog rectangles are cropped exactly at columns 9-50 and compared as canonical terminal cells plus SGR state. Unlike row-local parsing, SGR state is carried across capture lines so tmux attribute elision is interpreted as terminal screen state. The proof also presses Down three times, exercises PageDown/PageUp and three-line mouse-wheel scrolling plus a same-direction rapid-wheel coalescing burst, closes the long preview with an outside click, opens a hard/word-wrapped long-line preview, and opens a CR/LF/tab/leading-trailing-newline normalization preview.','scope_limitations':['Only ASCII short lines at 60x30 are proven. Syntax highlighting for recognized file types, broader word/hyphen/Unicode wrapping edge cases, control-character edge cases beyond CR/LF/tab normalization, 2000-line truncation, sub-16ms wheel timestamp/direction edge cases beyond the measured same-direction burst, resize behavior, actual image pixels, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'upstream':{k:v for k,v in up.items() if k!='outside_closed_chip'},'blood':{k:v for k,v in blood.items() if k!='outside_closed_chip'},'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-text-preview-proof-2026-12-31.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
