#!/usr/bin/env python3
"""Paired physical proof for upstream interactive !!/!!! terminal panels."""
import hashlib,json,pathlib,re,shutil,subprocess,sys,tempfile,threading,time
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import cursor_state,capture_sgr
from tui_file_paste import paste_text
from cell_sgr_compare import compare_sgr_lines

ROOT=pathlib.Path(__file__).resolve().parents[1]
ARTIFACT=ROOT/'docs'/'ux'/'interactive-terminal-proof-2027-01-02.json'
OSC8_RE=re.compile(rb"\x1b\]8;(?:[^;\x07\x1b]*);([^\x07\x1b]*)(?:\x07|\x1b\\)")
UPSTREAM_SHA='b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'

def sha(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def launch(binary,side,project,root,tag,extra_env=""):
    data=root/f'data-{side}-{tag}';data.mkdir(parents=True)
    session,_=bp.launch(binary,side,project,data,80,24,f'it{side}{tag}',global_data=root/f'global-{side}-{tag}',extra_env=extra_env)
    if not bp.wait_text(session,'NORMAL',timeout=8)[0]:raise RuntimeError(f'{side} no landing')
    return session

def cap(session,out,side,name):
    return capture_sgr(session,out/f'{side}-{name}.sgr.txt').splitlines(),cursor_state(session)

def type_literal(session,text):
    subprocess.run(['tmux','send-keys','-t',session,'-l',text],check=True)

def ctrl_q(session):
    subprocess.run(['tmux','send-keys','-t',session,'-H','11'],check=True)

def ctrl_f(session):
    subprocess.run(['tmux','send-keys','-t',session,'-H','06'],check=True)

def run_landing(binary,side,project,root,out):
    session=launch(binary,side,project,root,'land')
    caps={};cursors={}
    try:
        type_literal(session,'!!printf lf; sleep 2')
        bp.send(session,'Enter');time.sleep(.2);ctrl_q(session);time.sleep(.25)
        caps['landing_fullscreen'],cursors['landing_fullscreen']=cap(session,out,side,'landing-fullscreen')
        time.sleep(.1)
        caps['landing_grace'],cursors['landing_grace']=cap(session,out,side,'landing-grace')
        time.sleep(.5);ctrl_q(session);bp.wait_text(session,'exit 137',timeout=1.8);time.sleep(.2)
        caps['landing_ctrlq'],cursors['landing_ctrlq']=cap(session,out,side,'landing-ctrlq')
        type_literal(session,'hello');bp.send(session,'Enter');time.sleep(.85)
        caps['landing_materialized'],cursors['landing_materialized']=cap(session,out,side,'landing-materialized')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def run_docked(binary,side,project,root,out):
    session=launch(binary,side,project,root,'dock')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!printf hi; sleep 1')
        bp.send(session,'Enter');time.sleep(.45)
        caps['docked_running'],cursors['docked_running']=cap(session,out,side,'docked-running')
        time.sleep(1.8)
        caps['natural_persisted'],cursors['natural_persisted']=cap(session,out,side,'natural-persisted')

        type_literal(session,'!!printf zz; sleep 5')
        bp.send(session,'Enter');time.sleep(.3)
        ctrl_q(session);time.sleep(.1)
        caps['ctrlq_grace'],cursors['ctrlq_grace']=cap(session,out,side,'ctrlq-grace')
        time.sleep(.5);ctrl_q(session);bp.wait_text(session,'exit 137',timeout=1.8);time.sleep(.2)
        caps['ctrlq_persisted'],cursors['ctrlq_persisted']=cap(session,out,side,'ctrlq-persisted')

        type_literal(session,'!!cat')
        bp.send(session,'Enter');time.sleep(.5)
        type_literal(session,'abc')
        bp.send(session,'Enter');time.sleep(.35)
        caps['input_cat'],cursors['input_cat']=cap(session,out,side,'input-cat')
        ctrl_q(session);bp.wait_text(session,'exit 137',timeout=1.8);time.sleep(.2)

        type_literal(session,'!!printf fs; sleep 3')
        bp.send(session,'Enter');time.sleep(.5)
        ctrl_f(session);time.sleep(.25)
        caps['toggled_fullscreen'],cursors['toggled_fullscreen']=cap(session,out,side,'toggled-fullscreen')
        ctrl_f(session);time.sleep(.25)
        bp.send(session,'Tab');time.sleep(.25)
        caps['tab_chat_focus'],cursors['tab_chat_focus']=cap(session,out,side,'tab-chat-focus')
        bp.send(session,'Tab');time.sleep(.12)
        bp.send(session,'Tab');time.sleep(.12)
        ctrl_q(session);bp.wait_text(session,'exit 137',timeout=1.8);time.sleep(.2)

        type_literal(session,'!!!printf secret; sleep 1')
        time.sleep(.2)
        caps['private_typed'],cursors['private_typed']=cap(session,out,side,'private-typed')
        bp.send(session,'Enter');time.sleep(.35)
        caps['private_running'],cursors['private_running']=cap(session,out,side,'private-running')
        time.sleep(1.0)
        caps['private_finished'],cursors['private_finished']=cap(session,out,side,'private-finished')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors


def run_bare(binary,side,project,root,out):
    session=launch(binary,side,project,root,'bare')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!')
        bp.send(session,'Enter');bp.wait_text(session,'project$',timeout=3);time.sleep(.1)
        caps['bare_shell_running'],cursors['bare_shell_running']=cap(session,out,side,'bare-shell-running')
        type_literal(session,'printf bi')
        bp.send(session,'Enter');bp.wait_text(session,'bi',timeout=2);time.sleep(.15)
        caps['bare_shell_input'],cursors['bare_shell_input']=cap(session,out,side,'bare-shell-input')
        type_literal(session,'exit')
        bp.send(session,'Enter');bp.wait_text(session,'interactive shell',timeout=1.8);time.sleep(.25)
        caps['bare_shell_persisted'],cursors['bare_shell_persisted']=cap(session,out,side,'bare-shell-persisted')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors


def run_protocol(binary,side,project,root,out):
    session=launch(binary,side,project,root,'proto')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-probe.py');bp.send(session,'Enter');time.sleep(1.5)
        caps['device_attributes'],cursors['device_attributes']=cap(session,out,side,'device-attributes')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors


def run_paste(binary,side,project,root,out):
    caps={};cursors={}
    session=launch(binary,side,project,root,'pastebr')
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-paste-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2)
        paste_text(session,'abc\ndef');bp.wait_text(session,'paste=',timeout=2);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.15)
        caps['bracketed_paste'],cursors['bracketed_paste']=cap(session,out,side,'bracketed-paste')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    session=launch(binary,side,project,root,'pasteraw')
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-paste-raw-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2)
        paste_text(session,'abc\ndef');bp.wait_text(session,'paste=',timeout=2);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.15)
        caps['unbracketed_paste'],cursors['unbracketed_paste']=cap(session,out,side,'unbracketed-paste')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors


