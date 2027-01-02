#!/usr/bin/env python3
"""Paired physical proof for bang-mode shell items and horizontal scrolling."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import cursor_state,capture_sgr
from cell_sgr_compare import compare_sgr_lines

ROOT=pathlib.Path(__file__).resolve().parents[1]
ARTIFACT=ROOT/'docs'/'ux'/'tui-bang-shell-proof-2027-01-02.json'
RAW_DIR=ROOT/'docs'/'ux'/'bang-shell'
UPSTREAM_SHA='b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
LONG="!printf 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdefghijklmnopqrstuvwxyz\\n'"
LINES="!printf 'line01\\nline02\\nline03\\nline04\\nline05\\nline06\\nline07\\nline08\\nline09\\nline10\\nline11\\nline12\\n'"
FAIL="!printf out; printf err >&2; exit 7"


def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def launch(binary,side,project,root):
    data=root/f'data-{side}';data.mkdir(parents=True)
    session,_=bp.launch(binary,side,project,data,80,24,f'bang{side}',global_data=root/f'global-{side}')
    if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} no landing')
    return session

def cap(session,out,side,name):
    return capture_sgr(session,out/f'{side}-{name}.sgr.txt').splitlines(),cursor_state(session)

def run(binary,side,project,root,out):
    session=launch(binary,side,project,root)
    caps={}
    cursors={}
    try:
        subprocess.run(['tmux','send-keys','-t',session,'-l',LONG],check=True)
        time.sleep(.22)
        caps['typed'],cursors['typed']=cap(session,out,side,'typed')
        bp.send(session,'Enter');time.sleep(.8)
        caps['completed'],cursors['completed']=cap(session,out,side,'completed')
        for name,key in [('focused','Tab'),('right1','S-Right'),('right2','S-Right'),('left1','S-Left'),('home_h','H'),('right_l','L')]:
            bp.send(sess if False else session,key);time.sleep(.18)
            caps[name],cursors[name]=cap(session,out,side,name)
        subprocess.run(['tmux','send-keys','-t',session,'-l','\x1b[<67;10;4M'],check=True)
        time.sleep(.18)
        caps['wheel_right'],cursors['wheel_right']=cap(session,out,side,'wheel-right')
        subprocess.run(['tmux','send-keys','-t',session,'-l','\x1b[<66;10;4M'],check=True)
        time.sleep(.18)
        caps['wheel_left'],cursors['wheel_left']=cap(session,out,side,'wheel-left')
        for _ in range(8):
            bp.send(session,'L');time.sleep(.025)
        time.sleep(.18)
        caps['right_clamped'],cursors['right_clamped']=cap(session,out,side,'right-clamped')
        for _ in range(8):
            bp.send(session,'H');time.sleep(.025)
        time.sleep(.18)
        caps['left_clamped'],cursors['left_clamped']=cap(session,out,side,'left-clamped')
        bp.send(session,'Tab');time.sleep(.15)
        bp.type_prompt(session,FAIL);time.sleep(.7)
        caps['nonzero'],cursors['nonzero']=cap(session,out,side,'nonzero')
        bp.type_prompt(session,LINES);time.sleep(.7)
        caps['collapsed'],cursors['collapsed']=cap(session,out,side,'collapsed')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def cursor_match(a,b):
    if a.get('visible') or b.get('visible'):return a==b
    return a.get('visible') is False and b.get('visible') is False

def main():
    upstream=pathlib.Path(sys.argv[1]).resolve()
    blood=pathlib.Path(sys.argv[2]).resolve()
    if len(sys.argv)>3:
        out=pathlib.Path(sys.argv[3]).resolve();out.mkdir(parents=True,exist_ok=True)
        cleanup=False
    else:
        out=pathlib.Path(tempfile.mkdtemp(prefix='bang-proof-'));cleanup=True
    server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    root=pathlib.Path(tempfile.mkdtemp(prefix='bang-root-'))
    errors=[]
    try:
        project=bp.make_project(root,server.server_port)
        up,upcur=run(upstream,'upstream',project,root,out)
        blood_caps,bloodcur=run(blood,'blood',project,root,out)
        comparisons=0
        states=list(up)
        geometry_results={}
        for state in states:
            u=up[state];b=blood_caps[state]
            if state=='typed':
                # Landing logo selection is intentionally random. Compare the
                # deterministic editor/status region where bang mode is visible.
                u=u[16:24];b=b[16:24]
            res=compare_sgr_lines(u,b,canonical=True,normalize_placeholders=True)
            comparisons+=1
            geometry_results[state]=res
            if res['rows'] or res['cells']:
                errors.append(f'{state}: {res["rows"]} rows/{res["cells"]} cells differ')
            if not cursor_match(upcur[state],bloodcur[state]):
                errors.append(f'{state}: cursor {upcur[state]!r} != {bloodcur[state]!r}')
        artifact={
            'suite':'tui_bang_shell_horizontal',
            'passed':not errors,
            'comparisons':comparisons,
            'errors':errors,
            'geometry_results':geometry_results,
            'upstream_sha':UPSTREAM_SHA,
            'upstream_binary':str(upstream),
            'upstream_binary_sha256':sha(upstream),
            'blood_binary':str(blood),
            'blood_binary_sha256':sha(blood),
            'width':80,'height':24,
            'scope':'Completed quick bang-mode shell commands, exact editor bang prompt, focused/unfocused shell cards, horizontal keyboard scrolling step/clamping/ellipsis, nonzero exit rendering, and collapsed twelve-line output in a deterministic synthetic tmux fixture. Canonical cell+SGR is terminal-cell evidence, not pixel parity.',
            'known_gaps':['pipes rather than a true PTY and stdout/stderr terminal semantics are incomplete','interactive !!/!!! terminal modes','mouse drag/copy and hyperlink clicking','multiple shell item independent xOffsets and selected-item routing breadth','OSC8 hyperlink behavior and unknown control-sequence breadth','complex ZWJ/emoji renderer breadth','wide/alternate geometries/themes','native clipboard integration and pixel parity'],
        }
        ARTIFACT.write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
        print(json.dumps({'passed':not errors,'comparisons':comparisons,'errors':errors,'artifact':str(ARTIFACT)}))
        return 0 if not errors else 1
    finally:
        server.shutdown()
        shutil.rmtree(root,ignore_errors=True)
        if cleanup:shutil.rmtree(out,ignore_errors=True)

if __name__=='__main__':raise SystemExit(main())
