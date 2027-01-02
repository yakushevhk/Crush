import json
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
ARTIFACT = pathlib.Path('docs/ux/exit-banner-proof-2027-01-02.json')
MESSAGES = [
    '', 'See ya later.', 'You look great.', 'Have a gorgeous time.', 'Get some rest.',
    'Come back soon.', 'You worked handsomely.', 'Time for a snack.', 'Who’s hungry?',
    'That was fun.', 'See you at breakfast?', 'Time for a nap.', 'Who wants some spaghetti?',
    'Take care of yourself.', 'Remember to hydrate.', 'Time for a swim?',
    'You’re quite glamorous, you know.', 'Nice work.', 'You’re a sensation.',
    'Where’s my eyeliner?', 'It’s tea time.',
]
ANSI_RE = re.compile(rb'\x1b\[[0-9;:]*m')
HASH_RE = re.compile(rb'crush -s [0-9a-f]{7}')

def sha(path):
    import hashlib
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def set_exit_banner(project, mode):
    path = project / 'crush.json'
    data = json.loads(path.read_text())
    data.setdefault('options', {}).setdefault('tui', {})['exit_banner'] = mode
    path.write_text(json.dumps(data, indent=2) + '\n')

def wait_generated_title(data, timeout=3.0):
    deadline = time.time() + timeout
    db = data / 'crush.db'
    while time.time() < deadline:
        try:
            con = sqlite3.connect(db)
            row = con.execute('select title from sessions order by created_at desc limit 1').fetchone()
            con.close()
            if row and row[0] == 'synthetic-title':
                return True
        except Exception:
            pass
        time.sleep(.03)
    return False

def pane_dead(session):
    result = subprocess.run(['tmux', 'display-message', '-p', '-t', session, '#{pane_dead}'], capture_output=True, text=True)
    return result.returncode == 0 and result.stdout.strip() == '1'

def tail_after_final_da(raw):
    # The final DA1 request is a conditional drain sentinel. It is present
    # when teardown happens within one second of startup queries and absent in
    # long-lived sessions, so anchor on the preceding OSC 111 background reset
    # and strip the sentinel only when it is actually emitted.
    at = raw.rfind(b'\x1b]111\x07')
    if at < 0:
        return b''
    tail = raw[at + len(b'\x1b]111\x07'):]
    if tail.startswith(b'\x1b[c'):
        tail = tail[len(b'\x1b[c'):]
    return tail

def plain(line):
    return ANSI_RE.sub(b'', line).decode('utf8', 'replace')

def normalize_message_lines(lines):
    out = []
    message = None
    i = 0
    while i < len(lines):
        line = lines[i]
        text = plain(line)
        if 'Thanks for using Crush! ' not in text:
            out.append(HASH_RE.sub(b'crush -s HASH', line))
            i += 1
            continue
        prefix = '   Thanks for using Crush! '
        if not text.startswith(prefix):
            out.append(b'<BAD-MESSAGE-PREFIX>')
            i += 1
            continue
        chunks = [text[len(prefix):].rstrip()]
        j = i + 1
        while j < len(lines):
            continuation = plain(lines[j])
            if not continuation.strip() or '\x1b' in continuation or not continuation.startswith('   '):
                break
            chunks.append(continuation.strip())
            j += 1
        message = ' '.join(part for part in chunks if part)
        out.append(b'<RANDOM-MESSAGE-LINES>')
        i = j
    return out, message

def normalize_tail(tail):
    return normalize_message_lines(tail.split(b'\r\n'))

def normalize_lf(data):
    return normalize_message_lines(data.split(b'\n'))

def capture_case(binary, side, project, root, mode, width, height, prompt, tag, stderr_file=None, extra_env=""):
    case_root = root / f'{tag}-{side}'
    case_root.mkdir(parents=True, exist_ok=True)
    data = case_root / 'data'
    data.mkdir()
    extra = f'2>{stderr_file}' if stderr_file is not None else ''
    session, _pid = bp.launch(binary, side, project, data, width, height, 'exit' + tag + side, global_data=case_root / 'global', extra_args=extra, extra_env=extra_env, start_delay=.12)
    subprocess.run(['tmux', 'set-option', '-t', session, 'remain-on-exit', 'on'], check=True)
    cap = case_root / 'raw.bin'
    subprocess.run(['tmux', 'pipe-pane', '-t', session, '-o', f'cat > {cap}'], check=True)
    bp.wait_text(session, 'NORMAL', timeout=5)
    time.sleep(.18)
    if prompt:
        bp.send(session, 'hello')
        bp.send(session, 'Enter')
        bp.wait_text(session, 'bench-response-hello', timeout=5)
        wait_generated_title(data, timeout=3)
        time.sleep(.8)
    bp.send(session, 'C-c')
    time.sleep(.28)
    bp.send(session, 'C-c')
    deadline = time.time() + 3
    while time.time() < deadline:
        if pane_dead(session):
            break
        time.sleep(.05)
    exited = pane_dead(session)
    # tmux can destroy the pane while pipe-pane is still flushing the last
    # close bytes. Wait for the capture size to stabilize instead of treating
    # a missing final DA1 query as application output.
    last_size = -1
    stable = 0
    for _ in range(20):
        size = cap.stat().st_size if cap.exists() else 0
        if size == last_size:
            stable += 1
            if stable >= 2:
                break
        else:
            stable = 0
        last_size = size
        time.sleep(.05)
    raw = cap.read_bytes() if cap.exists() else b''
    subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    close_at = raw.rfind(b'\x1b]111\x07')
    close_tail = raw[close_at + len(b'\x1b]111\x07'):] if close_at >= 0 else b''
    drain_da = close_tail.startswith(b'\x1b[c')
    return {'raw': raw, 'tail': tail_after_final_da(raw), 'exited': exited, 'drain_da': drain_da, 'data': str(data)}

