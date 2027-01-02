#!/usr/bin/env python3
"""Paired physical proof for Unicode attachment filename width, truncation, and mouse hit bounds."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time,unicodedata,wcwidth
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_file_paste import PNG,escaped,paste_text
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from cell_sgr_compare import parse_cells,blank_dynamic_placeholders
ZWJ='👩\u200d🚀'*4+'.png'
VS16='⚠️'*5+'.png'
CJK='東京'*5+'.png'
COMBINING='e\u0301'*10+'.png'
CASES={'zwj':ZWJ,'vs16':VS16,'cjk':CJK,'combining':COMBINING}

def base_width(ch):
 if ch=='\u200d' or unicodedata.combining(ch):return 0
 w=wcwidth.wcwidth(ch)
 return max(w,0)
def cell_col_before(text,target):
 width=0;i=0
 while i<len(text):
  if text[i]==target:return width
  w=base_width(text[i]);i+=1
  joined=False
  while i<len(text):
   ch=text[i]
   if unicodedata.combining(ch):
    i+=1;continue
   if ch=='️':
    w=max(w,2);i+=1;continue
   if ch=='\u200d' and i+1<len(text):
    w=max(w,base_width(text[i+1]),2);joined=True;i+=2;continue
   break
  width += w
 return None


def gridify_cells(cells,width=60):
 # tmux capture concatenates non-empty cell text and omits wide continuations.
 # Reconstruct terminal columns with the same legacy wcwidth model used by tmux 3.2:
 # zero-width joiners/selectors/marks belong to the preceding cell, while East-Asian
 # wide scalars reserve a following continuation cell.
 grid=[(' ',{}) for _ in range(width)]
 pos=0;last=None
 for ch,style in cells:
  cw=wcwidth.wcwidth(ch)
  if ch=='\u200d' or unicodedata.combining(ch) or cw==0:
   if last is not None and grid[last][0]!=' ':
    old,old_style=grid[last];grid[last]=(old+ch,old_style)
   continue
  if cw<0:cw=0
  if pos<width:grid[pos]=(ch,style)
  last=pos
  pos+=max(cw,1)
 return grid

def logical_text_from_grid(row):
 # Hit-testing happens in the application's logical grapheme-width coordinate
 # space, not in the wcwidth terminal raster space reconstructed above. Drop
 # wide-cell continuations, then measure the remaining text as upstream does.
 out=[];skip=False
 for ch,_style in row:
  if skip:
   skip=False;continue
  out.append(ch)
  if ch and wcwidth.wcwidth(ch[0])==2:skip=True
 return ''.join(out)

def raw(session,seq):subprocess.run(['tmux','send-keys','-t',session,'-l',seq],check=True)
def click(session,col,row):raw(session,f'\x1b[<0;{col};{row}M');time.sleep(.04);raw(session,f'\x1b[<0;{col};{row}m')
def rows(rawout):return [gridify_cells(blank_dynamic_placeholders(parse_cells(rawout.splitlines()[i]))) if i<len(rawout.splitlines()) else [] for i in list(range(10,19))+[23]]
def cap(session,out,side,case,name):
 rawout=capture_sgr(session,out/f'{side}-{case}-{name}.sgr.txt')
 return {'cursor':cursor_state(session),'rows':rows(rawout)}
def make_project(root,port):
 project=bp.make_project(root,port);cfg=json.loads((project/'crush.json').read_text());cfg['providers']['local']['models'][0]['capabilities']={'vision':True,'audio':True};(project/'crush.json').write_text(json.dumps(cfg))
 for name in CASES.values():(project/name).write_bytes(PNG)
 return project
def run_case(binary,side,project,root,out,case,name):
 data=root/f'data-uwidth-{case}-{side}';data.mkdir(parents=True);session,_=bp.launch(binary,side,project,data,60,30,f'au{case[:2]}{side[:2]}',global_data=root/f'global-uwidth-{case}-{side}')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_text(session,escaped(project/name));time.sleep(.35)
  result={'base':cap(session,out,side,case,'base')}
  click(session,7,24);time.sleep(.35);result['body_open']=cap(session,out,side,case,'body-open')
  bp.send(session,'Escape');time.sleep(.16)
  # The remove glyph position is rendered output, so discover it rather than assuming ASCII geometry.
  row=result['base']['rows'][9]
  text=''.join(ch for ch,_ in row)
  logical_text=logical_text_from_grid(row)
  width_before=cell_col_before(logical_text,'✕')
  remove_col=None if width_before is None else width_before+1
  if remove_col is not None:
   click(session,remove_col,24);time.sleep(.22);result['after_remove']=cap(session,out,side,case,'after-remove')
  return result
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def cursor_match(a,b):
 if a.get('visible') or b.get('visible'):return a==b
 return a.get('visible') is False and b.get('visible') is False
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_unicode_width.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='attachment-unicode-width-'));out=pathlib.Path('docs/ux/attachment-unicode-width');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  project=make_project(root,server.server_port)
  up={case:run_case(upbin,'upstream',project,root,out,case,name) for case,name in CASES.items()}
  blood={case:run_case(bloodbin,'blood',project,root,out,case,name) for case,name in CASES.items()}
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};reports={}
 for case in CASES:
  for state in up[case]:
   if state not in blood[case]:comparisons[f'{case}_{state}_present_in_blood']=False;continue
   comparisons[f'{case}_{state}_cursor_exact']=cursor_match(up[case][state]['cursor'],blood[case][state]['cursor'])
   for i,(a,b) in enumerate(zip(up[case][state]['rows'],blood[case][state]['rows'])):
    cmp=compare_rows(a,b);reports[f'{case}_{state}_row{i}']=cmp;comparisons[f'{case}_{state}_row{i}_canonical_cell_sgr_exact']=cmp['cells']==0
  if 'after_remove' in up[case]:
   text=''.join(ch for ch,_ in up[case]['after_remove']['rows'][9])
   comparisons[f'{case}_remove_deletes_chip']=CASES[case].split('.')[0][:2] not in text and '✕' not in text
 report={'date':'2027-01-02','purpose':'Prove Unicode grapheme filename width/truncation and attachment mouse hit bounds against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real 60x30 tmux sessions paste one Unicode-named PNG per fresh session: four woman-astronaut ZWJ clusters, five warning-sign VS16 clusters, ten CJK characters, and ten combining e-acute clusters. Rows 10-18 plus attachment row 23 are canonical terminal cells plus SGR state. A body click probes preview opening and a click on the rendered remove glyph probes deletion without assuming ASCII chip geometry.','scope_limitations':['Only the measured Unicode fixtures at 60x30 are proven. Mixed Unicode packing/overflow, ambiguous-width configuration, malformed UTF-8 filenames, Unicode in noncompact layouts, font/rendered-pixel width, native clipboard, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'cases':CASES,'upstream':up,'blood':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-unicode-width-proof-2027-01-02.json').write_text(json.dumps(report,indent=2,sort_keys=True,ensure_ascii=False)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]},ensure_ascii=False));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