def run_focus_events(binary,side,project,root,out):
    session=launch(binary,side,project,root,'focus')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-focus-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2);time.sleep(1.7)
        for _ in range(3):
            bp.send(session,'Tab');time.sleep(.18)
        bp.wait_text(session,'focus=',timeout=3);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.15)
        caps['focus_events'],cursors['focus_events']=cap(session,out,side,'focus-events')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors


def save_probe_input(project,out,side,name):
    src=project/'.probe-input.bin'
    if src.exists():shutil.copyfile(src,out/f'{side}-{name}.input.bin')

def mouse_seq(session,button,x,y,release=False):
    suffix='m' if release else 'M'
    subprocess.run(['tmux','send-keys','-t',session,'-l',f'[<{button};{x};{y}{suffix}'],check=True,stdout=subprocess.DEVNULL)

def run_mouse_events(binary,side,project,root,out):
    session=launch(binary,side,project,root,'mouse')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-mouse-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2)
        mouse_seq(session,0,4,12);time.sleep(.05);mouse_seq(session,0,4,12,True);time.sleep(.12)
        mouse_seq(session,64,4,12);bp.wait_text(session,'mouse=',timeout=3);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.15)
        caps['mouse_events'],cursors['mouse_events']=cap(session,out,side,'mouse-events');save_probe_input(project,out,side,'mouse-events')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors


def run_mouse_motion_modes(binary,side,project,root,out):
    caps={};cursors={}
    session=launch(binary,side,project,root,'mousedrag')
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-mouse-drag-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2);time.sleep(1.7)
        sequence='[<0;4;12M'+'[<32;5;12M'+'[<32;6;13M'+'[<0;6;13m'
        subprocess.run(['tmux','send-keys','-t',session,'-l',sequence],check=True)
        bp.wait_text(session,'mouse=',timeout=4);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.15)
        caps['mouse_drag_mode'],cursors['mouse_drag_mode']=cap(session,out,side,'mouse-drag-mode');save_probe_input(project,out,side,'mouse-drag-mode')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    session=launch(binary,side,project,root,'mousemotion')
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-mouse-motion-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2);time.sleep(1.7)
        sequence='[<35;4;12M'+'[<35;6;13M'+'[<0;6;13M'+'[<32;7;13M'+'[<0;7;13m'
        subprocess.run(['tmux','send-keys','-t',session,'-l',sequence],check=True)
        bp.wait_text(session,'mouse=',timeout=4);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.15)
        caps['mouse_any_motion_mode'],cursors['mouse_any_motion_mode']=cap(session,out,side,'mouse-any-motion-mode');save_probe_input(project,out,side,'mouse-any-motion-mode')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def run_wheel_coalescing(binary,side,project,root,out):
    session=launch(binary,side,project,root,'wheelco')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-mouse-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2)
        subprocess.run(['tmux','send-keys','-t',session,'-l','[<64;4;12M[<65;4;12M'],check=True,stdout=subprocess.DEVNULL)
        time.sleep(.04)
        mouse_seq(session,64,4,12)
        bp.wait_text(session,'mouse=',timeout=4);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.15)
        caps['wheel_coalescing'],cursors['wheel_coalescing']=cap(session,out,side,'wheel-coalescing')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def run_key_events(binary,side,project,root,out):
    session=launch(binary,side,project,root,'keys')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.55)
        type_literal(session,'!!python3 .iterm-key-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2);time.sleep(1.7)
        for key in ['Up','Down','Left','Right','Home','End','PageUp','PageDown','BTab','M-x','S-x','C-a','Insert','Delete','F1','F2','F5','F12','C-Up','C-Down','C-Left','C-Right','S-Up','S-Down','S-Left','S-Right','M-Up','C-Home','C-End','C-M-Up','C-M-Down','C-M-Left','C-M-Right','C-S-Up','C-S-Down','C-S-Left','C-S-Right','M-S-Up','M-S-Down','M-S-Left','M-S-Right','S-Home','S-End','C-S-Home','C-S-End','M-Home','M-End','C-Insert','S-Insert','C-Delete','S-Delete','M-Delete','S-F1','C-F1','M-F1','C-S-F1','C-M-x','M-X','Enter','BSpace','Escape','Space','M-!','M-A','C-Space','C-?']:
            bp.send(session,key);time.sleep(.08)
        type_literal(session,'éЖ😊');time.sleep(.3)
        bp.wait_text(session,'keys=',timeout=3);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.35)
        caps['key_events'],cursors['key_events']=cap(session,out,side,'key-events');save_probe_input(project,out,side,'key-events')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors


