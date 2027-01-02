import json
import pathlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
ARTIFACT = pathlib.Path('docs/ux/keyboard-mode-proof-2027-01-02.json')
ENTER1 = b'\x1b[>4;2m'
ENTER2 = b'\x1b[>1u'
EXIT1 = b'\x1b[>4m'
EXIT2 = b'\x1b[<1u'

def sha(path):
    import hashlib
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def capture_side(binary, side, project, root, tag=""):
    data = root / f'data-{side}'
    data.mkdir(exist_ok=True)
    session, _pid = bp.launch(binary, side, project, data, 80, 24, 'kbmode' + side, global_data=root / f'global-{side}', start_delay=.15)
    cap = root / f'{side}.raw.bin'
    subprocess.run(['tmux', 'pipe-pane', '-t', session, '-o', f'cat > {cap}'], check=True)
    bp.wait_text(session, 'NORMAL', timeout=5)
    time.sleep(.25)
    subprocess.run(['tmux', 'send-keys', '-t', session, 'M-m'])
    time.sleep(.35)
    subprocess.run(['tmux', 'send-keys', '-t', session, 'Escape'])
    time.sleep(.35)
    subprocess.run(['tmux', 'send-keys', '-t', session, 'C-c'])
    time.sleep(.35)
    subprocess.run(['tmux', 'send-keys', '-t', session, 'C-c'])
    time.sleep(1.0)
    exited = subprocess.run(['tmux', 'has-session', '-t', session], capture_output=True).returncode != 0
    if not exited:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    raw = cap.read_bytes() if cap.exists() else b''
    pathlib.Path(f'docs/ux/keyboard-mode-{side}{tag}.raw.bin').write_bytes(raw)
    return {'raw': raw, 'exited': exited}

def side_result(raw, exited, project, title_display=None):
    e1 = raw.find(ENTER1)
    e2 = raw.find(ENTER2)
    x1 = raw.find(EXIT1, e2 + len(ENTER2) if e2 >= 0 else 0)
    x2 = raw.find(EXIT2, x1 + len(EXIT1) if x1 >= 0 else 0)
    title = b'\x1b]2;crush ' + (title_display or str(project)).encode() + b'\x07'
    title_at = raw.find(title)
    kitty_query = e2 + len(ENTER2) if e2 >= 0 else -1
    tab_reset = raw.find(b'\x1b[?5W')
    mouse_cell = raw.find(b'\x1b[?1002h')
    mouse_cleanup = raw.find(b'\x1b[?1002l', x2 + len(EXIT2) if x2 >= 0 else 0)
    teardown_group = raw.find(b'\x1b[?1049l\x1b[?25h\x1b[?2004l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b]2;\x07\x1b]111\x07', x2 + len(EXIT2) if x2 >= 0 else 0)
    dialog_transition = raw.find(b'\x1b[?1002l\x1b[?1003h\x1b[?1006h', mouse_cell + len(b'\x1b[?1002h') if mouse_cell >= 0 else 0)
    menu_flags_on = raw.find(b'\x1b[=29;1u', kitty_query + len(b'\x1b[?u') if kitty_query >= 0 else 0)
    menu_flags_off = raw.find(b'\x1b[=1;1u', menu_flags_on + len(b'\x1b[=29;1u') if menu_flags_on >= 0 else 0)
    return {
        'exited_cleanly': exited,
        'enter_modify_other_keys_offset': e1,
        'enter_kitty_offset': e2,
        'exit_modify_other_keys_offset': x1,
        'exit_kitty_offset': x2,
        'enter_order_exact': e1 >= 0 and e2 == e1 + len(ENTER1),
        'kitty_query_immediate': kitty_query >= 0 and raw.startswith(b'\x1b[?u', kitty_query),
        'exit_order_exact': x1 >= 0 and x2 == x1 + len(EXIT1),
        'restore_after_enter': x1 > e1,
        'title_exact': title_at >= 0,
        'title_before_enter': title_at >= 0 and e1 >= 0 and title_at < e1,
        'tab_reset_before_enter': tab_reset >= 0 and e1 >= 0 and tab_reset < e1,
        'mouse_cell_motion_before_enter': mouse_cell >= 0 and e1 >= 0 and mouse_cell < e1,
        'mouse_cell_motion_cleanup': mouse_cleanup >= 0,
        'ordered_exit_mode_title_background_group': teardown_group >= 0,
        'no_terminal_query_reply_echo': b'^[[?' not in raw,
        'dialog_all_motion_transition_exact': dialog_transition >= 0,
        'mode_menu_keyboard_flags_on': menu_flags_on >= 0,
        'mode_menu_keyboard_flags_off_after': menu_flags_off >= 0,
    }

