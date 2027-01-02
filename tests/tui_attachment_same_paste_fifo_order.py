#!/usr/bin/env python3
"""Deterministic paired proof that same-paste attachments complete concurrently in completion order."""
import base64,hashlib,json,os,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_file_paste import PNG,paste_text
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from cell_sgr_compare import parse_cells,blank_dynamic_placeholders
PNG_B64=base64.b64encode(PNG).decode()

def rows(raw):return [blank_dynamic_placeholders(parse_cells(raw.splitlines()[i])) if i<len(raw.splitlines()) else [] for i in [23,24,25]]
def cap(session,out,side,name):
 rawout=capture_sgr(session,out/f'{side}-{name}.sgr.txt')
 return {'cursor':cursor_state(session),'rows':rows(rawout),'text':'\n'.join(''.join(ch for ch,_ in row) for row in rows(rawout))}
def release(fifo):
 return subprocess.Popen([sys.executable,'-c','import base64,pathlib,sys; pathlib.Path(sys.argv[1]).write_bytes(base64.b64decode(sys.argv[2]))',str(fifo),PNG_B64],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def order(text,names):
 found=[]
 for name in names:
  pos=text.find(name)
  if pos>=0:found.append((pos,name))
 return tuple(name for pos,name in sorted(found))
def make_project(root,port):
 project=bp.make_project(root,port);cfg=json.loads((project/'crush.json').read_text());cfg['providers']['local']['models'][0]['capabilities']={'vision':True,'audio':True};(project/'crush.json').write_text(json.dumps(cfg))
 for i in range(3):os.mkfifo(project/f'ord{i}.png')
 return project
def run(binary,side,project,root,out):
 data=root/f'data-fifo-order-{side}';data.mkdir();session,pid=bp.launch(binary,side,project,data,60,30,f'forder{side[:2]}',global_data=root/f'global-fifo-order-{side}')
 fifos=[project/f'ord{i}.png' for i in range(3)];names=[f'ord{i}.png' for i in range(3)];writers=[]
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_text(session,' '.join(str(f) for f in fifos));time.sleep(.3)
  result={'blocked':cap(session,out,side,'blocked'),'release_ok':{},'wait_ok':{}}
  for tag,index in [('two',2),('zero',0),('one',1)]:
   writer=release(fifos[index]);writers.append(writer)
   visible,latency,polls=bp.wait_text(session,names[index],timeout=2.0)
   result['wait_ok'][tag]=visible
   try:result['release_ok'][tag]=writer.wait(timeout=1.5)==0
   except subprocess.TimeoutExpired:result['release_ok'][tag]=False
   time.sleep(.15)
   result['after_'+tag]=cap(session,out,side,'after-'+tag)
   result['order_'+tag]=order(result['after_'+tag]['text'],names)
  return result
 finally:
  for writer in writers:
   if writer.poll() is None:writer.kill()
  subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def cursor_match(a,b):
 if a.get('visible') or b.get('visible'):return a==b
 return a.get('visible') is False and b.get('visible') is False
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_same_paste_fifo_order.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='same-paste-fifo-order-'));out=pathlib.Path('docs/ux/attachment-same-paste-fifo-order');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  project=make_project(root,server.server_port)
  up=run(upbin,'upstream',project,root,out);blood=run(bloodbin,'blood',project,root,out)
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};reports={}
 for state in ['blocked','after_two','after_zero','after_one']:
  comparisons[f'{state}_cursor_exact']=cursor_match(up[state]['cursor'],blood[state]['cursor'])
  for i,(a,b) in enumerate(zip(up[state]['rows'],blood[state]['rows'])):
   cmp=compare_rows(a,b);reports[f'{state}_row{i}']=cmp;comparisons[f'{state}_row{i}_canonical_cell_sgr_exact']=cmp['cells']==0
 for tag in ['two','zero','one']:
  comparisons[f'{tag}_upstream_chip_waited']=up['wait_ok'][tag]
  comparisons[f'{tag}_blood_chip_waited']=blood['wait_ok'][tag]
  comparisons[f'{tag}_upstream_writer_completed']=up['release_ok'][tag]
  comparisons[f'{tag}_blood_writer_completed']=blood['release_ok'][tag]
 comparisons['reverse_release_order_exact_upstream']=up['order_two']==('ord2.png',) and up['order_zero']==('ord2.png','ord0.png') and up['order_one']==('ord2.png','ord0.png','ord1.png')
 comparisons['reverse_release_order_exact_blood']=blood['order_two']==('ord2.png',) and blood['order_zero']==('ord2.png','ord0.png') and blood['order_one']==('ord2.png','ord0.png','ord1.png')
 comparisons['blocked_shows_no_fifo_chips']=order(up['blocked']['text'],['ord0.png','ord1.png','ord2.png'])==() and order(blood['blocked']['text'],['ord0.png','ord1.png','ord2.png'])==()
 report={'date':'2027-01-02','purpose':'Prove deterministic same-paste concurrent completion ordering with independently blocked FIFO reads against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions at 60x30 paste three writerless FIFO paths in one bracketed paste in path order ord0,ord1,ord2. The proof then releases writers in reverse order ord2,ord0,ord1. If reads were sequential in paste order, ord2 could not complete before ord0; both implementations must instead append chips in exact completion/release order. Rows 23-25 are canonical terminal cells plus SGR state with dynamic placeholders blanked.','upstream_semantics':'internal/ui/model/ui.go returns tea.Batch(handleFilePathPaste(path)...); Bubble Tea documents Batch commands as concurrent with no ordering guarantee, so completion order is the meaningful contract rather than paste order.','scope_limitations':['Only three FIFOs at 60x30 and valid PNG bytes are proven. Equal scheduler-noise distribution, directories/oversize mixed ordering, very large file timing, cancellation during partial completion, native clipboard, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'upstream':up,'blood':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-same-paste-fifo-order-proof-2027-01-02.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
