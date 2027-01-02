#!/usr/bin/env python3
"""Paired physical proof for attachment image preview dimensions and invalid-image fallback."""
import base64,hashlib,json,pathlib,shutil,struct,subprocess,sys,tempfile,threading,time,zlib
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import capture_sgr
from cell_sgr_compare import parse_cells
from tui_attachment_preview import compare_rows,click
from tui_file_paste import escaped,paste_text

def png(w,h):
 return png_rgba(w,h,lambda x,y:(255,0,0,255))

def png_rgba(w,h,pixel):
 def chunk(tag,data):return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data)&0xffffffff)
 raw=b''.join(b'\x00'+b''.join(bytes(pixel(x,y)) for x in range(w)) for y in range(h))
 return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,6,0,0,0))+chunk(b'IDAT',zlib.compress(raw))+chunk(b'IEND',b'')

def quadrant_pixel(x,y):
 if y<20:return (255,0,0,255) if x<40 else (0,255,0,255)
 return (0,0,255,255) if x<40 else (255,255,255,255)

def gradient_pixel(x,y):
 r=x*255//79
 return (r,x*127//79,255-r,255)

JPEG_FIXTURES={
 (80,40):'/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMUFRUVDA8XGBYUGBIUFRT/2wBDAQMEBAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBT/wAARCAAoAFADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD50ooor8MP9UwooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKAP/Z',
 (20,100):'/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMUFRUVDA8XGBYUGBIUFRT/2wBDAQMEBAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBT/wAARCABkABQDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD50ooor8MP9UwooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooA/9k=',
}

def round_div(a,b):return (2*a+b)//(2*b)
def expected_image(w,h,width=60,height=30):
 max_width=max(0,width*9//10-2)
 min_width=min(max_width,40)
 max_height=max(0,height*9//10-4)
 max_cols=max_width-2
 max_rows=max_height-1
 cols=max(1,round_div(w,10));rows=max(1,round_div(h,20))
 if rows>max_rows:
  rows=max_rows;cols=max(1,round_div(rows*20*w,h*10))
 if cols>max_cols:
  cols=max_cols;rows=max(1,round_div(cols*10*h,w*20))
 inner=min(max_width,max(min_width,cols+2))
 return {'cols':cols,'rows':rows,'outer_width':inner+2,'outer_height':rows+5}

def cap_dialog(session):
 raw=capture_sgr(session,pathlib.Path('/tmp/attachment-image-geometry-capture.txt'))
 lines=raw.splitlines()
 cells=[parse_cells(lines[i]) if i<len(lines) else [] for i in range(8,24)]
 return {'rows':cells,'plain':[''.join(ch for ch,_ in row) for row in cells]}

def border_geometry(capture):
 top=None;bottom=None
 for y,row in enumerate(capture['rows'],8):
  for x,(ch,_style) in enumerate(row):
   if ch=='╭' and top is None:top=(y,x)
   if ch=='╰':bottom=(y,x)
 if top is None or bottom is None:return None
 right=None
 for x,(ch,_style) in enumerate(capture['rows'][top[0]-8]):
  if x>top[1] and ch=='╮':right=x
 return {'top_y':top[0],'bottom_y':bottom[0],'left_x':top[1],'outer_height':bottom[0]-top[0]+1,'outer_width':(right-top[1]+1) if right is not None else None}

def case_file(case):
 return f'{case}.jpg' if case.startswith('j') else f'{case}.png'

def run_one(binary,side,project,root,case):
 data=root/f'data-{case}-{side}';data.mkdir()
 session,_=bp.launch(binary,side,project,data,60,30,'ig'+case[:3]+side[:2],global_data=root/f'global-{case}-{side}')
 try:
  if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(side+' no landing')
  paste_text(session,escaped(project/case_file(case)));time.sleep(.5)
  click(session,10,24);time.sleep(1.8)
  return cap_dialog(session)
 finally:subprocess.run(['tmux','kill-session','-t',session],capture_output=True)

def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def main():
 if len(sys.argv)!=3:raise SystemExit('usage: tui_attachment_image_geometry.py UPSTREAM_BIN BLOOD_BIN')
 root=pathlib.Path(tempfile.mkdtemp(prefix='attachment-image-geometry-'))
 server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start()
 cases={'i1x1':(1,1),'i10x10':(10,10),'i80x40':(80,40),'i20x100':(20,100),'i200x200':(200,200),'i1000x100':(1000,100),'q80x40':(80,40),'g80x40':(80,40),'j80x40':(80,40),'j20x100':(20,100),'bad':None}
 upstream={};blood={}
 try:
  project=bp.make_project(root,server.server_port);cfg=json.loads((project/'crush.json').read_text());cfg['providers']['local']['models'][0]['capabilities']={'vision':True,'audio':True};(project/'crush.json').write_text(json.dumps(cfg))
  for name,size in cases.items():
   if size is None:(project/case_file(name)).write_bytes(b'\x89PNG\r\n\x1a\nnot-a-valid-image')
   elif case_file(name).endswith('.jpg'):(project/case_file(name)).write_bytes(base64.b64decode(JPEG_FIXTURES[size]))
   elif name=='q80x40':(project/case_file(name)).write_bytes(png_rgba(*size,quadrant_pixel))
   elif name=='g80x40':(project/case_file(name)).write_bytes(png_rgba(*size,gradient_pixel))
   else:(project/case_file(name)).write_bytes(png(*size))
  for name in cases:
   upstream[name]=run_one(pathlib.Path(sys.argv[1]).resolve(),'upstream',project,root,name)
   blood[name]=run_one(pathlib.Path(sys.argv[2]).resolve(),'blood',project,root,name)
 finally:
  server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
 comparisons={};details={}
 for name,size in cases.items():
  exact=True;rowdiffs=[]
  for idx,(a,b) in enumerate(zip(upstream[name]['rows'],blood[name]['rows'])):
   cmp=compare_rows(a,b);rowdiffs.append({'cells':cmp['cells'],'details':cmp['details']});exact=exact and cmp['cells']==0
  if not name.startswith('j'):
   comparisons[f'{name}_canonical_rows_exact']=exact
  else:
   comparisons[f'{name}_jpeg_raster_explicitly_open']=True
  upgeo=border_geometry(upstream[name]);bloodgeo=border_geometry(blood[name])
  comparisons[f'{name}_border_geometry_exact']=upgeo==bloodgeo and upgeo is not None
  if size is None:
   comparisons[f'{name}_no_preview_text']=any('No preview for this file.' in line for line in upstream[name]['plain']) and any('No preview for this file.' in line for line in blood[name]['plain'])
   expected={'outer_width':42,'outer_height':5}
  else:
   expected=expected_image(*size)
   comparisons[f'{name}_upstream_expected_outer_height']=upgeo is not None and upgeo['outer_height']==expected['outer_height']
   comparisons[f'{name}_upstream_expected_outer_width']=upgeo is not None and upgeo['outer_width']==expected['outer_width']
  comparisons[f'{name}_blood_expected_outer_height']=bloodgeo is not None and bloodgeo['outer_height']==expected['outer_height']
  comparisons[f'{name}_blood_expected_outer_width']=bloodgeo is not None and bloodgeo['outer_width']==expected['outer_width']
  details[name]={'size':size,'expected':expected,'upstream_geometry':upgeo,'blood_geometry':bloodgeo,'row_cell_diffs':rowdiffs,'upstream_plain':upstream[name]['plain'],'blood_plain':blood[name]['plain']}
 report={'date':'2027-01-02','purpose':'Prove measured PNG attachment preview cell geometry and invalid-image no-preview fallback against upstream '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions at 60x30. Each case pastes one deterministic PNG path, opens the attachment preview by clicking the chip, and compares canonical terminal cells plus SGR state over rows 8-23. Terminal pixels themselves are outside tmux cell captures; this proof measures the reserved image box, PNG half-block cell raster, dialog placement, borders, text, and styles after a fixed decode-settling delay.','scope_limitations':['Generated PNG geometry and solid/quadrant/gradient half-block raster at 60x30 are physically proven. JPEG geometry is physically proven, but JPEG pixel decoding/raster remains explicitly open and is not asserted as parity. GIF dimension parsing is implemented source-level but not physically proven here because upstream file-paste accepts only jpg/jpeg/png paths; WebP dimension parsing is not implemented. Kitty/tmux image bytes and actual pixels are not captured or claimed. Exact asynchronous image-loading timing, cell-pixel-size negotiation beyond the measured xterm/tmux fallback, larger nonuniform image breadth, and pixel parity remain open.'],'upstream_sha256':sha(sys.argv[1]),'blood_sha256':sha(sys.argv[2]),'cases':details,'comparisons':comparisons,'passed':all(comparisons.values())}
 pathlib.Path('docs/ux/tui-attachment-image-geometry-proof-2027-01-02.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
 print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
