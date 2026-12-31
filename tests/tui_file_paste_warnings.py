#!/usr/bin/env python3
"""Paired physical proof for pasted file attachment warning lifecycle."""
import base64, hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from cell_sgr_compare import parse_cells
PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')
WAV=(b'RIFF'+(36).to_bytes(4,'little')+b'WAVEfmt '+(16).to_bytes(4,'little')+(1).to_bytes(2,'little')+(1).to_bytes(2,'little')+(8000).to_bytes(4,'little')+(8000).to_bytes(4,'little')+(1).to_bytes(2,'little')+(8).to_bytes(2,'little')+b'data'+(0).to_bytes(4,'little'))
MAX=5*1024*1024

def paste_text(session,text): subprocess.run(['tmux','send-keys','-t',session,'-l','\x1b[200~'+text+'\x1b[201~'],check=True,stdout=subprocess.DEVNULL)
def rows(raw,indices):
 lines=raw.splitlines();return [parse_cells(lines[i]) if i<len(lines) else [] for i in indices]
def make_project(root,port,caps):
 project=bp.make_project(root,port);cfg=json.loads((project/'crush.json').read_text());cfg['providers']['local']['models'][0]['capabilities']=caps;(project/'crush.json').write_text(json.dumps(cfg))
 (project/'img.png').write_bytes(PNG);(project/'sound.wav').write_bytes(WAV);(project/'big.png').write_bytes(b'\x89PNG'+b'x'*(MAX-4));(project/'over.png').write_bytes(b'\x89PNG'+b'x'*(MAX-3));(project/'dir.png').mkdir()
 return project
def run_case(binary,side,project,root,out,case,path,caps):
 data=root/f'd-{case}-{side}';data.mkdir();session,_=bp.launch(binary,side,project,data,60,30,f'pw{case[:5]}{side}',global_data=root/f'g-{case}-{side}')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} {case} no landing')
  paste_text(session,str(project/path));time.sleep(.25);bp.send(session,'x');time.sleep(.45)
  raw=capture_sgr(session,out/f'{side}-{case}.sgr.txt')
  return {'cursor':cursor_state(session),'rows':rows(raw,[23,24,25,26,27,28]),'warning_text':next((''.join(ch for ch,_ in row) for row in rows(raw,[28]) if 'WARNING' in ''.join(ch for ch,_ in row)),''),'has_chip':path.name in ''.join(line for line in raw.splitlines()[23:27])}
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_file_paste_warnings.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='paste-warnings-proof-'));out=pathlib.Path('docs/ux/file-paste-warnings');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  projects={
   'none':make_project(root/'none',server.server_port,{}),
   'vision':make_project(root/'vision',server.server_port,{'vision':True,'audio':False}),
   'both':make_project(root/'both',server.server_port,{'vision':True,'audio':True}),
  }
  cases={
   'image_unsupported':('none',pathlib.Path('img.png')),
   'audio_unsupported':('vision',pathlib.Path('sound.wav')),
   'big_exact':('both',pathlib.Path('big.png')),
   'big_over':('both',pathlib.Path('over.png')),
   'directory':('both',pathlib.Path('dir.png')),
  }
  up={c:run_case(upbin,'upstream',projects[p],root,out,c,path,{}) for c,(p,path) in cases.items()}
  blood={c:run_case(bloodbin,'blood',projects[p],root,out,c,path,{}) for c,(p,path) in cases.items()}
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={'cursors_exact':all(up[c]['cursor']==blood[c]['cursor'] for c in cases),'warning_texts_exact':all(up[c]['warning_text']==blood[c]['warning_text'] for c in cases),'chip_presence_exact':all(up[c]['has_chip']==blood[c]['has_chip'] for c in cases),'exact_size_boundary_attaches':up['big_exact']['has_chip'] and blood['big_exact']['has_chip'],'over_size_boundary_warns':not up['big_over']['has_chip'] and not blood['big_over']['has_chip'] and 'File is too big (>5mb)' in up['big_over']['warning_text']}
 reports={}
 for c in cases:
  for i,(a,b) in enumerate(zip(up[c]['rows'],blood[c]['rows'])):
   cmp=compare_rows(a,b);reports[f'{c}_row{i}']=cmp;comparisons[f'{c}_row{i}_canonical_cell_sgr_exact']=cmp['cells']==0
 report={'date':'2026-12-31','purpose':'Prove pasted file attachment warnings and exact 5MiB size boundary against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions at 60x30. Synthetic files probe unsupported vision/audio capabilities, a directory with an image extension, exactly 5MiB attachment acceptance, and 5MiB+1 rejection. Rows 23-28 are canonical cell+SGR comparisons.','scope_limitations':['Only file-path warnings are covered. The >5MiB large-text paste warning, warning TTL/expiry, mouse interaction, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'upstream_cases':up,'blood_cases':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-file-paste-warnings-proof-2026-12-31.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