def run_editor_shifted_keys(binary,side,project,root,out):
    session=launch(binary,side,project,root,'edshift')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        for key in ['X','S-x','!','S-1','x']:
            bp.send(session,key);time.sleep(.12)
        caps['editor_shifted_keys'],cursors['editor_shifted_keys']=cap(session,out,side,'editor-shifted-keys')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def run_modify_other_keys(binary,side,project,root,out):
    session=launch(binary,side,project,root,'mok')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-mok-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2);time.sleep(1.2)
        for key in ['M-x','M-X','C-x','C-S-x','C-M-x','Enter','a']:
            bp.send(session,key);time.sleep(.1)
        type_literal(session,'X!é');time.sleep(.3)
        bp.wait_text(session,'keys=',timeout=3);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.15)
        caps['modify_other_keys'],cursors['modify_other_keys']=cap(session,out,side,'modify-other-keys');save_probe_input(project,out,side,'modify-other-keys')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors


def run_modify_other_keys_level1(binary,side,project,root,out):
    session=launch(binary,side,project,root,'mok1')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-mok1-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2);time.sleep(1.2)
        for key in ['M-x','M-X','C-x','C-S-x','C-M-x','M-A','Enter','BSpace','Escape','Space','C-Space','C-?','M-!']:
            bp.send(session,key);time.sleep(.1)
        bp.wait_text(session,'keys=',timeout=3);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.15)
        caps['modify_other_keys_level1'],cursors['modify_other_keys_level1']=cap(session,out,side,'modify-other-keys-level1');save_probe_input(project,out,side,'modify-other-keys-level1')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors


