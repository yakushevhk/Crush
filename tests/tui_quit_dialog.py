#!/usr/bin/env python3
"""Paired physical proof for the upstream quit-confirmation dialog."""
import hashlib,json,pathlib,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state,capture_sgr,compare_rows
from cell_sgr_compare import parse_cells

DIALOG_ROWS=list(range(10,20))
EDITOR_ROWS=[23,24,25,26]

def raw(session,seq):
    subprocess.run(['tmux','send-keys','-t',session,'-l',seq],check=True)

def raw_ignore_missing(session,seq):
    subprocess.run(['tmux','send-keys','-t',session,'-l',seq],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def move(session,col,row):
    raw(session,f'\x1b[<35;{col};{row}M')

def click(session,col,row):
    raw(session,f'\x1b[<0;{col};{row}M')
    time.sleep(.04)
    # A confirming press can close the process before the release bytes are
    # written; the release is irrelevant after process exit.
    raw_ignore_missing(session,f'\x1b[<0;{col};{row}m')

def cells(raw,indices):
    lines=raw.splitlines()
    return [parse_cells(lines[i]) if i<len(lines) else [] for i in indices]

def cap(session,out,side,name,indices):
    rawout=capture_sgr(session,out/f'{side}-{name}.sgr.txt')
    return {'cursor':cursor_state(session),'rows':cells(rawout,indices)}

def session_alive(session):
    return subprocess.run(['tmux','has-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0

def wait_session_closed(session,timeout=1.5):
    start=time.monotonic()
    while time.monotonic()-start<timeout:
        if not session_alive(session):return True
        time.sleep(.02)
    return False

def launch(binary,side,project,root,tag):
    data=root/f'data-{tag}-{side}';data.mkdir(parents=True)
    session,_=bp.launch(binary,side,project,data,60,30,f'quit{tag[:2]}{side}',global_data=root/f'global-{tag}-{side}')
    if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} {tag} no landing')
    return session

def run(binary,side,project,root,out):
    result={}
    session=launch(binary,side,project,root,'keyboard')
    try:
        bp.send(session,'a');time.sleep(.15)
        bp.send(session,'C-c');time.sleep(.22)
        result['open_default']=cap(session,out,side,'open-default',DIALOG_ROWS)
        bp.send(session,'Space');time.sleep(.18)
        result['space_closed_dialog_area']=cap(session,out,side,'space-closed-dialog-area',DIALOG_ROWS)
        result['space_closed_editor']=cap(session,out,side,'space-closed-editor',EDITOR_ROWS)
        bp.send(session,'C-c');time.sleep(.15)
        bp.send(session,'Right');time.sleep(.18)
        result['yep_selected']=cap(session,out,side,'yep-selected',DIALOG_ROWS)
        bp.send(session,'Enter')
        result['enter_on_yep_quits']=wait_session_closed(session)
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

    session=launch(binary,side,project,root,'closekeys')
    try:
        bp.send(session,'C-c');time.sleep(.15)
        bp.send(session,'Escape');time.sleep(.15)
        result['escape_closed']=cap(session,out,side,'escape-closed',DIALOG_ROWS)
        result['escape_close_keeps_process']=session_alive(session)
        bp.send(session,'C-c');time.sleep(.12)
        bp.send(session,'n');time.sleep(.15)
        result['n_closed']=cap(session,out,side,'n-closed',DIALOG_ROWS)
        result['n_close_keeps_process']=session_alive(session)
        bp.send(session,'C-c');time.sleep(.12)
        bp.send(session,'y')
        result['y_key_quits']=wait_session_closed(session)
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

    session=launch(binary,side,project,root,'twice')
    try:
        bp.send(session,'C-c');time.sleep(.13)
        result['first_ctrlc_keeps_process']=session_alive(session)
        bp.send(session,'C-c')
        result['second_ctrlc_quits']=wait_session_closed(session)
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

    session=launch(binary,side,project,root,'mouseyes')
    try:
        bp.send(session,'C-c');time.sleep(.15)
        move(session,24,15);time.sleep(.18)
        result['hover_yep']=cap(session,out,side,'hover-yep',DIALOG_ROWS)
        move(session,5,5);time.sleep(.18)
        result['hover_cleared']=cap(session,out,side,'hover-cleared',DIALOG_ROWS)
        move(session,24,15);time.sleep(.08)
        click(session,24,15);time.sleep(.18)
        result['mouse_first_yep_click_selects']=session_alive(session)
        result['mouse_yep_selected']=cap(session,out,side,'mouse-yep-selected',DIALOG_ROWS) if session_alive(session) else {'cursor':{},'rows':[]}
        click(session,24,15)
        result['mouse_second_yep_click_quits']=wait_session_closed(session)
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

    session=launch(binary,side,project,root,'mouseno')
    try:
        bp.send(session,'C-c');time.sleep(.15)
        move(session,36,15);time.sleep(.18)
        result['hover_nope']=cap(session,out,side,'hover-nope',DIALOG_ROWS)
        click(session,36,15);time.sleep(.18)
        result['mouse_nope_click_closes']=session_alive(session)
        result['mouse_nope_closed']=cap(session,out,side,'mouse-nope-closed',DIALOG_ROWS)
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return result

def cursor_match(a,b):
    if a.get('visible') or b.get('visible'):return a==b
    return a.get('visible') is False and b.get('visible') is False

def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def compare_capture_group(up,blood,states,comparisons,reports):
    for state in states:
        if state not in up or not isinstance(up[state],dict) or 'rows' not in up[state]:continue
        comparisons[f'{state}_cursor_exact']=cursor_match(up[state]['cursor'],blood[state]['cursor'])
        for i,(a,b) in enumerate(zip(up[state]['rows'],blood[state]['rows'])):
            cmp=compare_rows(a,b);reports[f'{state}_row{i}']=cmp;comparisons[f'{state}_row{i}_canonical_cell_sgr_exact']=cmp['cells']==0
        comparisons[f'{state}_row_count_exact']=len(up[state]['rows'])==len(blood[state]['rows'])

def main():
    if len(sys.argv)!=3:raise SystemExit('usage: tui_quit_dialog.py UPSTREAM_BIN BLOOD_BIN')
    root=pathlib.Path(tempfile.mkdtemp(prefix='quit-dialog-proof-'));out=pathlib.Path('docs/ux/quit-dialog');shutil.rmtree(out,ignore_errors=True);out.mkdir(parents=True)
    server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler);th=threading.Thread(target=server.serve_forever,daemon=True);th.start();upbin=pathlib.Path(sys.argv[1]).resolve();bloodbin=pathlib.Path(sys.argv[2]).resolve()
    try:
        project=bp.make_project(root,server.server_port)
        up=run(upbin,'upstream',project,root,out)
        blood=run(bloodbin,'blood',project,root,out)
    finally:
        server.shutdown();server.server_close();th.join(3);shutil.rmtree(root,ignore_errors=True)
    comparisons={};reports={}
    visual_states=['open_default','space_closed_dialog_area','space_closed_editor','yep_selected','escape_closed','n_closed','hover_yep','hover_cleared','mouse_yep_selected','hover_nope','mouse_nope_closed']
    compare_capture_group(up,blood,visual_states,comparisons,reports)
    for key in ['enter_on_yep_quits','first_ctrlc_keeps_process','second_ctrlc_quits','escape_close_keeps_process','n_close_keeps_process','y_key_quits','mouse_first_yep_click_selects','mouse_second_yep_click_quits','mouse_nope_click_closes']:
        comparisons[key+'_matches_upstream']=up[key]==blood[key]
        comparisons['upstream_'+key]=bool(up[key])
        comparisons['blood_'+key]=bool(blood[key])
    report={'date':'2027-01-02','purpose':'Prove the upstream ctrl+c quit-confirmation dialog visual, keyboard, and mouse lifecycle against '+runtime.UPSTREAM_SHA+'.','method':'Paired real tmux sessions at 60x30. Rows 10-19 cover the centered dialog and restored dialog area; rows 23-26 cover editor restoration after Space closes the dialog. Captures are compared as canonical terminal cells plus SGR state. The proof exercises first ctrl+c open, default Nope close through Space/Escape/n, Right selection, Enter/y/second ctrl+c confirm semantics, mouse hover/clear hover, first click selection, second click activation, and Nope click close. Hardware cursor positions are exact while visible and visibility-only while hidden because hidden terminal cursor positions are stale implementation details.','scope_limitations':['Only 60x30 is physically proven. Narrow/short-terminal balanced wrapping and hint shedding, running-subagent warning text, mouse press/release edge variants, resize interaction, quit-dialog interaction with other stacked dialogs, and pixel parity remain open.'],'upstream_sha256':sha(upbin),'blood_sha256':sha(bloodbin),'upstream':up,'blood':blood,'row_canonical':reports,'comparisons':comparisons,'passed':all(comparisons.values())}
    pathlib.Path('docs/ux/tui-quit-dialog-proof-2027-01-02.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
    print(json.dumps({'passed':report['passed'],'failed':[k for k,v in comparisons.items() if not v]}));return 0 if report['passed'] else 1
if __name__=='__main__':sys.exit(main())
