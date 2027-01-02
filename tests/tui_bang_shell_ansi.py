#!/usr/bin/env python3
"""Paired physical proof for bang shell ANSI remapping and cursor-control stripping."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_bang_shell as bang_horizontal
from tui_main_editor_cursor import cursor_state,capture_sgr
from cell_sgr_compare import compare_sgr_lines

ROOT=pathlib.Path(__file__).resolve().parents[1]
ARTIFACT=ROOT/'docs'/'ux'/'tui-bang-shell-ansi-proof-2027-01-02.json'
UPSTREAM_SHA='b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'

def shell_quote_single(text):return "'"+text.replace("'","'\"'\"'")+"'"
def printf_cmd(text):return '!printf '+shell_quote_single(text)
CASES={
 'sgr16':printf_cmd(''.join('\\033[%dmF%d\\033[0m\\033[%dmB%d\\033[0m\\n' % (30+i,i,40+i,i) for i in range(8))+''.join('\\033[%dmH%d\\033[0m\\033[%dmG%d\\033[0m\\n' % (90+i,i,100+i,i) for i in range(8))),
 'attributes':printf_cmd('\\033[1mbold\\033[22m off \\033[3mitalic\\033[23m off \\033[4munder\\033[24m off \\033[9mstrike\\033[29m end\\n'),
 'extended':printf_cmd('\\033[38;5;196mred256\\033[0m \\033[48;5;21mbg256\\033[0m\\n\\033[38;2;255;0;0mredtrue\\033[0m \\033[48;2;0;0;255mbgtrue\\033[0m\\n'),
 'cursor':printf_cmd('abc\\r\\033[2Kzz\\nprogress\\r100%%\\nmove\\033[2Aup\\033[3Bdown\\033[sav\\033[urestored\\033[1Jend\\n'),
 'mixed':printf_cmd('plain \\033[31mred\\033[0m default\\n\\033[32mgreen\\033[39m after\\n'),
 'dcs':printf_cmd('\\033Psecret payload\\033\\\\visible\\n'),
 'apc':printf_cmd('before\\033_hidden\\033\\\\after\\n'),
 'unterminated-dcs':printf_cmd('\\033Phidden\\nvisible\\n'),
}

def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def launch(binary,side,project,root,tag):
    data=root/f'data-{side}-{tag}';data.mkdir(parents=True)
    session,_=bp.launch(binary,side,project,data,100,30,f'aa{side[:2]}{tag}',global_data=root/f'global-{side}-{tag}')
    if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} no landing')
    return session

def run_case(binary,side,project,root,out,tag,command):
    session=launch(binary,side,project,root,tag)
    try:
        subprocess.run(['tmux','send-keys','-t',session,'-l',command],check=True)
        bp.send(session,'Enter');time.sleep(1.15)
        cap=capture_sgr(session,out/f'{side}-{tag}.sgr.txt').splitlines()
        cur=cursor_state(session)
        return cap,cur
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def cursor_match(a,b):
    if a.get('visible') or b.get('visible'):return a==b
    return a.get('visible') is False and b.get('visible') is False

def main():
    upstream=pathlib.Path(sys.argv[1]).resolve();blood=pathlib.Path(sys.argv[2]).resolve()
    if len(sys.argv)>3:
        out=pathlib.Path(sys.argv[3]).resolve();out.mkdir(parents=True,exist_ok=True);cleanup=False
    else:
        out=pathlib.Path(tempfile.mkdtemp(prefix='bang-ansi-proof-'));cleanup=True
    server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    root=pathlib.Path(tempfile.mkdtemp(prefix='bang-ansi-root-'))
    errors=[]
    try:
        project=bp.make_project(root,server.server_port)
        comparisons=0;results={}
        for tag,command in CASES.items():
            up,upcur=run_case(upstream,'upstream',project,root,out,tag,command)
            bl,blcur=run_case(blood,'blood',project,root,out,tag,command)
            res=compare_sgr_lines(up,bl,canonical=True,normalize_placeholders=True)
            comparisons+=1;results[tag]=res
            if res['rows'] or res['cells']:errors.append(f'{tag}: {res["rows"]} rows/{res["cells"]} cells differ')
            if not cursor_match(upcur,blcur):errors.append(f'{tag}: cursor mismatch')

        bang_horizontal.LONG="!printf '\\033[31mabcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdefghijklmnopqrstuvwxyz\\033[0m\\n'"
        uph,uphcur=bang_horizontal.run(upstream,'upstream',project,root,out)
        blh,blhcur=bang_horizontal.run(blood,'blood',project,root,out)
        for state in uph:
            u=uph[state][16:24] if state=='typed' else uph[state]
            b=blh[state][16:24] if state=='typed' else blh[state]
            res=compare_sgr_lines(u,b,canonical=True,normalize_placeholders=True)
            comparisons+=1;results[f'ansi-horizontal-{state}']=res
            if res['rows'] or res['cells']:errors.append(f'ansi-horizontal-{state}: {res["rows"]} rows/{res["cells"]} cells differ')
            if not cursor_match(uphcur[state],blhcur[state]):errors.append(f'ansi-horizontal-{state}: cursor mismatch')
        artifact={
            'suite':'tui_bang_shell_ansi_cursor_control',
            'passed':not errors,
            'comparisons':comparisons,
            'errors':errors,
            'geometry_results':results,
            'upstream_sha':UPSTREAM_SHA,
            'upstream_binary':str(upstream),
            'upstream_binary_sha256':sha(upstream),
            'blood_binary':str(blood),
            'blood_binary_sha256':sha(blood),
            'width':100,'height':30,
            'scope':'Completed bang shell output rendering at 100x30: all ANSI16 foreground/background remaps, bright variants, bold/italic/underline/strike set-reset pairs, ANSI256 and truecolor passthrough, carriage-return overwrite simulation, erase/cursor/save/restore control stripping, DCS/APC command-string stripping including unterminated-newline recovery, default-color reset behavior, and ANSI-aware long-line right/left horizontal truncation/clamping through the standard shell-key lifecycle. Canonical cell+SGR evidence, not pixel parity.',
            'known_gaps':['OSC8 hyperlink click/open behavior and exact hyperlink indexing are not covered','unknown CSI/DCS/APC breadth is incomplete','streaming partial escape-sequence states are final-state only here','themes and pixel parity remain open'],
        }
        ARTIFACT.write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
        print(json.dumps({'passed':not errors,'comparisons':comparisons,'errors':errors,'artifact':str(ARTIFACT)}))
        return 0 if not errors else 1
    finally:
        server.shutdown();shutil.rmtree(root,ignore_errors=True)
        if cleanup:shutil.rmtree(out,ignore_errors=True)
if __name__=='__main__':raise SystemExit(main())
