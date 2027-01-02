#!/usr/bin/env python3
"""Paired upstream/Blood proof for bang-shell mouse selection, copy, and click expansion."""
import base64,hashlib,json,os,pathlib,re,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from cell_sgr_compare import compare_sgr_lines
from tui_main_editor_cursor import cursor_state,capture_sgr

ROOT=pathlib.Path(__file__).resolve().parents[1]
ARTIFACT=ROOT/'docs'/'ux'/'tui-bang-shell-mouse-proof-2027-01-02.json'
RAW_DIR=ROOT/'docs'/'ux'/'bang-shell-mouse'
UPSTREAM_SHA='b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
OSC52=re.compile(rb'\x1b\]52;c;([A-Za-z0-9+/=]*)\x07')
OSC8=re.compile(rb'\x1b\]8;(?:[^;\x07\x1b]*);([^\x07\x1b]*)(?:\x07|\x1b\\)')
TWO="!printf 'alpha beta\\nsecond line\\n'"
URLTWO="!printf 'see https://example.com/a,b. end\\n'"
ANSIURL="!printf '\\033[31msee https://example.com/red.\\033[0m end\\n'"
ANSISELECT="!printf '\\033[31malpha beta\\033[0m\\n'"
SCROLLURL="!printf 'preabcdefghijklmnopqrstuvwxyz https://example.com/end. endabcdefghijklmnopqrstuvwxyzabcdef\\n'"
PENDINGLONG="!printf 'l01\\nl02\\nl03\\nl04\\nl05\\nl06\\nl07\\nl08\\nl09\\nl10\\nl11\\nl12\\n'; sleep 2; echo done"
LONGA="!printf 'aabcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ\\n'"
LONGZ="!printf 'zabcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ\\n'"
LONG="!printf 'l01\\nl02\\nl03\\nl04\\nl05\\nl06\\nl07\\nl08\\nl09\\nl10\\nl11\\nl12\\n'"

def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def mouse(session,button,x,y,release=False):
    subprocess.run(['tmux','send-keys','-t',session,'-l',f'\x1b[<{button};{x};{y}{"m" if release else "M"}'],check=True)
def snap(session,out,side,case,name):
    return capture_sgr(session,out/f'{case}-{name}-{side}.sgr.txt').splitlines(),cursor_state(session)
def cursor_match(a,b):
    if a.get('visible') or b.get('visible'):return a==b
    return a.get('visible') is False and b.get('visible') is False

def launch(binary,side,project,root,tag,extra_env=""):
    data=root/f'data-{side}-{tag}';data.mkdir(parents=True)
    session,_=bp.launch(binary,side,project,data,80,24,tag+side[:2],global_data=root/f'global-{side}-{tag}',extra_env=extra_env)
    if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} no landing')
    return session

def type_bang(session,command):
    subprocess.run(['tmux','send-keys','-t',session,'-l',command],check=True)
    bp.send(session,'Enter')
    time.sleep(.8)