def compare_case(case, upstream, blood, project, root, mode, width, height, prompt, extra_env=""):
    u = capture_case(upstream, 'upstream', project, root, mode, width, height, prompt, case, extra_env=extra_env)
    b = capture_case(blood, 'blood', project, root, mode, width, height, prompt, case, extra_env=extra_env)
    un, um = normalize_tail(u['tail'])
    bn, bm = normalize_tail(b['tail'])
    errors = []
    if not u['exited']:
        errors.append('upstream did not exit')
    if not b['exited']:
        errors.append('blood did not exit')
    if un != bn:
        errors.append('normalized exit banner bytes differ')
    if u['drain_da'] != b['drain_da']:
        errors.append('conditional final drain DA1 presence differs')
    if mode == 'default':
        if um not in MESSAGES:
            errors.append(f'upstream random message invalid: {um!r}')
        if bm not in MESSAGES:
            errors.append(f'blood random message invalid: {bm!r}')
    else:
        if um is not None or bm is not None:
            errors.append('non-default mode emitted a logo/message line')
    if mode in ('compact', 'none'):
        if u['tail'] or b['tail']:
            if mode == 'none' or not prompt:
                errors.append('compact/no-session or none tail was not empty')
    if prompt and mode != 'none':
        joined = b'\n'.join(un)
        if b'Session  ' not in joined or b'crush -s HASH' not in joined:
            errors.append('normalized session/continue lines missing')
        if b'synthetic-title' not in joined:
            errors.append('synthetic session title missing')
    upath = pathlib.Path(f'docs/ux/exit-banner-{case}-upstream.tail.bin')
    bpath = pathlib.Path(f'docs/ux/exit-banner-{case}-blood.tail.bin')
    upath.write_bytes(u['tail'])
    bpath.write_bytes(b['tail'])
    return {
        'case': case, 'mode': mode, 'width': width, 'height': height, 'prompt': prompt,
        'passed': not errors, 'errors': errors,
        'upstream_tail_len': len(u['tail']), 'blood_tail_len': len(b['tail']),
        'upstream_drain_da': u['drain_da'], 'blood_drain_da': b['drain_da'],
        'upstream_tail_file': str(upath), 'blood_tail_file': str(bpath),
        'upstream_tail_sha256': sha(upath), 'blood_tail_sha256': sha(bpath),
        'normalized_upstream_sha256': __import__('hashlib').sha256(b'\n'.join(un)).hexdigest(),
        'normalized_blood_sha256': __import__('hashlib').sha256(b'\n'.join(bn)).hexdigest(),
        'upstream_message': um, 'blood_message': bm,
        'normalized_lines': len(un),
    }

