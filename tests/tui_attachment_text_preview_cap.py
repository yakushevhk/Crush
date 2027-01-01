#!/usr/bin/env python3
"""Paired physical proof for the 2000-line text preview cap and scrolling throughput."""
import hashlib,json,pathlib,shutil,statistics,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import capture_sgr,compare_rows
from tui_attachment_text_preview import dialog_rows

def paste_chunked(session,text):
 subprocess.run(['tmux','send-keys','-t',session,'-l','\x1b[200~'],check=True,stdout=subprocess.DEVNULL)
 for i in range(0,len(text),12000):subprocess.run(['tmux','send-keys','-t',session,'-l',text[i:i+12000]],check=True,stdout=subprocess.DEVNULL)
 subprocess.run(['tmux','send-keys','-t',session,'-l','\x1b[201~'],check=True,stdout=subprocess.DEVNULL)
def raw(session,seq):subprocess.run(['tmux','send-keys','-t',session,'-l',seq],check=True,stdout=subprocess.DEVNULL)
def click(session,col,row):
 raw(session,f'\x1b[<0;{col};{row}M');time.sleep(.04);raw(session,f'\x1b[<0;{col};{row}m')
def first_content(rows):return ''.join(ch for ch,_ in rows[3]) if len(rows)>3 else ''
def run_once(binary,side,project,root,out,index):
 data=root/f'data-{side}-{index}';data.mkdir();session,_=bp.launch(binary,side,project,data,60,30,f'cap{side}{index}',global_data=root/f'global-{side}-{index}')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_chunked(session,'\n'.join(f'line{i}' for i in range(1,2106)));time.sleep(.75)
  click(session,10,24);time.sleep(.85)
  initial_raw=capture_sgr(session,out/f'{side}-{index}-initial.sgr.txt');initial=dialog_rows(initial_raw)
  start=time.monotonic();bp.send(session,*(['PageDown']*86))
  reached=None;rows=[]
  while time.monotonic()-start<3.0:
   time.sleep(.025)
   rows=dialog_rows(capture_sgr(session,pathlib.Path('/tmp/cap-live.sgr.txt')))
   if 'line1979' in first_content(rows):
    reached=time.monotonic()-start
    break
  time.sleep(.08)
  bottom_raw=capture_sgr(session,out/f'{side}-{index}-bottom.sgr.txt');bottom=dialog_rows(bottom_raw)
  return {'reached_bottom_seconds':reached,'initial':initial,'bottom':bottom,'bottom_first_content':first_content(bottom)}
 finally:subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_text_preview_cap.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='attachment-preview-cap-proof-'));out=pathlib.Path('docs/ux/attachment-text-preview-cap');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
 try:
  project=bp.make_project(root,server.server_port);runs={'upstream':[],'blood':[]}
  for index in range(5):
   order=['upstream','blood'] if index%2==0 else ['blood','upstream']
   for side in order:runs[side].append(run_once(upbin if side=='upstream' else bloodbin,side,project,root,out,index))
 finally:server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};row_reports={}
 for side in runs:
  comparisons[f'{side}_all_reached_exact_scroll_bottom']=all(r['reached_bottom_seconds'] is not None and 'line1979' in r['bottom_first_content'] for r in runs[side])
 for index in range(5):
  u=runs['upstream'][index];b=runs['blood'][index]
  comparisons[f'initial_{index}_row_count_exact']=len(u['initial'])==len(b['initial'])
  comparisons[f'bottom_{index}_row_count_exact']=len(u['bottom'])==len(b['bottom'])
  for phase in ['initial','bottom']:
   for row,(a,c) in enumerate(zip(u[phase],b[phase])):
    cmp=compare_rows(a,c);row_reports[f'{phase}_{index}_row{row}']=cmp;comparisons[f'{phase}_{index}_row{row}_canonical_cell_sgr_exact']=cmp['cells']==0
 times={side:[r['reached_bottom_seconds'] for r in runs[side] if r['reached_bottom_seconds'] is not None] for side in runs}
 timing={side:{'samples':times[side],'median_seconds':statistics.median(times[side]) if times[side] else None,'min_seconds':min(times[side]) if times[side] else None,'max_seconds':max(times[side]) if times[side] else None} for side in times}
 if timing['upstream']['median_seconds'] and timing['blood']['median_seconds']:timing['blood_median_ratio_vs_upstream']=timing['blood']['median_seconds']/timing['upstream']['median_seconds']
 report={'date':'2026-12-31','purpose':'Prove the physical 2000-line text-preview cap, decimal go-humanize size label, exact scroll bottom, and paired PageDown processing throughput against upstream '+runtime.UPSTREAM_SHA+'.','method':'Five interleaved paired real tmux runs per implementation at 60x30 paste lines 1 through 2105, open the preview, send exactly the 86 PageDown events mathematically required to reach scroll offset 1978 (2001 rendered lines minus 23 visible rows), poll the live pane, and compare initial and bottom auto-cropped dialog rows as canonical cells plus SGR state. Timing starts when tmux finishes injecting the key batch and therefore includes terminal/input/render processing but not test setup; capture IPC polling is identical on both sides and is measurement overhead.','scope_limitations':['This is a focused input-processing microscenario, not the full mixed-workload benchmark. It does not prove Unicode/grapheme wrapping, syntax highlighting, image geometry, memory/CPU totals, or pixel parity. A faster median is reported as an observed paired measurement, not a universal speed-up claim.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'line_count_input':2105,'rendered_line_count_expected':2001,'visible_rows':23,'page_down_events':86,'expected_scroll_offset':1978,'timing':timing,'runs':runs,'row_canonical':row_reports,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-text-preview-cap-proof-2026-12-31.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v],'timing':timing}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