def run_drag(binary,side,case,press,drag1,drag2,project,root,out,command=TWO):
    session=launch(binary,side,project,root,case.replace("_","")[:7]+str(len(case)))
    cap=root/f'wire-{case}-{side}.bin'
    snaps={};cursors={}
    try:
        type_bang(session,command)
        snaps['completed'],cursors['completed']=snap(session,out,side,case,'completed')
        subprocess.run(['tmux','pipe-pane','-t',session,'-o',f'cat >> {cap}'],check=True)
        mouse(session,0,*press);time.sleep(.1)
        snaps['mouse_down'],cursors['mouse_down']=snap(session,out,side,case,'mouse-down')
        mouse(session,32,*drag1);time.sleep(.1)
        snaps['drag_one'],cursors['drag_one']=snap(session,out,side,case,'drag-one')
        mouse(session,32,*drag2);time.sleep(.1)
        snaps['drag_two'],cursors['drag_two']=snap(session,out,side,case,'drag-two')
        mouse(session,0,*drag2,release=True);time.sleep(.1)
        snaps['release'],cursors['release']=snap(session,out,side,case,'release')
        time.sleep(.55)
        snaps['copied'],cursors['copied']=snap(session,out,side,case,'copied')
        subprocess.run(['tmux','pipe-pane','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        time.sleep(.08)
        wire=cap.read_bytes() if cap.exists() else b''
        payloads=[m.group(1).decode('ascii') for m in OSC52.finditer(wire)]
        return {'snaps':snaps,'cursors':cursors,'payloads':payloads,'wire_len':len(wire)}
    finally:
        subprocess.run(['tmux','pipe-pane','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def click_once(session,x,y):
    mouse(session,0,x,y);time.sleep(.1);mouse(session,0,x,y,release=True)

def run_expansion(binary,side,project,root,out,drag=False,click_y=5):
    tag=('shexdrag' if drag else 'shexpand')+str(click_y)
    session=launch(binary,side,project,root,tag)
    snaps={};cursors={}
    try:
        type_bang(session,LONG)
        snaps['collapsed'],cursors['collapsed']=snap(session,out,side,tag,'collapsed')
        if drag:
            mouse(session,0,4,5);time.sleep(.1)
            snaps['mouse_down'],cursors['mouse_down']=snap(session,out,side,tag,'mouse-down')
            mouse(session,32,8,5);time.sleep(.1)
            snaps['drag'],cursors['drag']=snap(session,out,side,tag,'drag')
            mouse(session,0,8,5,release=True);time.sleep(.62)
            snaps['after_wait'],cursors['after_wait']=snap(session,out,side,tag,'after-wait')
        else:
            click_once(session,4,click_y)
            snaps['before_delay'],cursors['before_delay']=snap(session,out,side,tag,'before-delay')
            time.sleep(.5)
            snaps['expanded'],cursors['expanded']=snap(session,out,side,tag,'expanded')
            click_once(session,4,5)
            time.sleep(.5)
            snaps['recollapsed'],cursors['recollapsed']=snap(session,out,side,tag,'recollapsed')
        return {'snaps':snaps,'cursors':cursors}
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def run_pending_expansion(binary,side,project,root,out):
    tag='shpending'
    session=launch(binary,side,project,root,tag)
    snaps={};cursors={}
    try:
        subprocess.run(['tmux','send-keys','-t',session,'-l',PENDINGLONG],check=True)
        bp.send(session,'Enter')
        time.sleep(.65)
        snaps['pending'],cursors['pending']=snap(session,out,side,tag,'pending')
        click_once(session,4,5)
        snaps['before_delay'],cursors['before_delay']=snap(session,out,side,tag,'before-delay')
        time.sleep(.46)
        snaps['expanded'],cursors['expanded']=snap(session,out,side,tag,'expanded')
        time.sleep(1.7)
        snaps['completed'],cursors['completed']=snap(session,out,side,tag,'completed')
        return {'snaps':snaps,'cursors':cursors}
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def run_multiitem(binary,side,project,root,out,mode):
    tag='shmi'+mode[:4]
    session=launch(binary,side,project,root,tag)
    cap=root/f'wire-{tag}-{side}.bin'
    snaps={};cursors={}
    try:
        if mode=='copy':
            type_bang(session,"!printf 'one\n'")
            type_bang(session,"!printf 'two\n'")
        else:
            type_bang(session,LONGA)
            type_bang(session,LONGZ)
        subprocess.run(['tmux','pipe-pane','-t',session,'-o',f'cat >> {cap}'],check=True)
        bp.send(session,'Tab');time.sleep(.08)
        snaps['latest_focused'],cursors['latest_focused']=snap(session,out,side,tag,'latest-focused')
        bp.send(session,'K');time.sleep(.12)
        snaps['first_focused'],cursors['first_focused']=snap(session,out,side,tag,'first-focused')
        if mode=='copy':
            bp.send(session,'c');time.sleep(.5)
            snaps['first_copied'],cursors['first_copied']=snap(session,out,side,tag,'first-copied')
        else:
            bp.send(session,'L');time.sleep(.16)
            snaps['first_scrolled'],cursors['first_scrolled']=snap(session,out,side,tag,'first-scrolled')
            bp.send(session,'J');time.sleep(.12)
            snaps['second_focused'],cursors['second_focused']=snap(session,out,side,tag,'second-focused')
            bp.send(session,'c');time.sleep(.5)
            snaps['second_copied'],cursors['second_copied']=snap(session,out,side,tag,'second-copied')
            bp.send(session,'L');time.sleep(.16)
            snaps['both_scrolled'],cursors['both_scrolled']=snap(session,out,side,tag,'both-scrolled')
        subprocess.run(['tmux','pipe-pane','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        time.sleep(.08)
        wire=cap.read_bytes() if cap.exists() else b''
        payloads=[base64.b64decode(m.group(1)).decode(errors='replace') for m in OSC52.finditer(wire)]
        return {'snaps':snaps,'cursors':cursors,'decoded_payloads':payloads}
    finally:
        subprocess.run(['tmux','pipe-pane','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def run_link(binary,side,project,root,out,command=URLTWO,tag='shlink',pre_scroll=False):
    mock=root/f'mockbin-{side}-{tag}';mock.mkdir(parents=True,exist_ok=True)
    log=root/f'open-{side}-{tag}.log'
    opener=mock/'xdg-open'
    opener.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> '+str(log)+'\n')
    os.chmod(opener,0o755)
    env='PATH='+str(mock)+':/usr/bin:/bin'
    session=launch(binary,side,project,root,tag,extra_env=env)
    cap=root/f'wire-link-{side}-{tag}.bin'
    snaps={};cursors={}
    try:
        subprocess.run(['tmux','pipe-pane','-t',session,'-o',f'cat >> {cap}'],check=True)
        type_bang(session,command)
        snaps['completed'],cursors['completed']=snap(session,out,side,tag,'completed')
        click_x=10
        if pre_scroll:
            bp.send(session,'Tab');time.sleep(.08)
            bp.send(session,'L');time.sleep(.14)
            snaps['scrolled'],cursors['scrolled']=snap(session,out,side,tag,'scrolled')
            click_x=30
        click_once(session,click_x,5)
        time.sleep(.58)
        snaps['opened'],cursors['opened']=snap(session,out,side,tag,'opened')
        subprocess.run(['tmux','pipe-pane','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        time.sleep(.05)
        wire=cap.read_bytes() if cap.exists() else b''
        osc8_urls=[m.group(1).decode(errors='replace') for m in OSC8.finditer(wire)]
        return {'snaps':snaps,'cursors':cursors,'open_log':log.read_text() if log.exists() else '','osc8_urls':osc8_urls}
    finally:
        subprocess.run(['tmux','pipe-pane','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def compare_pair(up,candidate,case,states):
    errors=[];comparisons=0;state_results={}
    for state in states:
        comparisons+=1
        cur_ok=cursor_match(up['cursors'][state],candidate['cursors'][state])
        canonical=compare_sgr_lines(up['snaps'][state],candidate['snaps'][state],canonical=True,normalize_placeholders=True)
        comparisons+=1
        state_errors=[]
        if canonical['rows'] or canonical['cells']:state_errors.append(f"canonical rows={canonical['rows']} cells={canonical['cells']}")
        if not cur_ok:state_errors.append(f"cursor {up['cursors'][state]!r} != {candidate['cursors'][state]!r}")
        state_results[state]={'pass':not state_errors,'canonical_cell_sgr':canonical,'cursor_upstream':up['cursors'][state],'cursor_blood':candidate['cursors'][state],'errors':state_errors}
        errors.extend(f'{case}/{state}: {x}' for x in state_errors)
    return errors,comparisons,state_results

def main():
    if len(sys.argv)!=3:raise SystemExit('usage: tui_bang_shell_mouse.py UPSTREAM_BIN BLOOD_BIN')
    upstream=pathlib.Path(sys.argv[1]).resolve();blood=pathlib.Path(sys.argv[2]).resolve()
    server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    root=pathlib.Path(tempfile.mkdtemp(prefix='bang-shell-mouse-proof-'))
    shutil.rmtree(RAW_DIR,ignore_errors=True);RAW_DIR.mkdir(parents=True,exist_ok=True)
    errors=[];comparisons=0;case_results={}
    drag_cases=[
      ('output_forward',(4,5),(7,5),(8,5),b'alph'),
      ('output_reverse',(8,5),(7,5),(4,5),b'alph'),
      ('cross_row',(4,5),(8,5),(8,6),b'alpha beta\nseco'),
      ('cross_row_reverse',(8,6),(8,5),(4,5),b'alpha beta\nseco'),
      ('header_command',(6,4),(9,4),(12,4),b'printf'),
      ('ansi_output_forward',(4,5),(7,5),(8,5),b'alph',ANSISELECT),
    ]
    try:
        project=bp.make_project(root,server.server_port)
        for drag_case in drag_cases:
            case,press,drag1,drag2,expected=drag_case[:5]
            command=drag_case[5] if len(drag_case)>5 else TWO
            up=run_drag(upstream,'upstream',case,press,drag1,drag2,project,root,RAW_DIR,command=command)
            candidate=run_drag(blood,'blood',case,press,drag1,drag2,project,root,RAW_DIR,command=command)
            case_errors=[];expected64=base64.b64encode(expected).decode()
            comparisons+=1
            if up['payloads']!=candidate['payloads']:case_errors.append(f"OSC52 {up['payloads']!r} != {candidate['payloads']!r}")
            comparisons+=1
            if candidate['payloads']!=[expected64]:case_errors.append(f"Blood OSC52 {candidate['payloads']!r} != expected {[expected64]!r}")
            e,c,states=compare_pair(up,candidate,case,['completed','mouse_down','drag_one','drag_two','release','copied'])
            comparisons+=c;case_errors.extend(e)
            case_results[case]={'pass':not case_errors,'gesture_one_based':{'press':press,'drag1':drag1,'drag2_release':drag2},'osc52_payloads_upstream':up['payloads'],'osc52_payloads_blood':candidate['payloads'],'expected_decoded':expected.decode(),'wire_bytes_upstream':up['wire_len'],'wire_bytes_blood':candidate['wire_len'],'states':states,'errors':case_errors}
            errors.extend(case_errors)
        for case,drag,click_y in [('click_expansion',False,5),('drag_no_expansion',True,5),('trunc_click_expansion',False,15)]:
            up=run_expansion(upstream,'upstream',project,root,RAW_DIR,drag=drag,click_y=click_y)
            candidate=run_expansion(blood,'blood',project,root,RAW_DIR,drag=drag,click_y=click_y)
            states=list(up['snaps'])
            e,c,state_results=compare_pair(up,candidate,case,states)
            comparisons+=c
            case_results[case]={'pass':not e,'states':state_results,'errors':e}
            errors.extend(e)
        up=run_pending_expansion(upstream,'upstream',project,root,RAW_DIR)
        candidate=run_pending_expansion(blood,'blood',project,root,RAW_DIR)
        e,c,state_results=compare_pair(up,candidate,'pending_click_expansion',['pending','before_delay','expanded','completed'])
        comparisons+=c
        case_results['pending_click_expansion']={'pass':not e,'states':state_results,'errors':e}
        errors.extend(e)
        for mode in ['copy','scroll']:
            up=run_multiitem(upstream,'upstream',project,root,RAW_DIR,mode)
            candidate=run_multiitem(blood,'blood',project,root,RAW_DIR,mode)
            case='multiitem_'+mode
            states=list(up['snaps'])
            e,c,state_results=compare_pair(up,candidate,case,states)
            comparisons+=c+1
            if up['decoded_payloads']!=candidate['decoded_payloads']:e.append(f"OSC52 decoded {up['decoded_payloads']!r} != {candidate['decoded_payloads']!r}")
            case_results[case]={'pass':not e,'states':state_results,'decoded_payloads_upstream':up['decoded_payloads'],'decoded_payloads_blood':candidate['decoded_payloads'],'errors':e}
            errors.extend(e)
        for case,command,expected_url,tag,pre_scroll in [('hyperlink_click',URLTWO,'https://example.com/a,b','shlinkplain',False),('hyperlink_ansi_click',ANSIURL,'https://example.com/red','shlinkansi',False),('hyperlink_scrolled_click',SCROLLURL,'https://example.com/end','shlinkscroll',True)]:
            up=run_link(upstream,'upstream',project,root,RAW_DIR,command=command,tag=tag,pre_scroll=pre_scroll)
            candidate=run_link(blood,'blood',project,root,RAW_DIR,command=command,tag=tag,pre_scroll=pre_scroll)
            states=['completed','opened'] if not pre_scroll else ['completed','scrolled','opened']
            e,c,state_results=compare_pair(up,candidate,case,states)
            comparisons+=c
            comparisons+=2
            if up['open_log']!=candidate['open_log']:e.append(f"open logs {up['open_log']!r} != {candidate['open_log']!r}")
            if candidate['open_log']!=expected_url+'\n':e.append(f"Blood open log {candidate['open_log']!r}")
            comparisons+=1
            if up['osc8_urls']!=candidate['osc8_urls']:e.append(f"OSC8 URLs {up['osc8_urls']!r} != {candidate['osc8_urls']!r}")
            comparisons+=1
            if expected_url not in candidate['osc8_urls'] or '' not in candidate['osc8_urls'] or any(u not in ('',expected_url) for u in candidate['osc8_urls']):e.append(f"Blood OSC8 URLs {candidate['osc8_urls']!r}")
            case_results[case]={'pass':not e,'states':state_results,'open_log_upstream':up['open_log'],'open_log_blood':candidate['open_log'],'osc8_urls_upstream':up['osc8_urls'],'osc8_urls_blood':candidate['osc8_urls'],'errors':e}
            errors.extend(e)
    finally:
        server.shutdown();server.server_close();shutil.rmtree(root,ignore_errors=True)
    artifact={'suite':'tui_bang_shell_mouse','passed':not errors,'comparisons':comparisons,'errors':errors,'cases':case_results,'upstream_sha':UPSTREAM_SHA,'upstream_binary':str(upstream),'upstream_binary_sha256':sha(upstream),'blood_binary':str(blood),'blood_binary_sha256':sha(blood),'width':80,'height':24,'scope':'Completed bang shell cards in a deterministic tmux fixture: forward/reverse plain and ANSI-colored output drags, cross-row drags, command-header drag, exact delayed OSC52 payloads, canonical selection visuals including the upstream gutter-highlight coordinate quirk, plain-click 400ms expansion/recollapse including clicks on completed and streaming collapsed-overflow rows, K/J selected-item routing with independent horizontal offsets and copy payloads, and drag cancellation of delayed expansion, plus bare, ANSI-colored, and horizontally scrolled URL OSC8 wire emission and hyperlink click-open through a synthetic xdg-open fixture with trailing punctuation trimmed from the target. Canonical cell+SGR is terminal-cell evidence, not pixel parity.','known_gaps':['pre-existing OSC8 input breadth','ANSI style transitions inside URL text','wide/alternate geometries/themes','native clipboard verification/failure and pixel parity']}
    ARTIFACT.write_text(json.dumps(artifact,indent=2,ensure_ascii=False,sort_keys=True)+'\n')
    print(json.dumps({'passed':not errors,'comparisons':comparisons,'cases':len(case_results),'errors':errors[:20],'artifact':str(ARTIFACT)},indent=2))
    return 0 if not errors else 1

if __name__=='__main__':raise SystemExit(main())