def compare_redirect_case(case, upstream, blood, project, root):
    results = {}
    for side, binary in [('upstream', upstream), ('blood', blood)]:
        case_root = root / f'{case}-{side}'
        case_root.mkdir(parents=True, exist_ok=True)
        err = case_root / 'stderr.bin'
        capture_case(binary, side, project, root, 'default', 80, 24, True, case, stderr_file=err)
        results[side] = err.read_bytes() if err.exists() else b''
    un, um = normalize_lf(results['upstream'])
    bn, bm = normalize_lf(results['blood'])
    errors = []
    if un != bn:
        errors.append('redirected stderr banner bytes differ')
    if b'\x1b[' in results['upstream'] or b'\x1b[' in results['blood']:
        errors.append('redirected stderr retained ANSI bytes')
    if um not in MESSAGES:
        errors.append(f'upstream redirected random message invalid: {um!r}')
    if bm not in MESSAGES:
        errors.append(f'blood redirected random message invalid: {bm!r}')
    joined = b'\n'.join(un)
    if b'Session  ' not in joined or b'crush -s HASH' not in joined or b'synthetic-title' not in joined:
        errors.append('redirected session/continue/title lines missing')
    upath = pathlib.Path(f'docs/ux/exit-banner-{case}-upstream.stderr.bin')
    bpath = pathlib.Path(f'docs/ux/exit-banner-{case}-blood.stderr.bin')
    upath.write_bytes(results['upstream'])
    bpath.write_bytes(results['blood'])
    return {
        'case': case, 'mode': 'default-redirected-stderr', 'width': 80, 'height': 24, 'prompt': True,
        'passed': not errors, 'errors': errors,
        'upstream_tail_len': len(results['upstream']), 'blood_tail_len': len(results['blood']),
        'upstream_tail_file': str(upath), 'blood_tail_file': str(bpath),
        'upstream_tail_sha256': sha(upath), 'blood_tail_sha256': sha(bpath),
        'normalized_upstream_sha256': __import__('hashlib').sha256(b'\n'.join(un)).hexdigest(),
        'normalized_blood_sha256': __import__('hashlib').sha256(b'\n'.join(bn)).hexdigest(),
        'upstream_message': um, 'blood_message': bm,
        'normalized_lines': len(un),
    }

def main():
    upstream = pathlib.Path(sys.argv[1]).resolve()
    blood = pathlib.Path(sys.argv[2]).resolve()
    server = ThreadingHTTPServer(('127.0.0.1', 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix='exit-banner-root-'))
    try:
        project = bp.make_project(root, server.server_port)
        cases = []
        for width, height in [(80, 24), (100, 30), (120, 30), (160, 40)]:
            cases.append((f'default-empty-{width}x{height}', 'default', width, height, False, ''))
        cases.extend([
            ('default-session-80x24', 'default', 80, 24, True, ''),
            ('compact-session-80x24', 'compact', 80, 24, True, ''),
            ('compact-empty-80x24', 'compact', 80, 24, False, ''),
            ('none-session-80x24', 'none', 80, 24, True, ''),
            ('default-empty-truecolor-80x24', 'default', 80, 24, False, 'COLORTERM=truecolor'),
            ('default-empty-ansi16-80x24', 'default', 80, 24, False, 'TERM=xterm-color TMUX='),
            ('default-empty-nocolor-80x24', 'default', 80, 24, False, 'NO_COLOR=1'),
            ('default-empty-dumb-80x24', 'default', 80, 24, False, 'TERM=dumb TMUX='),
        ])
        results = []
        errors = []
        for case, mode, width, height, prompt, extra_env in cases:
            set_exit_banner(project, mode)
            result = compare_case(case, upstream, blood, project, root, mode, width, height, prompt, extra_env=extra_env)
            results.append(result)
            errors.extend(f"{case}: {error}" for error in result['errors'])
        set_exit_banner(project, 'default')
        redirected = compare_redirect_case('redirect-session-80x24', upstream, blood, project, root)
        results.append(redirected)
        errors.extend(f"redirect-session-80x24: {error}" for error in redirected['errors'])
        artifact = {
            'suite': 'tui_exit_banner', 'passed': not errors, 'comparisons': len(results), 'errors': errors,
            'upstream_sha': UPSTREAM_SHA, 'upstream_binary': str(upstream), 'upstream_binary_sha256': sha(upstream),
            'blood_binary': str(blood), 'blood_binary_sha256': sha(blood), 'results': results,
            'scope': 'Raw tmux post-close output proof for the upstream exit banner. Default mode compares the complete padded compact-logo output byte-exactly after normalizing only the intentionally random parting-message row; session output additionally normalizes only the random seven-character session hash. Compact and none modes validate exact presence/absence. A redirected-stderr case proves the bytes are written to stderr and ANSI styling is stripped when stderr is not a terminal. Conditional final DA1 drain presence is compared for every tmux case before stripping the sentinel from banner bytes. The fixture uses xterm-256color plus truecolor, ANSI16, NO_COLOR, and dumb-terminal variants with deterministic mock-provider title generation.',
            'known_gaps': ['random parting-message selection and random session hash are normalized rather than byte-compared', 'very narrow terminal wrapping edge cases are not proven', 'shell-config validation diagnostic bytes are not physically compared', 'CLICOLOR/TTY_FORCE combination breadth is not proven', 'the exact nanosecond one-second drain boundary is not probed in this banner harness'],
        }
        ARTIFACT.write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
        print(json.dumps({'passed': not errors, 'comparisons': len(results), 'errors': errors, 'artifact': str(ARTIFACT)}))
        return 0 if not errors else 1
    finally:
        server.shutdown()
        shutil.rmtree(root, ignore_errors=True)
if __name__ == '__main__':
    raise SystemExit(main())
