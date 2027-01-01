#!/usr/bin/env python3
"""Paired physical proof for Windows Terminal quoted pasted-file parsing."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_file_paste import make_project,paste_text,terminal_rows
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows

def run_editor(binary,side,project,root,out,case,pasted):
 data=root/f'data-win-{case}-{side}';data.mkdir();session,_=bp.launch(binary,side,project,data,60,30,f'win{case[:5]}{side}',global_data=root/f'global-win-{case}-{side}',extra_env='WT_SESSION=proof')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' '+case+' no landing')
  paste_text(session,pasted);time.sleep(.3);bp.send(session,'x');time.sleep(.25)
  raw=capture_sgr(session,out/f'{side}-{case}.sgr.txt')
  return {'cursor':cursor_state(session),'rows':terminal_rows(raw,[23,24,25,26]),'has_img':'img one.png' in raw,'has_audio':'sound.wav' in raw}
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def run_submit(binary,side,project,root,out,pasted):
 data=root/f'data-win-submit-{side}';data.mkdir();session,_=bp.launch(binary,side,project,data,60,30,f'winsub{side}',global_data=root/f'global-win-submit-{side}',extra_env='WT_SESSION=proof')
 with bp.BenchHandler.lock:start=len(bp.BenchHandler.chat_payloads)
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' submit no landing')
  paste_text(session,pasted);time.sleep(.3);bp.send(session,'x');time.sleep(.15);bp.send(session,'Enter')
  if not bp.wait_text(session,'bench-response-x',timeout=7)[0]:raise RuntimeError(side+' no response')
  time.sleep(.5)
  raw=capture_sgr(session,out/f'{side}-windows-submit.sgr.txt')
  with bp.BenchHandler.lock:payloads=list(bp.BenchHandler.chat_payloads[start:])
  return {'rows':terminal_rows(raw,list(range(1,13))),'payloads':payloads,'cursor':cursor_state(session)}
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def compare_sets(comparisons,reports,prefix,a,b):
 for i,(x,y) in enumerate(zip(a,b)):
  cmp=compare_rows(x,y);reports[prefix+str(i)]=cmp;comparisons[prefix+str(i)+'_canonical_cell_sgr_exact']=cmp['cells']==0
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_file_paste_windows.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='file-paste-windows-proof-'));out=pathlib.Path('docs/ux/file-paste-windows');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  project=make_project(root,server.server_port)
  qimg='"'+str(project/'img one.png')+'"';qaudio='"'+str(project/'sound.wav')+'"'
  cases={'image':qimg,'audio':qaudio,'unclosed':'"'+str(project/'img one.png'),'outside':qimg+' random text'}
  up={c:run_editor(upbin,'upstream',project,root,out,c,v) for c,v in cases.items()};blood={c:run_editor(bloodbin,'blood',project,root,out,c,v) for c,v in cases.items()}
  ups=run_submit(upbin,'upstream',project,root,out,qimg);bloods=run_submit(bloodbin,'blood',project,root,out,qimg)
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={'editor_cursors_exact':all(up[c]['cursor']==blood[c]['cursor'] for c in cases),'quoted_image_chip':up['image']['has_img'] and blood['image']['has_img'],'quoted_audio_chip':up['audio']['has_audio'] and blood['audio']['has_audio'],'malformed_inputs_do_not_attach':not up['unclosed']['has_img'] and not blood['unclosed']['has_img'] and not up['outside']['has_img'] and not blood['outside']['has_img'],'provider_request_count_exact':len(ups['payloads'])==len(bloods['payloads'])==2,'provider_payload_exact':json.dumps(ups['payloads'][0],sort_keys=True)==json.dumps(bloods['payloads'][0],sort_keys=True),'submit_cursor_exact':ups['cursor']==bloods['cursor']}
 reports={}
 for c in cases:compare_sets(comparisons,reports,c+'_editor_row',up[c]['rows'],blood[c]['rows'])
 compare_sets(comparisons,reports,'submit_final_row',ups['rows'],bloods['rows'])
 report={'date':'2026-12-31','purpose':'Prove Windows Terminal quoted pasted-file parsing against exact upstream revision '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions at 60x30 run with WT_SESSION=proof. Quoted valid image/audio paths, an unclosed quote, and text outside quotes are physically pasted through bracketed paste. Editor/final rows are canonical terminal cells plus SGR state; the submitted valid image provider request is compared after JSON decoding.','scope_limitations':['This proves the WT_SESSION quoted-parser branch on Linux path fixtures, not actual Windows path semantics or concurrent multi-file completion ordering. Unix escaping is covered by the main file-paste proof. Pixel parity remains open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'cases':cases,'upstream':up,'blood':blood,'upstream_submit':ups,'blood_submit':bloods,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-file-paste-windows-proof-2026-12-31.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