def main():
    upstream = pathlib.Path(sys.argv[1]).resolve()
    blood = pathlib.Path(sys.argv[2]).resolve()
    server = ThreadingHTTPServer(('127.0.0.1', 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix='kbmode-root-'))
    try:
        project = bp.make_project(root, server.server_port)
        u = capture_side(upstream, 'upstream', project, root)
        b = capture_side(blood, 'blood', project, root)
        ur = side_result(u['raw'], u['exited'], project)
        br = side_result(b['raw'], b['exited'], project)
        def startup_prefix(raw):
            status_end = raw.find(b']7501;state=idle:app=crush')
            first_frame_home = raw.find(b'[H', status_end + len(b']7501;state=idle:app=crush') if status_end >= 0 else 0)
            if status_end < 0 or first_frame_home < 0:
                return None
            return raw[:first_frame_home + len(b'[H')]
        uprefix = startup_prefix(u['raw'])
        bprefix = startup_prefix(b['raw'])
        startup_prefix_exact = uprefix is not None and uprefix == bprefix
        forbidden_before_frame = [b']11;?', b'[?25l', b'[?1004h', b'[?2048h', b'[?1003h']
        def clean_startup_modes(raw):
            prefix = startup_prefix(raw) or raw[:512]
            return not any(x in prefix for x in forbidden_before_frame)
        ur['startup_prefix_byte_exact'] = startup_prefix_exact
        br['startup_prefix_byte_exact'] = startup_prefix_exact
        ur['no_extra_startup_modes_before_frame'] = clean_startup_modes(u['raw'])
        br['no_extra_startup_modes_before_frame'] = clean_startup_modes(b['raw'])
        home_root = pathlib.Path.home() / f'crush-kbmode-title-{os.getpid()}'
        shutil.rmtree(home_root, ignore_errors=True)
        home_project = home_root / 'proj\x1bXect'
        shutil.copytree(project, home_project)
        uh = capture_side(upstream, 'upstream', home_project, home_root, tag='-home')
        bh = capture_side(blood, 'blood', home_project, home_root, tag='-home')
        home_display = '~/' + home_root.name + '/projXect'
        uhr = side_result(uh['raw'], uh['exited'], home_project, title_display=home_display)
        bhr = side_result(bh['raw'], bh['exited'], home_project, title_display=home_display)
        uhprefix = startup_prefix(uh['raw'])
        bhprefix = startup_prefix(bh['raw'])
        home_startup_prefix_exact = uhprefix is not None and uhprefix == bhprefix
        uhr['startup_prefix_byte_exact'] = home_startup_prefix_exact
        bhr['startup_prefix_byte_exact'] = home_startup_prefix_exact
        uhr['no_extra_startup_modes_before_frame'] = clean_startup_modes(uh['raw'])
        bhr['no_extra_startup_modes_before_frame'] = clean_startup_modes(bh['raw'])
        keys = ['exited_cleanly', 'enter_order_exact', 'kitty_query_immediate', 'exit_order_exact', 'restore_after_enter', 'title_exact', 'title_before_enter', 'tab_reset_before_enter', 'mouse_cell_motion_before_enter', 'mouse_cell_motion_cleanup', 'ordered_exit_mode_title_background_group', 'no_terminal_query_reply_echo', 'dialog_all_motion_transition_exact', 'mode_menu_keyboard_flags_on', 'mode_menu_keyboard_flags_off_after', 'startup_prefix_byte_exact', 'no_extra_startup_modes_before_frame']
        errors = []
        for key in keys:
            if not ur[key]: errors.append(f'upstream missing {key}')
            if not br[key]: errors.append(f'blood missing {key}')
            if not uhr[key]: errors.append(f'upstream home/control title missing {key}')
            if not bhr[key]: errors.append(f'blood home/control title missing {key}')
        artifact = {
            'suite': 'tui_keyboard_modes',
            'passed': not errors,
            'comparisons': 4,
            'errors': errors,
            'upstream_sha': UPSTREAM_SHA,
            'upstream_binary': str(upstream),
            'upstream_binary_sha256': sha(upstream),
            'blood_binary': str(blood),
            'blood_binary_sha256': sha(blood),
            'results': {'upstream': ur, 'blood': br, 'upstream_home_control': uhr, 'blood_home_control': bhr},
            'scope': 'Raw tmux pipe-pane proof that host startup reaches the same effective upstream keyboard/mouse/title lifecycle: modifyOtherKeys level 2 plus Kitty disambiguation immediately followed by the Kitty flags query, exact project window title before keyboard enablement including home contraction and control-character stripping, tab reset, initial cell-motion mouse mode, exact quit-dialog all-motion transition, exact mode-menu Kitty keyboard flag updates, and clean restoration as CSI >4m then CSI <1u on double-Ctrl-C exit. It also validates the ordered alternate-screen/cursor/paste/mouse/title/background teardown group and absence of terminal query reply echo, while the bottom-cursor movement and final DA1 drain remain explicit gaps. This validates exact negotiation/restoration bytes, effective mouse/title ordering, and byte-exact control-plane startup through DEC2026/DEC2027/DA1/modifyOtherKeys/focus/XTVERSION/window-pixel/Kitty-capability prequeries, alternate-screen entry, input modes, cursor color/shape, background color, and OSC7501 idle status. Renderer frame diffing after the startup prefix is not byte-identical.',
            'known_gaps': ['final DA1 drain query is intentionally not emitted because the runtime restores cooked mode before a bounded drain can consume its reply', 'cursor movement to the bottom of the screen before alternate-screen exit', 'upstream prequery/frame interleaving is scheduler-dependent even though the captured control-plane prefix can be byte-identical', 'capability-aware fallback outside the tmux fixture', 'renderer frame byte shape after CSI H', 'direct non-tmux terminal breadth'],
        }
        ARTIFACT.write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
        print(json.dumps({'passed': not errors, 'comparisons': 4, 'errors': errors, 'artifact': str(ARTIFACT)}))
        return 0 if not errors else 1
    finally:
        server.shutdown()
        shutil.rmtree(root, ignore_errors=True)
        for stale in pathlib.Path.home().glob(f'crush-kbmode-title-{os.getpid()}'):
            shutil.rmtree(stale, ignore_errors=True)

if __name__ == '__main__':
    raise SystemExit(main())
