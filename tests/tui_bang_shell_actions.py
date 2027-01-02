#!/usr/bin/env python3
"""Paired physical proof for bang shell expansion and copy."""
import base64,hashlib,json,pathlib,re,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import cursor_state,capture_sgr
from cell_sgr_compare import compare_sgr_lines
ROOT=pathlib.Path(__file__).resolve().parents[1]
ARTIFACT=ROOT/'docs'/'ux'/'tui-bang-shell-actions-proof-2027-01-02.json'
UPSTREAM_SHA='b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
OSC52=re.compile(rb'\x1b\]52;c;([A-Za-z0-9+/=]*)\x07')
CMD="!printf '\\033[31mline01\\033[0m\\nline02\\nline03\\nline04\\nline05\\nline06\\nline07\\nline08\\nline09\\nline10\\nline11\\nline12\\n'"
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def run(binary,side,project,root,out):
 data=root/f'data-{side}';data.mkdir(parents=True)
 sess,_=bp.launch(binary,side,project,data,80,24,f'act{side[:2]}',global_data=root/f'global-{side}')
 assert bp.wait_text(sess,'NORMAL',timeout=8)[0]
 caps={};cursors={}
 try:
  subprocess.run(['tmux','send-keys','-t',sess,'-l',CMD],check=True);bp.send(sess,'Enter');time.sleep(.8)
  bp.send(sess,'Tab');time.sleep(.18)
  caps['collapsed']=capture_sgr(sess,out/f'{side}-collapsed.sgr.txt').splitlines();cursors['collapsed']=cursor_state(sess)
  bp.send(sess,'Space');time.sleep(.18)
  caps['expanded']=capture_sgr(sess,out/f'{side}-expanded.sgr.txt').splitlines();cursors['expanded']=cursor_state(sess)
  bp.send(sess,'Space');time.sleep(.18)
  caps['recollapsed']=capture_sgr(sess,out/f'{side}-recollapsed.sgr.txt').splitlines();cursors['recollapsed']=cursor_state(sess)
  cap=root/f'wire-{side}'
  subprocess.run(['tmux','pipe-pane','-t',sess,'-o',f'cat >> {cap}'],check=True)
  subprocess.run(['tmux','send-keys','-t',sess,'-l','c'],check=True);time.sleep(.55)
  caps['copied']=capture_sgr(sess,out/f'{side}-copied.sgr.txt').splitlines();cursors['copied']=cursor_state(sess)
  subprocess.run(['tmux','pipe-pane','-t',sess],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  time.sleep(.08)
  wire=cap.read_bytes() if cap.exists() else b''
  payloads=[m.group(1).decode() for m in OSC52.finditer(wire)]
  return caps,cursors,payloads
 finally:
  subprocess.run(['tmux','pipe-pane','-t',sess],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  subprocess.run(['tmux','kill-session','-t',sess],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def cursor_match(a,b):
 if a.get('visible') or b.get('visible'):return a==b
 return a.get('visible') is False and b.get('visible') is False
def main():
 upstream=pathlib.Path(sys.argv[1]).resolve();blood=pathlib.Path(sys.argv[2]).resolve()
 out=pathlib.Path(sys.argv[3]).resolve() if len(sys.argv)>3 else pathlib.Path(tempfile.mkdtemp(prefix='bang-actions-'))
 out.mkdir(parents=True,exist_ok=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);threading.Thread(target=server.serve_forever,daemon=True).start()
 root=pathlib.Path(tempfile.mkdtemp(prefix='bang-actions-root-'));errors=[]
 try:
  project=bp.make_project(root,server.server_port)
  up,upcur,uppay=run(upstream,'upstream',project,root,out)
  bl,blcur,blpay=run(blood,'blood',project,root,out)
  comparisons=0;results={}
  for state in up:
   res=compare_sgr_lines(up[state],bl[state],canonical=True,normalize_placeholders=True);comparisons+=1;results[state]=res
   if res['rows'] or res['cells']:errors.append(f'{state}: {res["rows"]} rows/{res["cells"]} cells differ')
   if not cursor_match(upcur[state],blcur[state]):errors.append(f'{state}: cursor mismatch')
  comparisons+=1
  if uppay!=blpay:errors.append(f'OSC52 payloads differ: {uppay!r} != {blpay!r}')
  decoded=[base64.b64decode(x).decode() for x in blpay]
  expected="$ "+CMD[1:]+"\n"+''.join(f'line{i:02d}\n' for i in range(1,13))
  comparisons+=1
  if decoded != [expected]:errors.append(f'Blood decoded payload mismatch: {decoded!r}')
  artifact={'suite':'tui_bang_shell_actions','passed':not errors,'comparisons':comparisons,'errors':errors,'geometry_results':results,'osc52_payloads_upstream':uppay,'osc52_payloads_blood':blpay,'decoded_payload_blood':decoded,'upstream_sha':UPSTREAM_SHA,'upstream_binary':str(upstream),'upstream_binary_sha256':sha(upstream),'blood_binary':str(blood),'blood_binary_sha256':sha(blood),'width':80,'height':24,'scope':'Focused completed bang shell item at 80x24: collapsed ten-line output, Space expansion to all twelve lines, Space recollapse, exact OSC52 copy payload with ANSI-bearing output stripped to plain text and trailing output newline, copied notice, and cursor visibility. Canonical cell+SGR is terminal-cell evidence, not pixel parity.','known_gaps':['multiple shell item selected-item routing breadth','mouse drag/copy and hyperlink clicking','native clipboard verification/failure','Unicode grapheme/output transformation breadth','alternate sizes/themes and pixel parity']}
  ARTIFACT.write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
  print(json.dumps({'passed':not errors,'comparisons':comparisons,'errors':errors,'artifact':str(ARTIFACT)}))
  return 0 if not errors else 1
 finally:
  server.shutdown();shutil.rmtree(root,ignore_errors=True)
if __name__=='__main__':raise SystemExit(main())
