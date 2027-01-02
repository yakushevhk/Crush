#!/usr/bin/env python3
"""Paired physical proof for asynchronous bang shell streaming."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import cursor_state,capture_sgr
from cell_sgr_compare import compare_sgr_lines

ROOT=pathlib.Path(__file__).resolve().parents[1]
ARTIFACT=ROOT/'docs'/'ux'/'tui-bang-shell-async-proof-2027-01-02.json'
UPSTREAM_SHA='b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
SIMPLE='!printf start; sleep 1; echo done'
COLLAPSED="!printf 'line01\\nline02\\nline03\\nline04\\nline05\\nline06\\nline07\\nline08\\nline09\\nline10\\nline11\\nline12\\n'; sleep 1; echo done"

def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def launch(binary,side,project,root,tag):
    data=root/f'data-{side}-{tag}';data.mkdir(parents=True)
    session,_=bp.launch(binary,side,project,data,80,24,f'as{side[:2]}{tag}',global_data=root/f'global-{side}-{tag}')
    if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} no landing')
    return session

def run_case(binary,side,project,root,out,tag,command,schedule):
    session=launch(binary,side,project,root,tag)
    caps={};cursors={}
    try:
        subprocess.run(['tmux','send-keys','-t',session,'-l',command],check=True)
        bp.send(session,'Enter')
        for name,delay in schedule:
            time.sleep(delay)
            caps[name]=capture_sgr(session,out/f'{side}-{tag}-{name}.sgr.txt').splitlines()
            cursors[name]=cursor_state(session)
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def run_cancel(binary,side,project,root,out):
    tag='cancel'
    session=launch(binary,side,project,root,tag+side[:2])
    caps={};cursors={}
    try:
        subprocess.run(['tmux','send-keys','-t',session,'-l','!printf start; sleep 5; echo done'],check=True)
        bp.send(session,'Enter')
        time.sleep(.35)
        caps['pending']=capture_sgr(session,out/f'{side}-cancel-pending.sgr.txt').splitlines();cursors['pending']=cursor_state(session)
        bp.send(session,'Escape')
        time.sleep(.14)
        caps['armed']=capture_sgr(session,out/f'{side}-cancel-armed.sgr.txt').splitlines();cursors['armed']=cursor_state(session)
        bp.send(session,'Escape')
        time.sleep(.75)
        caps['cancelled']=capture_sgr(session,out/f'{side}-cancel-cancelled.sgr.txt').splitlines();cursors['cancelled']=cursor_state(session)
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def cursor_match(a,b):
    if a.get('visible') or b.get('visible'):return a==b
    return a.get('visible') is False and b.get('visible') is False

def main():
    upstream=pathlib.Path(sys.argv[1]).resolve();blood=pathlib.Path(sys.argv[2]).resolve()
    if len(sys.argv)>3:
        out=pathlib.Path(sys.argv[3]).resolve();out.mkdir(parents=True,exist_ok=True);cleanup=False
    else:
        out=pathlib.Path(tempfile.mkdtemp(prefix='bang-async-proof-'));cleanup=True
    server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    root=pathlib.Path(tempfile.mkdtemp(prefix='bang-async-root-'))
    errors=[]
    try:
        project=bp.make_project(root,server.server_port)
        cases=[
            ('simple',SIMPLE,[('pending250',.25),('pending700',.45),('complete',.7)]),
            ('collapsed',COLLAPSED,[('pending350',.35),('complete',1.05)]),
        ]
        comparisons=0;results={}
        for tag,command,schedule in cases:
            up,upcur=run_case(upstream,'upstream',project,root,out,tag,command,schedule)
            bl,blcur=run_case(blood,'blood',project,root,out,tag,command,schedule)
            for name,_delay in schedule:
                res=compare_sgr_lines(up[name],bl[name],canonical=True,normalize_placeholders=True)
                comparisons+=1
                results[f'{tag}-{name}']=res
                if res['rows'] or res['cells']:errors.append(f'{tag}-{name}: {res["rows"]} rows/{res["cells"]} cells differ')
                if not cursor_match(upcur[name],blcur[name]):errors.append(f'{tag}-{name}: cursor mismatch')
        up,upcur=run_cancel(upstream,'upstream',project,root,out)
        bl,blcur=run_cancel(blood,'blood',project,root,out)
        for name in ['pending','armed','cancelled']:
            res=compare_sgr_lines(up[name],bl[name],canonical=True,normalize_placeholders=True)
            comparisons+=1
            results[f'cancel-{name}']=res
            if res['rows'] or res['cells']:errors.append(f'cancel-{name}: {res["rows"]} rows/{res["cells"]} cells differ')
            if not cursor_match(upcur[name],blcur[name]):errors.append(f'cancel-{name}: cursor mismatch')
        artifact={
            'suite':'tui_bang_shell_async_streaming',
            'passed':not errors,
            'comparisons':comparisons,
            'errors':errors,
            'geometry_results':results,
            'upstream_sha':UPSTREAM_SHA,
            'upstream_binary':str(upstream),
            'upstream_binary_sha256':sha(upstream),
            'blood_binary':str(blood),
            'blood_binary_sha256':sha(blood),
            'width':80,'height':24,
            'scope':'Asynchronous bang shell lifecycle for quick deterministic commands: pending spinner/editor busy/footer states, streamed partial output before completion, completion replacement, pending collapsed tail with earlier-lines notice, completed collapsed head with more-lines notice, and two-Escape cancellation with armed footer hint, retained partial output, process termination, and pinned exit-1 completion at 80x24. Canonical cell+SGR is terminal-cell evidence, not pixel parity.',
            'known_gaps':['pipes rather than a true PTY and stdout/stderr terminal semantics are incomplete','interactive !!/!!! terminal modes','unknown control-sequence breadth','complex ZWJ/emoji renderer breadth','shutdown timing and cancellation race breadth','alternate sizes/themes','native clipboard integration and pixel parity'],
        }
        ARTIFACT.write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
        print(json.dumps({'passed':not errors,'comparisons':comparisons,'errors':errors,'artifact':str(ARTIFACT)}))
        return 0 if not errors else 1
    finally:
        server.shutdown();shutil.rmtree(root,ignore_errors=True)
        if cleanup:shutil.rmtree(out,ignore_errors=True)
if __name__=='__main__':raise SystemExit(main())
