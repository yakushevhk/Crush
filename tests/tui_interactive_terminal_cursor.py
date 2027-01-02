#!/usr/bin/env python3
"""Paired raw-wire proof for embedded-terminal cursor shape/blink/visibility forwarding."""
import hashlib,json,pathlib,re,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp

ROOT=pathlib.Path(__file__).resolve().parents[1]
ARTIFACT=ROOT/'docs'/'ux'/'interactive-terminal-cursor-proof-2027-01-02.json'
UPSTREAM_SHA='b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
STYLE_RE=re.compile(rb'\x1b\[([0-9]+) q')
EXPECTED=[b'1',b'4',b'6',b'3',b'2',b'0',b'2',b'1']

def sha_path(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def send(session,text,enter=False):
    subprocess.run(['tmux','send-keys','-t',session,'-l',text],check=True)
    if enter:subprocess.run(['tmux','send-keys','-t',session,'Enter'],check=True)

def run_side(binary,side,project,root,out):
    data=root/f'data-{side}';data.mkdir(parents=True)
    session,_=bp.launch(binary,side,project,data,80,24,f'cur{side}',global_data=root/f'global-{side}')
    raw=out/f'{side}-cursor.raw.bin'
    try:
        subprocess.run(['tmux','pipe-pane','-t',session,'-o',f'cat > {raw}'],check=True)
        if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} no landing')
        send(session,'hello',True);bp.wait_text(session,'bench-response-hello',timeout=2)
        send(session,'!!python3 .iterm-cursor-probe.py',True)
        time.sleep(3.1)
        subprocess.run(['tmux','send-keys','-t',session,'C-q'],check=True);time.sleep(.3)
        subprocess.run(['tmux','send-keys','-t',session,'C-q'],check=True)
        bp.wait_text(session,'tab focus chat',timeout=4);time.sleep(.4)
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    deadline=time.time()+1
    while time.time()<deadline and (not raw.exists() or raw.stat().st_size==0):time.sleep(.02)
    data_bytes=raw.read_bytes() if raw.exists() else b''
    return data_bytes,STYLE_RE.findall(data_bytes)

def main():
    upstream=pathlib.Path(sys.argv[1]).resolve();blood=pathlib.Path(sys.argv[2]).resolve()
    out=pathlib.Path(sys.argv[3]).resolve() if len(sys.argv)>3 else pathlib.Path(tempfile.mkdtemp(prefix='iterm-cursor-proof-'))
    out.mkdir(parents=True,exist_ok=True)
    server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    root=pathlib.Path(tempfile.mkdtemp(prefix='iterm-cursor-root-'))
    errors=[]
    try:
        project=bp.make_project(root,server.server_port)
        (project/'.iterm-cursor-probe.py').write_text('import os,time\nfor code in [4,6,3,2]:\n os.write(1,f"\\x1b[{code} q".encode())\n time.sleep(.45)\nos.write(1,b"\\x1b[?25l")\ntime.sleep(.45)\nos.write(1,b"\\x1b[?25h")\ntime.sleep(3)\n')
        uraw,useq=run_side(upstream,'upstream',project,root,out)
        braw,bseq=run_side(blood,'blood',project,root,out)
        comparisons=2
        if useq!=EXPECTED:errors.append(f'upstream cursor style sequence {useq!r} != expected {EXPECTED!r}')
        if bseq!=useq:errors.append(f'blood cursor style sequence {bseq!r} != upstream {useq!r}')
        artifact={
            'suite':'tui_interactive_terminal_cursor',
            'passed':not errors,
            'comparisons':comparisons,
            'errors':errors,
            'upstream_sha':UPSTREAM_SHA,
            'upstream_binary':str(upstream),
            'upstream_binary_sha256':sha_path(upstream),
            'blood_binary':str(blood),
            'blood_binary_sha256':sha_path(blood),
            'width':80,'height':24,
            'expected_style_sequence':[int(x) for x in EXPECTED],
            'upstream_style_sequence':[int(x) for x in useq],
            'blood_style_sequence':[int(x) for x in bseq],
            'raw_outputs':{
                'upstream':str(out/'upstream-cursor.raw.bin'),
                'blood':str(out/'blood-cursor.raw.bin'),
                'upstream_sha256':hashlib.sha256(uraw).hexdigest(),
                'blood_sha256':hashlib.sha256(braw).hexdigest(),
                'upstream_bytes':len(uraw),
                'blood_bytes':len(braw),
            },
            'scope':'DECSCUSR block/underline/bar steady+blinking propagation from the embedded child through the host TUI cursor, cursor-hide reset to style 0, cursor-show restoration, and editor-focus restoration to blinking block after ctrl+q termination. Evidence is exact ordered raw-wire cursor-style sequences captured with tmux pipe-pane, not terminal pixel evidence.',
            'known_gaps':['cursor color beyond upstream Terminal.Cursor secondary color','cursor behavior while outside the visible terminal slice','alternate geometries and pixel parity'],
        }
        ARTIFACT.write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
        print(json.dumps({'passed':not errors,'comparisons':comparisons,'errors':errors,'artifact':str(ARTIFACT),'upstream':[int(x) for x in useq],'blood':[int(x) for x in bseq]}))
        return 0 if not errors else 1
    finally:
        server.shutdown()

if __name__=='__main__':raise SystemExit(main())
