#!/usr/bin/env python3
"""Paired physical proof for fullscreen streamed-text reset across provider retry."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_tool_wire as cw
import coder_anthropic_stream_lifecycle as lifecycle
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import parse_cells, canonical_cell

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def terminal_rows(raw, rows):
    lines = raw.splitlines()
    return [parse_cells(lines[row]) if row < len(lines) else [] for row in rows]


def mask_digits(cells):
    return [('0' if ch.isdigit() else ch, style) for ch, style in cells]


def plain_row(cells):
    return ''.join(ch for ch, _ in cells).rstrip()


def spinner_shape(cells):
    text = plain_row(cells)
    return {
        'has_seconds': text.endswith('s') and any(ch.isdigit() for ch in text),
        'starts_at_col3': text.startswith('   ') and len(text) > 3 and text[3] != ' ',
        'nonblank_before_seconds': any(ch not in ' 0123456789s' for ch in text),
    }


class RetryHandler(BaseHTTPRequestHandler):
    payloads = []
    errors = []
    tool_requests = 0
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get('content-length', '0'))))
            with type(self).lock:
                type(self).payloads.append(payload)
                if payload.get('tools'):
                    type(self).tool_requests += 1
                    tool_index = type(self).tool_requests
                else:
                    tool_index = 0
            if not payload.get('tools'):
                raw = cw.text_stream('title')
                slow = False
            elif tool_index == 1:
                raw = lifecycle.partial_text_stream('he')
                slow = True
            else:
                raw = lifecycle.partial_text_stream('hello', include_stop=True)
                slow = False
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.end_headers()
            if slow:
                for piece in raw.split(b'\n\n'):
                    if piece:
                        self.wfile.write(piece + b'\n\n')
                        self.wfile.flush()
                        time.sleep(0.08)
                time.sleep(0.8)
                # Returning without message_stop closes the incomplete stream.
            else:
                self.wfile.write(raw)
        except Exception as exc:
            type(self).errors.append(repr(exc))
            try:
                self.send_response(500)
                self.end_headers()
            except Exception:
                pass


def wait_absent(session, needle, timeout=3.0):
    started = time.perf_counter()
    deadline = started + timeout
    while time.perf_counter() < deadline:
        if needle not in bp.capture(session):
            return True, time.perf_counter() - started
        time.sleep(0.03)
    return False, time.perf_counter() - started


def run_side(binary, side, project, root, out_dir, port):
    data = root / f'data-{side}'
    data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 80, 24, 'streamretry' + side, global_data=root / f'global-{side}')
    with RetryHandler.lock:
        start_count = len(RetryHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.send(session, 'x')
        time.sleep(0.1)
        bp.send(session, 'Enter')
        partial_seen, partial_wait, _ = bp.wait_text(session, 'he', timeout=2)
        if not partial_seen:
            raise RuntimeError(side + ' partial stream text missing')
        partial_raw = capture_sgr(session, out_dir / f'{side}-partial.sgr.txt')
        reset_seen, reset_wait = wait_absent(session, 'he', timeout=3)
        reset_raw = capture_sgr(session, out_dir / f'{side}-reset.sgr.txt')
        final_seen, final_wait, _ = bp.wait_text(session, 'hello', timeout=9)
        time.sleep(0.35)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        with RetryHandler.lock:
            payloads = list(RetryHandler.payloads[start_count:])
        return {
            'partial_wait_seconds': partial_wait,
            'reset_seen_before_retry_success': reset_seen,
            'reset_wait_seconds': reset_wait,
            'final_seen': final_seen,
            'final_wait_after_reset_seconds': final_wait,
            'partial_rows': terminal_rows(partial_raw, [3,4,5,6,7]),
            'reset_rows': terminal_rows(reset_raw, [3,4,5,6]),
            'final_rows': terminal_rows(final_raw, [3,4,5,6,7]),
            'partial_plain': partial_raw,
            'reset_plain': reset_raw,
            'final_plain': final_raw,
            'retry_notice_absent_during_backoff': 'Retrying' not in reset_raw and 'retrying' not in reset_raw,
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows, digit_rows=()):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        if index in digit_rows:
            up = mask_digits(up)
            blood = mask_digits(blood)
        cmp = compare_rows(up, blood)
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_stream_retry.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='stream-retry-proof-'))
    out_dir = pathlib.Path('docs/ux/stream-retry')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    RetryHandler.payloads = []
    RetryHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), RetryHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        RetryHandler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir, server.server_port)
        RetryHandler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir, server.server_port)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    comparisons = {
        'server_errors_empty': not RetryHandler.errors,
        'partial_visible_upstream': upstream['partial_wait_seconds'] < 2,
        'partial_visible_blood': blood['partial_wait_seconds'] < 2,
        'reset_before_retry_success_upstream': upstream['reset_seen_before_retry_success'],
        'reset_before_retry_success_blood': blood['reset_seen_before_retry_success'],
        'final_visible_upstream': upstream['final_seen'],
        'final_visible_blood': blood['final_seen'],
        'upstream_backoff_measured': 3.5 <= upstream['final_wait_after_reset_seconds'] <= 8.5,
        'blood_backoff_measured': 3.5 <= blood['final_wait_after_reset_seconds'] <= 8.5,
        'retry_notice_absent_upstream': upstream['retry_notice_absent_during_backoff'],
        'retry_notice_absent_blood': blood['retry_notice_absent_during_backoff'],
        'two_retried_tool_payloads_each': len(upstream['payloads']) == 2 and len(blood['payloads']) == 2,
        'retried_payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 2 and up_payloads[0] == up_payloads[1],
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'partial_row', upstream['partial_rows'][:4], blood['partial_rows'][:4])
    reset_upstream_exact = upstream['reset_rows'][:2] + upstream['reset_rows'][3:]
    reset_blood_exact = blood['reset_rows'][:2] + blood['reset_rows'][3:]
    compare_exact_rows(comparisons, reports, 'reset_row', reset_upstream_exact, reset_blood_exact)
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'], digit_rows=(4,))
    comparisons['partial_spinner_shape_exact'] = spinner_shape(upstream['partial_rows'][4]) == spinner_shape(blood['partial_rows'][4])
    comparisons['reset_spinner_shape_exact'] = spinner_shape(upstream['reset_rows'][3]) == spinner_shape(blood['reset_rows'][3])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove fullscreen streamed-text reset behavior across an incomplete Anthropic stream retry against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x24 with a deterministic loopback Anthropic SSE server. The first tool-bearing response streams `he`, remains open briefly, and closes without `message_stop`; the retried response streams `hello` with correct terminal events. Captures are taken while partial text is visible, during the retry backoff after reset, and after completion. Transcript rows are compared as canonical terminal cells plus SGR. Scrambled spinner glyphs/gradient phase, random editor placeholder wording, elapsed/clock digits, and the header project path are explicitly nondeterministic and therefore not part of the equality gate; spinner shape/position and payload sequences are compared.',
        'scope_limitations': ['Covers text-only retry reset at 80x24. Streamed tool-input cards, reasoning blocks, retry exhaustion/error banners, Retry-After-aware notices, cancellation during retry, resize/narrow/light-theme variants, server/ACP retry notification delivery, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {k:v for k,v in upstream.items() if k not in ('partial_rows','reset_rows','final_rows','payloads')},
        'blood': {k:v for k,v in blood.items() if k not in ('partial_rows','reset_rows','final_rows','payloads')},
        'upstream_payloads': up_payloads,
        'blood_payloads': blood_payloads,
        'row_canonical': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    path = pathlib.Path('docs/ux/tui-stream-retry-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k,v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
