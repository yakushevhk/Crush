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
    close_group = b''
    close_at = raw.rfind(EXIT1)
    if close_at >= 0:
        close_da = raw.find(b'\x1b[c', close_at)
        if close_da >= 0:
            close_group = raw[close_at:close_da + 3]
    title = b'\x1b]2;crush ' + (title_display or str(project)).encode() + b'\x07'
    title_at = raw.find(title)
    kitty_query = e2 + len(ENTER2) if e2 >= 0 else -1
    tab_reset = raw.find(b'\x1b[?5W')
    mouse_cell = raw.find(b'\x1b[?1002h')
    mouse_cleanup = raw.find(b'\x1b[?1002l', x2 + len(EXIT2) if x2 >= 0 else 0)
    teardown_group = raw.find(b'\x1b[?1049l\x1b[?25h\x1b[?2004l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b]2;\x07\x1b]111\x07', x2 + len(EXIT2) if x2 >= 0 else 0)
    bottom_at = -1
    bottom_down = None
    if x2 >= 0 and teardown_group >= 0:
        scan = x2 + len(EXIT2)
        while scan + 2 < teardown_group:
            if raw[scan] == 13 and raw[scan + 1:scan + 2] == b'\x1b' and raw[scan + 2:scan + 3] == b'[':
                end = scan + 3
                while end < teardown_group and raw[end:end + 1].isdigit():
                    end += 1
                if end < teardown_group and raw[end:end + 1] == b'B':
                    bottom_at = scan
                    bottom_down = int(raw[scan + 3:end] or b'0')
                    break
            scan += 1
    da_after_group = raw.find(b'\x1b[c', teardown_group + len(b'\x1b[?1049l\x1b[?25h\x1b[?2004l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b]2;\x07\x1b]111\x07') if teardown_group >= 0 else 0)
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
        'bottom_cursor_offset': bottom_at,
        'bottom_cursor_down': bottom_down,
        'bottom_cursor_after_keyboard_before_alt_screen': bottom_at >= 0 and x2 >= 0 and teardown_group >= 0 and x2 < bottom_at < teardown_group,
        'final_da_query_after_background_restore': da_after_group >= 0,
        'no_terminal_query_reply_echo': b'^[[?' not in raw,
        'dialog_all_motion_transition_exact': dialog_transition >= 0,
        'mode_menu_keyboard_flags_on': menu_flags_on >= 0,
        'mode_menu_keyboard_flags_query_on_immediate': menu_flags_on >= 0 and raw.startswith(b'[?u', menu_flags_on + len(b'[=29;1u')),
        'mode_menu_keyboard_flags_off_after': menu_flags_off >= 0,
        'mode_menu_keyboard_flags_query_off_immediate': menu_flags_off >= 0 and raw.startswith(b'[?u', menu_flags_off + len(b'[=1;1u')),
        'close_group_hex': close_group.hex(),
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
        keys = ['exited_cleanly', 'enter_order_exact', 'kitty_query_immediate', 'exit_order_exact', 'restore_after_enter', 'title_exact', 'title_before_enter', 'tab_reset_before_enter', 'mouse_cell_motion_before_enter', 'mouse_cell_motion_cleanup', 'ordered_exit_mode_title_background_group', 'bottom_cursor_after_keyboard_before_alt_screen', 'final_da_query_after_background_restore', 'no_terminal_query_reply_echo', 'dialog_all_motion_transition_exact', 'mode_menu_keyboard_flags_on', 'mode_menu_keyboard_flags_query_on_immediate', 'mode_menu_keyboard_flags_off_after', 'mode_menu_keyboard_flags_query_off_immediate', 'startup_prefix_byte_exact', 'no_extra_startup_modes_before_frame']
        errors = []
        for key in keys:
            if not ur[key]: errors.append(f'upstream missing {key}')
            if not br[key]: errors.append(f'blood missing {key}')
            if not uhr[key]: errors.append(f'upstream home/control title missing {key}')
            if not bhr[key]: errors.append(f'blood home/control title missing {key}')
        bottom_exact = ur['bottom_cursor_down'] == br['bottom_cursor_down'] and uhr['bottom_cursor_down'] == bhr['bottom_cursor_down']
        bottom_home_exact = uhr['bottom_cursor_down'] == bhr['bottom_cursor_down']
        close_group_exact = ur['close_group_hex'] == br['close_group_hex'] and uhr['close_group_hex'] == bhr['close_group_hex'] and bool(ur['close_group_hex']) and bool(br['close_group_hex'])
        if ur['close_group_hex'] != br['close_group_hex']:
            errors.append('close teardown byte group differs')
        if uhr['close_group_hex'] != bhr['close_group_hex']:
            errors.append('home/control close teardown byte group differs')
        if ur['bottom_cursor_down'] != br['bottom_cursor_down']:
            errors.append(f"bottom cursor travel upstream {ur['bottom_cursor_down']} != blood {br['bottom_cursor_down']}")
        if uhr['bottom_cursor_down'] != bhr['bottom_cursor_down']:
            errors.append(f"home/control bottom cursor travel upstream {uhr['bottom_cursor_down']} != blood {bhr['bottom_cursor_down']}")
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
            'close_group_exact': close_group_exact,
            'bottom_cursor_down_exact': bottom_exact,
            'bottom_cursor_down_home_exact': bottom_home_exact,
            'results': {'upstream': ur, 'blood': br, 'upstream_home_control': uhr, 'blood_home_control': bhr},
            'scope': 'Raw tmux pipe-pane proof that host startup reaches the same effective upstream keyboard/mouse/title lifecycle: modifyOtherKeys level 2 plus Kitty disambiguation immediately followed by the Kitty flags query, exact project window title before keyboard enablement including home contraction and control-character stripping, tab reset, initial cell-motion mouse mode, exact quit-dialog all-motion transition, exact mode-menu Kitty keyboard flag updates each immediately followed by the Kitty flags query, and clean restoration as CSI >4m then CSI <1u on double-Ctrl-C exit. It also validates keyboard-restoration then bottom-cursor then alternate-screen teardown ordering, the final DA1 drain query after background restoration, the exact close teardown byte group, and absence of terminal query reply echo on the Linux tmux fixture. This validates exact negotiation/restoration bytes, effective mouse/title ordering, and byte-exact control-plane startup through DEC2026/DEC2027/DA1/modifyOtherKeys/focus/XTVERSION/window-pixel/Kitty-capability prequeries, alternate-screen entry, input modes, cursor color/shape, background color, and OSC7501 idle status. Renderer frame diffing after the startup prefix is not byte-identical.',
            'known_gaps': ['non-Linux final-query drain raw/no-flush handoff', 'upstream prequery/frame interleaving is scheduler-dependent even though the captured control-plane prefix can be byte-identical', 'capability-aware fallback outside the tmux fixture', 'renderer frame byte shape after CSI H', 'direct non-tmux terminal breadth'],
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