def run_kitty_key_events(binary,side,project,root,out):
    session=launch(binary,side,project,root,'kittykeys')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-kitty-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2);time.sleep(1.7)
        sequence='[97;1:1u'+'[97;1:3u'+'[97;5:1u'+'[97;5:3u'+'[1;1:1A'+'[1;1:3A'+'[13;2:1u'+'[13;2:3u'
        subprocess.run(['tmux','send-keys','-t',session,'-l',sequence],check=True)
        bp.wait_text(session,'keys=',timeout=4);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.15)
        caps['kitty_key_events'],cursors['kitty_key_events']=cap(session,out,side,'kitty-key-events');save_probe_input(project,out,side,'kitty-key-events')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def run_input_order(binary,side,project,root,out):
    session=launch(binary,side,project,root,'order')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-order-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2);time.sleep(1.7)
        sequence='a'+'[200~xy[201~'+'[<0;4;12M'+'[<0;4;12m'+'[<64;4;12M'+'b'+'[200~z\nw[201~'+'[1;5C'+'[Z'+'[<65;4;12M'+'c'
        subprocess.run(['tmux','send-keys','-t',session,'-l',sequence],check=True)
        bp.wait_text(session,'order=',timeout=4);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.15)
        caps['input_order'],cursors['input_order']=cap(session,out,side,'input-order');save_probe_input(project,out,side,'input-order')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def run_title_alt(binary,side,project,root,out):
    caps={};cursors={}
    session=launch(binary,side,project,root,'titleonly')
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-title-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2);time.sleep(.25)
        caps['child_title'],cursors['child_title']=cap(session,out,side,'child-title')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    session=launch(binary,side,project,root,'altonly')
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-alt-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'ALTSCREEN',timeout=2);time.sleep(.25)
        caps['alt_screen'],cursors['alt_screen']=cap(session,out,side,'alt-screen')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    session=launch(binary,side,project,root,'altrestoreonly')
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-alt-restore-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'RESTORED',timeout=3);bp.wait_text(session,'tab focus chat',timeout=3);time.sleep(.15)
        caps['alt_restore'],cursors['alt_restore']=cap(session,out,side,'alt-restore')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def run_palette(binary,side,project,root,out,tag='palette',state_prefix='palette',extra_env=""):
    session=launch(binary,side,project,root,tag,extra_env=extra_env)
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-palette-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'reply=',timeout=3);time.sleep(.2)
        caps[f'{state_prefix}_osc4'],cursors[f'{state_prefix}_osc4']=cap(session,out,side,f'{state_prefix}-osc4')
        type_literal(session,'x')
        bp.wait_text(session,'restored-ready',timeout=3);time.sleep(.2)
        caps[f'{state_prefix}_osc104'],cursors[f'{state_prefix}_osc104']=cap(session,out,side,f'{state_prefix}-osc104');save_probe_input(project,out,side,f'{state_prefix}-osc104')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def run_color_links(binary,side,project,root,out):
    caps={};cursors={}
    session=launch(binary,side,project,root,'colorlinks')
    wire=root/f'wire-color-{side}.bin'
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        subprocess.run(['tmux','pipe-pane','-t',session,'-o',f'cat >> {wire}'],check=True)
        type_literal(session,'!!python3 .iterm-color-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'READY',timeout=2);time.sleep(.35)
        caps['color_links'],cursors['color_links']=cap(session,out,side,'color-links')
        subprocess.run(['tmux','pipe-pane','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        time.sleep(.08)
        data=wire.read_bytes() if wire.exists() else b''
        urls=[m.group(1).decode(errors='replace') for m in OSC8_RE.finditer(data)]
        canonical=[]
        active=False
        for url in urls:
            if url:
                if active:
                    canonical.append('')
                canonical.append(url)
                active=True
            elif active:
                canonical.append('')
                active=False
        shutil.copyfile(wire,out/f'{side}-color-links-wire.bin') if wire.exists() else None
        (out/f'{side}-color-links.osc8.txt').write_text('\n'.join(canonical)+'\n')
    finally:
        subprocess.run(['tmux','pipe-pane','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def resize_window(session,width,height):
    subprocess.run(['tmux','resize-window','-t',session,'-x',str(width),'-y',str(height)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def run_resize(binary,side,project,root,out):
    session=launch(binary,side,project,root,'resize')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,"!!printf 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\\n123456789012345678901234567890\\n'; echo OUT\"\"DONE; sleep 5")
        bp.send(session,'Enter');bp.wait_text(session,'OUTDONE',timeout=3)
        resize_window(session,100,30);time.sleep(.45)
        caps['docked_resize_100'],cursors['docked_resize_100']=cap(session,out,side,'docked-resize-100')
        ctrl_f(session);time.sleep(.25)
        resize_window(session,120,30);time.sleep(.45)
        caps['fullscreen_resize_120'],cursors['fullscreen_resize_120']=cap(session,out,side,'fullscreen-resize-120')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(['tmux','resize-window','-t',session,'-x','80','-y','24'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors


def run_bell(binary,side,project,root,out):
    session=launch(binary,side,project,root,'bell')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.9)
        type_literal(session,"!!printf '\\a'; sleep 2")
        bp.send(session,'Enter');time.sleep(.55)
        caps['terminal_bell_notice'],cursors['terminal_bell_notice']=cap(session,out,side,'terminal-bell-notice')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def run_scrollback_capture(binary,side,project,root,out):
    session=launch(binary,side,project,root,'scrollback')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-scrollback-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'… 24 more lines',timeout=5);time.sleep(.3)
        caps['scrollback_capture'],cursors['scrollback_capture']=cap(session,out,side,'scrollback-capture')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors


def run_resize_protocol(binary,side,project,root,out):
    session=launch(binary,side,project,root,'resizeproto')
    caps={};cursors={}
    try:
        type_literal(session,'hello');bp.send(session,'Enter');bp.wait_text(session,'bench-response-hello',timeout=2);time.sleep(.15)
        type_literal(session,'!!python3 .iterm-resize-probe.py')
        bp.send(session,'Enter');bp.wait_text(session,'size=',timeout=2)
        resize_window(session,100,30);bp.wait_text(session,'resize=',timeout=3);time.sleep(.5)
        caps['resize_protocol'],cursors['resize_protocol']=cap(session,out,side,'resize-protocol')
    finally:
        subprocess.run(['tmux','kill-session','-t',session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(['tmux','resize-window','-t',session,'-x','80','-y','24'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return caps,cursors

def cursor_match(a,b):
    if a.get('visible') or b.get('visible'):return a==b
    return a.get('visible') is False and b.get('visible') is False

def main():
    upstream=pathlib.Path(sys.argv[1]).resolve();blood=pathlib.Path(sys.argv[2]).resolve()
    if len(sys.argv)>3:
        out=pathlib.Path(sys.argv[3]).resolve();out.mkdir(parents=True,exist_ok=True);cleanup=False
    else:
        out=pathlib.Path(tempfile.mkdtemp(prefix='iterm-proof-'));cleanup=True
    server=ThreadingHTTPServer(('127.0.0.1',0),bp.BenchHandler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    root=pathlib.Path(tempfile.mkdtemp(prefix='iterm-root-'))
    errors=[]
    try:
        project=bp.make_project(root,server.server_port)
        (project/'.iterm-probe.py').write_text('import os,sys,select,time\nos.write(1,b"\\x1b[c")\nsys.stdout.flush()\nr,_,_=select.select([0],[],[],1)\ndata=os.read(0,256) if r else b""\nprint("reply="+repr(data),flush=True)\ntime.sleep(5)\n')
        (project/'.iterm-paste-probe.py').write_text('import os,sys,select,termios,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nos.write(1,b"\\x1b[?2004h")\nprint("READY",flush=True)\nr,_,_=select.select([0],[],[],1)\ndata=os.read(0,256) if r else b""\nos.write(1,b"\\x1b[?2004l")\ntermios.tcsetattr(0,termios.TCSANOW,old)\nprint("paste="+repr(data))\n')
        (project/'.iterm-paste-raw-probe.py').write_text('import os,select,termios,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nprint("READY",flush=True)\nr,_,_=select.select([0],[],[],3)\ndata=os.read(0,256) if r else b""\ntermios.tcsetattr(0,termios.TCSANOW,old)\nprint("paste="+repr(data))\n')
        (project/'.iterm-focus-probe.py').write_text('import os,select,termios,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nos.write(1,b"\\x1b[?1004h")\nprint("READY",flush=True)\ndata=b""\nfirst=True\nwhile True:\n r,_,_=select.select([0],[],[],2.5 if first else .8)\n if not r: break\n first=False\n data+=os.read(0,256)\nos.write(1,b"\\x1b[?1004l")\ntermios.tcsetattr(0,termios.TCSANOW,old)\nprint("focus="+repr(data))\n')
        (project/'.iterm-mouse-probe.py').write_text('import os,select,termios,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nos.write(1,b"\\x1b[?1000h\\x1b[?1006h")\nprint("READY",flush=True)\ndata=b""\nfirst=True\nwhile True:\n r,_,_=select.select([0],[],[],2.5 if first else .8)\n if not r: break\n first=False\n data+=os.read(0,256)\nos.write(1,b"\\x1b[?1000l\\x1b[?1006l")\ntermios.tcsetattr(0,termios.TCSANOW,old)\nopen(".probe-input.bin","wb").write(data)\nprint("mouse="+repr(data))\n')
        (project/'.iterm-order-probe.py').write_text('import os,select,termios,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nos.write(1,b"\\x1b[?2004h\\x1b[?1000h\\x1b[?1006h")\nprint("READY",flush=True)\ndata=b""\nfirst=True\nwhile True:\n r,_,_=select.select([0],[],[],2.5 if first else .6)\n if not r: break\n first=False\n data+=os.read(0,512)\nos.write(1,b"\\x1b[?2004l\\x1b[?1000l\\x1b[?1006l")\ntermios.tcsetattr(0,termios.TCSANOW,old)\nopen(".probe-input.bin","wb").write(data)\nprint("order="+repr(data))\n')
        (project/'.iterm-title-probe.py').write_text('import os,time\nos.write(1,b"\\x1b]2;child-title\\x07")\nprint("READY",flush=True)\ntime.sleep(5)\n')
        (project/'.iterm-alt-probe.py').write_text('import os,time\nos.write(1,b"\\x1b[?1049h\\x1b[2J\\x1b[1;1HALTSCREEN")\ntime.sleep(5)\n')
        (project/'.iterm-alt-restore-probe.py').write_text('import os\nos.write(1,b"before\\n\\x1b[?1049h\\x1b[2J\\x1b[1;1HHIDDEN\\x1b[?1049lRESTORED\\n")\n')
        (project/'.iterm-palette-probe.py').write_text('import os,select,termios,time,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nos.write(1,b"\\x1b]4;200;rgb:1200/3400/5600\\x1b\\\\")\ntime.sleep(.2)\nos.write(1,b"\\x1b[38;5;200mPALETTE\\x1b[0m\\n")\nos.write(1,b"\\x1b]4;200;?\\x1b\\\\")\ndata=b""\nwhile True:\n r,_,_=select.select([0],[],[],.8)\n if not r: break\n data+=os.read(0,256)\ntermios.tcsetattr(0,termios.TCSANOW,old)\nopen(".probe-input.bin","wb").write(data)\nprint("reply="+repr(data),flush=True)\ntty.setraw(0)\nr,_,_=select.select([0],[],[],3)\nif r: data+=os.read(0,16)\nopen(".probe-input.bin","wb").write(data)\ntty.setraw(0)\nos.write(1,b"\\x1b]104;200\\x1b\\\\")\ntime.sleep(.2)\nos.write(1,b"\\x1b[38;5;200mRESTORED\\x1b[0m\\n")\ntermios.tcsetattr(0,termios.TCSANOW,old)\nprint("restored-ready",flush=True)\ntime.sleep(5)\n')
        (project/'.iterm-color-probe.py').write_text('import os,time\nos.write(1,b"\\x1b[31mRED\\x1b[0m \\x1b[1;34mBOLDBLUE\\x1b[0m\\n\\x1b[48;5;12mBG\\x1b[0m \\x1b[4mUNDER\\x1b[0m\\nhttp://example.com/path.\\n\\x1b]8;;https://child.example\\x07CHILDLINK\\x1b]8;;\\x07\\nREADY\\n")\ntime.sleep(5)\n')
        (project/'.iterm-scrollback-probe.py').write_text('import os,sys\ncols=os.get_terminal_size().columns\nfor i in range(1,29): print(f"row{i:02d}")\nsys.stdout.write("E"*cols+"\\n")\nsys.stdout.write("EDGEAFTER\\n")\nsys.stdout.write("W"*(cols+1)+"\\n")\nsys.stdout.write("WRAPAFTER\\n")\nsys.stdout.write("SCROLLBACKDONE\\n")\nsys.stdout.flush()\n')
        (project/'.iterm-resize-probe.py').write_text('import os,signal,time\ns=os.get_terminal_size()\nprint(f"size={s.columns}x{s.lines}",flush=True)\ndef h(a,b):\n s=os.get_terminal_size()\n print(f"resize={s.columns}x{s.lines}",flush=True)\nsignal.signal(signal.SIGWINCH,h)\ntime.sleep(5)\n')
        (project/'.iterm-mouse-drag-probe.py').write_text('import os,select,termios,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nos.write(1,b"\\x1b[?1002h\\x1b[?1006h")\nprint("READY",flush=True)\ndata=b""\nfirst=True\nwhile True:\n r,_,_=select.select([0],[],[],2.5 if first else .8)\n if not r: break\n first=False\n data+=os.read(0,256)\nos.write(1,b"\\x1b[?1002l\\x1b[?1006l")\ntermios.tcsetattr(0,termios.TCSANOW,old)\nopen(".probe-input.bin","wb").write(data)\nprint("mouse="+repr(data))\n')
        (project/'.iterm-mouse-motion-probe.py').write_text('import os,select,termios,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nos.write(1,b"\\x1b[?1003h\\x1b[?1006h")\nprint("READY",flush=True)\ndata=b""\nfirst=True\nwhile True:\n r,_,_=select.select([0],[],[],2.5 if first else .8)\n if not r: break\n first=False\n data+=os.read(0,256)\nos.write(1,b"\\x1b[?1003l\\x1b[?1006l")\ntermios.tcsetattr(0,termios.TCSANOW,old)\nopen(".probe-input.bin","wb").write(data)\nprint("mouse="+repr(data))\n')
        (project/'.iterm-kitty-probe.py').write_text('import os,select,termios,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nos.write(1,b"\\x1b[=3u")\nprint("READY",flush=True)\ndata=b""\nfirst=True\nwhile True:\n r,_,_=select.select([0],[],[],2.5 if first else .8)\n if not r: break\n first=False\n data+=os.read(0,256)\nopen(".probe-input.bin","wb").write(data)\ntermios.tcsetattr(0,termios.TCSANOW,old)\nprint("keys="+repr(data))\n')
        (project/'.iterm-key-probe.py').write_text('import os,select,termios,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nos.write(1,b"\\x1b[?1h")\nprint("READY",flush=True)\ndata=b""\nfirst=True\nwhile True:\n r,_,_=select.select([0],[],[],2.5 if first else .8)\n if not r: break\n first=False\n data+=os.read(0,256)\nos.write(1,b"\\x1b[?1l")\ntermios.tcsetattr(0,termios.TCSANOW,old)\nopen(".probe-input.bin","wb").write(data)\nprint("keys="+repr(data))\n')
        (project/'.iterm-mok-probe.py').write_text('import os,select,termios,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nos.write(1,b"\\x1b[>4;2m\\x1b[20h")\nprint("READY",flush=True)\ndata=b""\nfirst=True\nwhile True:\n r,_,_=select.select([0],[],[],2.0 if first else .6)\n if not r: break\n first=False\n data+=os.read(0,256)\nos.write(1,b"\\x1b[>4;0m\\x1b[20l")\ntermios.tcsetattr(0,termios.TCSANOW,old)\nopen(".probe-input.bin","wb").write(data)\nprint("keys="+repr(data),flush=True)\n')
        (project/'.iterm-mok1-probe.py').write_text('import os,select,termios,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nos.write(1,b"\\x1b[>4;1m\\x1b[20h")\nprint("READY",flush=True)\ndata=b""\nfirst=True\nwhile True:\n r,_,_=select.select([0],[],[],2.0 if first else .6)\n if not r: break\n first=False\n data+=os.read(0,256)\nos.write(1,b"\\x1b[>4;0m\\x1b[20l")\ntermios.tcsetattr(0,termios.TCSANOW,old)\nopen(".probe-input.bin","wb").write(data)\nprint("keys="+repr(data),flush=True)\n')
        uland,ulandcur=run_landing(upstream,'upstream',project,root,out)
        bland,blandcur=run_landing(blood,'blood',project,root,out)
        udock,udockcur=run_docked(upstream,'upstream',project,root,out)
        bdock,bdockcur=run_docked(blood,'blood',project,root,out)
        ubare,ubarecur=run_bare(upstream,'upstream',project,root,out)
        bbare,bbarecur=run_bare(blood,'blood',project,root,out)
        uproto,uprotocur=run_protocol(upstream,'upstream',project,root,out)
        bproto,bprotocur=run_protocol(blood,'blood',project,root,out)
        upaste,upastecur=run_paste(upstream,'upstream',project,root,out)
        bpaste,bpastecur=run_paste(blood,'blood',project,root,out)
        ufocus,ufocuscur=run_focus_events(upstream,'upstream',project,root,out)
        bfocus,bfocuscur=run_focus_events(blood,'blood',project,root,out)
        umouse,umousecur=run_mouse_events(upstream,'upstream',project,root,out)
        bmouse,bmousecur=run_mouse_events(blood,'blood',project,root,out)
        umousemotion,umousemotioncur=run_mouse_motion_modes(upstream,'upstream',project,root,out)
        bmousemotion,bmousemotioncur=run_mouse_motion_modes(blood,'blood',project,root,out)
        uwheelco,uwheelcocur=run_wheel_coalescing(upstream,'upstream',project,root,out)
        bwheelco,bwheelcocur=run_wheel_coalescing(blood,'blood',project,root,out)
        ueditorkeys,ueditorkeyscur=run_editor_shifted_keys(upstream,'upstream',project,root,out)
        beditorkeys,beditorkeyscur=run_editor_shifted_keys(blood,'blood',project,root,out)
        ukeys,ukeyscur=run_key_events(upstream,'upstream',project,root,out)
        bkeys,bkeyscur=run_key_events(blood,'blood',project,root,out)
        umok,umokcur=run_modify_other_keys(upstream,'upstream',project,root,out)
        bmok,bmokcur=run_modify_other_keys(blood,'blood',project,root,out)
        umok1,umok1cur=run_modify_other_keys_level1(upstream,'upstream',project,root,out)
        bmok1,bmok1cur=run_modify_other_keys_level1(blood,'blood',project,root,out)
        ukittykeys,ukittykeyscur=run_kitty_key_events(upstream,'upstream',project,root,out)
        bkittykeys,bkittykeyscur=run_kitty_key_events(blood,'blood',project,root,out)
        uorder,uordercur=run_input_order(upstream,'upstream',project,root,out)
        border,bordercur=run_input_order(blood,'blood',project,root,out)
        uresize,uresizecur=run_resize(upstream,'upstream',project,root,out)
        bresize,bresizecur=run_resize(blood,'blood',project,root,out)
        uresproto,uresprotocur=run_resize_protocol(upstream,'upstream',project,root,out)
        bresproto,bresprotocur=run_resize_protocol(blood,'blood',project,root,out)
        utitlealt,utitlealtcur=run_title_alt(upstream,'upstream',project,root,out)
        btitlealt,btitlealtcur=run_title_alt(blood,'blood',project,root,out)
        ucolorlinks,ucolorlinkscur=run_color_links(upstream,'upstream',project,root,out)
        bcolorlinks,bcolorlinkscur=run_color_links(blood,'blood',project,root,out)
        uscroll,uscrollcur=run_scrollback_capture(upstream,'upstream',project,root,out)
        bscroll,bscrollcur=run_scrollback_capture(blood,'blood',project,root,out)
        upalette,upalettecur=run_palette(upstream,'upstream',project,root,out)
        bpalette,bpalettecur=run_palette(blood,'blood',project,root,out)
        upalette16,upalette16cur=run_palette(upstream,'upstream',project,root,out,tag='palette16',state_prefix='palette_c16',extra_env='TMUX= TERM=xterm')
        bpalette16,bpalette16cur=run_palette(blood,'blood',project,root,out,tag='palette16',state_prefix='palette_c16',extra_env='TMUX= TERM=xterm')
        upalettetc,upalettetccur=run_palette(upstream,'upstream',project,root,out,tag='palettetc',state_prefix='palette_truecolor',extra_env='TMUX= TERM=xterm-direct')
        bpalettetc,bpalettetccur=run_palette(blood,'blood',project,root,out,tag='palettetc',state_prefix='palette_truecolor',extra_env='TMUX= TERM=xterm-direct')
        ubell,ubellcur=run_bell(upstream,'upstream',project,root,out)
        bbell,bbellcur=run_bell(blood,'blood',project,root,out)
        up={**uland,**udock,**ubare,**uproto,**upaste,**ufocus,**umouse,**umousemotion,**uwheelco,**ueditorkeys,**ukeys,**umok,**umok1,**ukittykeys,**uorder,**uresize,**uresproto,**utitlealt,**ucolorlinks,**uscroll,**upalette,**upalette16,**upalettetc,**ubell};upcur={**ulandcur,**udockcur,**ubarecur,**uprotocur,**upastecur,**ufocuscur,**umousecur,**umousemotioncur,**uwheelcocur,**ueditorkeyscur,**ukeyscur,**umokcur,**umok1cur,**ukittykeyscur,**uordercur,**uresizecur,**uresprotocur,**utitlealtcur,**ucolorlinkscur,**uscrollcur,**upalettecur,**upalette16cur,**upalettetccur,**ubellcur}
        bc={**bland,**bdock,**bbare,**bproto,**bpaste,**bfocus,**bmouse,**bmousemotion,**bwheelco,**beditorkeys,**bkeys,**bmok,**bmok1,**bkittykeys,**border,**bresize,**bresproto,**btitlealt,**bcolorlinks,**bscroll,**bpalette,**bpalette16,**bpalettetc,**bbell};bccur={**blandcur,**bdockcur,**bbarecur,**bprotocur,**bpastecur,**bfocuscur,**bmousecur,**bmousemotioncur,**bwheelcocur,**beditorkeyscur,**bkeyscur,**bmokcur,**bmok1cur,**bkittykeyscur,**bordercur,**bresizecur,**bresprotocur,**btitlealtcur,**bcolorlinkscur,**bscrollcur,**bpalettecur,**bpalette16cur,**bpalettetccur,**bbellcur}
        comparisons=0;geometry={}
        for state in up:
            up_lines=up[state]
            blood_lines=bc[state]
            if state=='landing_ctrlq':
                # The upstream landing wordmark randomly stretches one letterform
                # per process, so rows 2-5 are intrinsically incomparable across
                # two independent binaries.  Terminal closure/persistence evidence
                # is in the rows below the wordmark.
                up_lines=list(up_lines);blood_lines=list(blood_lines)
                for row in (1,2,3,4):
                    up_lines[row]='';blood_lines[row]=''
            if state.startswith('palette_c16_') or state.startswith('palette_truecolor_'):
                # These scenarios isolate embedded-terminal palette behavior in
                # reduced/full color profiles.  The surrounding application chrome
                # has separate broad theme-profile conversion gaps, so compare the
                # terminal panel rows (9-16) rather than masking a mismatch here.
                up_lines=list(up_lines);blood_lines=list(blood_lines)
                for row in range(len(up_lines)):
                    if row < 9 or row > 16:
                        up_lines[row]='';blood_lines[row]=''
            res=compare_sgr_lines(up_lines,blood_lines,canonical=True,normalize_placeholders=True)
            comparisons+=1;geometry[state]=res
            if res['rows'] or res['cells']:
                errors.append(f'{state}: {res["rows"]} rows/{res["cells"]} cells differ')
            if not cursor_match(upcur[state],bccur[state]):
                errors.append(f'{state}: cursor {upcur[state]!r} != {bccur[state]!r}')
        uosc=out/'upstream-color-links.osc8.txt';bosc=out/'blood-color-links.osc8.txt'
        if uosc.exists() and bosc.exists() and uosc.read_bytes()!=bosc.read_bytes():
            errors.append('color_links: OSC8 hyperlink wire payloads differ')
        for state in ['mouse-events','mouse-drag-mode','mouse-any-motion-mode','key-events','modify-other-keys','modify-other-keys-level1','kitty-key-events','input-order','palette-osc104','palette_c16-osc104','palette_truecolor-osc104']:
            uf=out/f'upstream-{state}.input.bin';bf=out/f'blood-{state}.input.bin'
            if uf.exists() and bf.exists() and uf.read_bytes()!=bf.read_bytes():
                errors.append(f'{state}: raw child input bytes differ')
        artifact={
            'suite':'tui_interactive_terminal',
            'passed':not errors,
            'comparisons':comparisons,
            'errors':errors,
            'geometry_results':geometry,
            'upstream_sha':UPSTREAM_SHA,
            'upstream_binary':str(upstream),
            'upstream_binary_sha256':sha(upstream),
            'blood_binary':str(blood),
            'blood_binary_sha256':sha(blood),
            'width':80,'height':24,
            'scope':'Real native Blood PTY plus pure-Blood VT terminal emulator: landing fullscreen terminal, docked running panel, emulator cursor, natural persistence, ctrl+q termination, typed input round-trip through cat, ctrl+f fullscreen toggle, tab focus transfer, and !!! privacy, and bare interactive shell startup/input/exit, and terminal device-attribute protocol replies, and mode-aware bracketed/unbracketed paste, and focus in/out events, and mode-aware mouse click/wheel reporting and upstream 16ms wheel coalescing/opposite-direction reset, and host-enhanced shifted printable editor input, and application-cursor/modifier/function-key encoding including ctrl/alt/shift combinations and host-negotiated modifyOtherKeys level-2 and level-1 shifted/alt/ctrl printable chords, and same-read cross-type key/paste/mouse ordering, and landing-hidden result materialization before the first visible prompt, and docked/fullscreen terminal resize reflow, child OSC titles, and alternate-screen status/rendering/restoration, and Kitty keyboard press/release forwarding, and OSC 4/104 palette mutation/query/reset in 256-color, ANSI16, and truecolor profiles, and terminal bell notice propagation, and long-output scrollback capture preserving visual wrapped rows. ANSI16/truecolor palette states compare embedded-panel rows 9-16 because broad application chrome conversion is a separate open gap. Canonical cell+SGR is terminal-cell evidence, not pixel parity.',
            'known_gaps':['agent-owned terminal tools/handover','terminal clipboard integration','capability-aware host keyboard enhancement fallback outside the tmux fixture','upstream asynchronous OSC4 application ordering within one output batch','byte-identical OSC8 renderer emission (current proof is semantic after canonicalizing redundant close sequences)','bare-shell prompt breadth across shells','fullscreen resize/reflow breadth','SQL persistence/title metadata exactness','mvdan shell AST semantics for noninteractive bang commands','pixel parity','landing wordmark rows masked only in landing_ctrlq because upstream randomly stretches a letterform per process'],
        }
        ARTIFACT.write_text(json.dumps(artifact,indent=2,sort_keys=True)+'\n')
        print(json.dumps({'passed':not errors,'comparisons':comparisons,'errors':errors,'artifact':str(ARTIFACT)}))
        return 0 if not errors else 1
    finally:
        server.shutdown();shutil.rmtree(root,ignore_errors=True)
        if cleanup:shutil.rmtree(out,ignore_errors=True)
if __name__=='__main__':raise SystemExit(main())
