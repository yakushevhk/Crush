import json
import pathlib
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
ARTIFACT = pathlib.Path('docs/ux/terminal-query-drain-proof-2027-01-02.json')
OSC111 = b'\x1b]111\x07'
DA1 = b'\x1b[c'
FLAGS_ON_QUERY = b'\x1b[=29;1u\x1b[?u'
FLAGS_OFF_QUERY = b'\x1b[=1;1u\x1b[?u'


def sha(path):
    import hashlib
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def pane_dead(session):
    out = subprocess.run(['tmux', 'display-message', '-p', '-t', session, '#{pane_dead}'], capture_output=True, text=True)
    return out.returncode == 0 and out.stdout.strip() == '1'


def wait_dead(session, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if pane_dead(session):
            return True
        time.sleep(.05)
    return pane_dead(session)


def stabilize_file(path):
    last = -1
    stable = 0
    for _ in range(24):
        size = path.stat().st_size if path.exists() else 0
        if size == last:
            stable += 1
            if stable >= 2:
                return
        stable = 0
        last = size
        time.sleep(.05)


def send(session, key, delay):
    subprocess.run(['tmux', 'send-keys', '-t', session, key], check=True)
    time.sleep(delay)


def capture_case(binary, side, project, root, case):
    data = root / f'data-{case}-{side}'
    data.mkdir(parents=True, exist_ok=True)
    name = 'qd' + case.replace('-', '')[:10] + side
    session, _pid = bp.launch(binary, side, project, data, 80, 24, name, global_data=root / f'global-{case}-{side}', start_delay=.15)
    subprocess.run(['tmux', 'set-option', '-t', session, 'remain-on-exit', 'on'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cap = root / f'{case}-{side}.raw.bin'
    subprocess.run(['tmux', 'pipe-pane', '-t', session, '-o', f'cat > {cap}'], check=True)
    bp.wait_text(session, 'NORMAL', timeout=5)
    time.sleep(.15)

    if case == 'quick-startup-query':
        send(session, 'C-c', .3)
        send(session, 'C-c', .35)
    elif case == 'long-idle-expired':
        time.sleep(1.3)
        send(session, 'C-c', .3)
        send(session, 'C-c', .35)
    elif case == 'dynamic-query-recent':
        time.sleep(1.15)
        send(session, 'M-m', .18)
        send(session, 'Escape', .08)
        send(session, 'C-c', .22)
        send(session, 'C-c', .3)
    elif case == 'dynamic-query-expired':
        time.sleep(1.15)
        send(session, 'M-m', .18)
        send(session, 'Escape', 1.25)
        send(session, 'C-c', .25)
        send(session, 'C-c', .35)
    else:
        raise ValueError(case)

    exited = wait_dead(session)
    stabilize_file(cap)
    raw = cap.read_bytes() if cap.exists() else b''
    subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    out = pathlib.Path(f'docs/ux/terminal-query-drain-{case}-{side}.raw.bin')
    out.write_bytes(raw)
    close_at = raw.rfind(OSC111)
    drain_da = close_at >= 0 and raw.startswith(DA1, close_at + len(OSC111))
    close_start = raw.rfind(b'\x1b[>4m', 0, close_at if close_at >= 0 else len(raw))
    close_group = raw[close_start:close_at + len(OSC111)] if close_start >= 0 and close_at >= 0 else b''
    return {
        'raw': raw,
        'raw_file': str(out),
        'raw_sha256': sha(out),
        'exited': exited,
        'drain_da': drain_da,
        'close_group_hex': close_group.hex(),
        'flags_on_query_count': raw.count(FLAGS_ON_QUERY),
        'flags_off_query_count': raw.count(FLAGS_OFF_QUERY),
    }


def main():
    upstream = pathlib.Path(sys.argv[1]).resolve()
    blood = pathlib.Path(sys.argv[2]).resolve()
    server = ThreadingHTTPServer(('127.0.0.1', 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix='query-drain-root-'))
    try:
        project = bp.make_project(root, server.server_port)
        cases = [
            ('quick-startup-query', True, 0, 0),
            ('long-idle-expired', False, 0, 0),
            ('dynamic-query-recent', True, 1, 1),
            ('dynamic-query-expired', False, 1, 1),
        ]
        results = []
        errors = []
        for case, want_da, want_on, want_off in cases:
            u = capture_case(upstream, 'upstream', project, root, case)
            b = capture_case(blood, 'blood', project, root, case)
            case_errors = []
            for label, got in [('upstream', u), ('blood', b)]:
                if not got['exited']:
                    case_errors.append(f'{label} did not exit')
                if got['drain_da'] != want_da:
                    case_errors.append(f"{label} drain DA1 presence {got['drain_da']} != expected {want_da}")
                if got['flags_on_query_count'] != want_on or got['flags_off_query_count'] != want_off:
                    case_errors.append(f"{label} dynamic query counts {got['flags_on_query_count']}/{got['flags_off_query_count']} != {want_on}/{want_off}")
            if u['drain_da'] != b['drain_da']:
                case_errors.append('upstream/Blood drain DA1 presence differs')
            if u['close_group_hex'] != b['close_group_hex']:
                case_errors.append('pre-DA close teardown bytes differ')
            results.append({
                'case': case,
                'expected_drain_da': want_da,
                'passed': not case_errors,
                'errors': case_errors,
                'upstream': {k: v for k, v in u.items() if k != 'raw'},
                'blood': {k: v for k, v in b.items() if k != 'raw'},
            })
            errors.extend(f'{case}: {error}' for error in case_errors)
        artifact = {
            'suite': 'tui_terminal_query_drain',
            'passed': not errors,
            'comparisons': len(results),
            'errors': errors,
            'upstream_sha': UPSTREAM_SHA,
            'upstream_binary': str(upstream),
            'upstream_binary_sha256': sha(upstream),
            'blood_binary': str(blood),
            'blood_binary_sha256': sha(blood),
            'results': results,
            'scope': 'Paired raw tmux proof of Bubble Tea conditional terminal-query draining. Quick startup and recent dynamic Kitty keyboard queries keep the final DA1 sentinel; long-idle and expired dynamic-query sessions omit it. The proof compares drain presence, exact pre-DA close teardown bytes, and immediate dynamic keyboard query sequences. It does not claim renderer frame byte identity or non-tmux breadth.',
            'known_gaps': ['the one-second boundary itself is not probed at nanosecond precision', 'non-Linux drain support remains open', 'direct non-tmux terminals and capability fallback breadth remain open', 'renderer frame bytes after CSI H remain open'],
        }
        ARTIFACT.write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
        print(json.dumps({'passed': not errors, 'comparisons': len(results), 'errors': errors, 'artifact': str(ARTIFACT)}))
        return 0 if not errors else 1
    finally:
        server.shutdown()
        shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    raise SystemExit(main())
