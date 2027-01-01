#!/usr/bin/env python3
"""Paired physical proof for streamed Anthropic tool-input cards and retry reset."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_tool_wire as cw
import coder_anthropic_stream_lifecycle as lifecycle
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import parse_cells

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
ANIM_START = 10
ANIM_END = 25


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def terminal_rows(raw, rows):
    lines = raw.splitlines()
    return [parse_cells(lines[row]) if row < len(lines) else [] for row in rows]


def normalize_tool_input_row(cells):
    out = []
    for index, (ch, style) in enumerate(cells):
        if ANIM_START <= index < ANIM_END:
            out.append(('~', {'animation': True}))
        elif ch.isdigit():
            out.append(('0', style))
        else:
            out.append((ch, style))
    return out


def normalize_digits(cells):
    return [('0' if ch.isdigit() else ch, style) for ch, style in cells]


def plain_row(cells):
    return ''.join(ch for ch, _ in cells).rstrip()


def tool_input_shape(cells):
    text = plain_row(cells)
    return {
        'prefix': text.startswith('   ● View '),
        'animation_chars': len(text) >= ANIM_END and all(ch in '0123456789abcdefABCDEF~!@#$£€%^&*()+=_.' for ch in text[ANIM_START:ANIM_END]),
        'suffix': len(text) > ANIM_END + 2 and text[ANIM_END] == ' ' and text.endswith('s') and any(ch.isdigit() for ch in text[ANIM_END:]),
    }


def spinner_shape(cells):
    text = plain_row(cells)
    return {
        'starts_at_col3': text.startswith('   ') and len(text) > 3 and text[3] != ' ',
        'has_seconds': text.endswith('s') and any(ch.isdigit() for ch in text),
        'nonblank_before_seconds': any(ch not in ' 0123456789s' for ch in text),
    }


def message_start():
    return cw.message_start()


def event(value):
    return cw.event(value)


def wait_absent(session, needle, timeout=3.0):
    started = time.perf_counter()
    deadline = started + timeout
    while time.perf_counter() < deadline:
        if needle not in bp.capture(session):
            return True, time.perf_counter() - started
        time.sleep(0.03)
    return False, time.perf_counter() - started


class ToolInputHandler(BaseHTTPRequestHandler):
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
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.end_headers()
            if not payload.get('tools'):
                self.wfile.write(cw.text_stream('title'))
                return
            if tool_index == 1:
                for raw in [
                    message_start(),
                    event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':'toolu_stream_input','name':'view','input':{}}}),
                    event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'{"file_path":"a'}}),
                ]:
                    self.wfile.write(raw)
                    self.wfile.flush()
                    time.sleep(0.12)
                time.sleep(1.0)
                # Close before content_block_stop/message_stop: upstream resets
                # this unfinished streamed input card before the retry backoff.
                return
            if tool_index == 2:
                pieces = [
                    message_start(),
                    event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':'toolu_stream_input_retry','name':'view','input':{}}}),
                    event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'{"file_path":"a.txt"}'}}),
                    event({'type':'content_block_stop','index':0}),
                    event({'type':'message_delta','delta':{'stop_reason':'tool_use'},'usage':{'output_tokens':5}}),
                    event({'type':'message_stop'}),
                ]
                for raw in pieces:
                    self.wfile.write(raw)
                    self.wfile.flush()
                    time.sleep(0.08)
                return
            self.wfile.write(cw.text_stream('done'))
        except Exception as exc:
            type(self).errors.append(repr(exc))
            try:
                self.send_response(500)
                self.end_headers()
            except Exception:
                pass


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 80, 24, 'toolinput' + side, global_data=root / f'global-{side}')
    with ToolInputHandler.lock:
        start_count = len(ToolInputHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.send(session, 'x')
        time.sleep(0.1)
        bp.send(session, 'Enter')
        pending_seen, pending_wait, _ = bp.wait_text(session, '● View', timeout=2)
        if not pending_seen:
            raise RuntimeError(side + ' streamed tool-input card missing')
        pending_raw = capture_sgr(session, out_dir / f'{side}-pending.sgr.txt')
        reset_seen, reset_wait = wait_absent(session, '● View', timeout=3)
        reset_raw = capture_sgr(session, out_dir / f'{side}-reset.sgr.txt')
        final_seen, final_wait, _ = bp.wait_text(session, 'done', timeout=10)
        time.sleep(0.35)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        with ToolInputHandler.lock:
            payloads = list(ToolInputHandler.payloads[start_count:])
        return {
            'pending_wait_seconds': pending_wait,
            'reset_seen_before_retry_success': reset_seen,
            'reset_wait_seconds': reset_wait,
            'final_seen': final_seen,
            'final_wait_after_reset_seconds': final_wait,
            'pending_rows': terminal_rows(pending_raw, [3,4,5]),
            'reset_rows': terminal_rows(reset_raw, [3,4,5,6]),
            'final_rows': terminal_rows(final_raw, [3,4,5,6,7,8,9,10,11]),
            'pending_plain': pending_raw,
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
            up = normalize_digits(up)
            blood = normalize_digits(blood)
        cmp = compare_rows(up, blood)
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_tool_input_stream.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='tool-input-stream-proof-'))
    out_dir = pathlib.Path('docs/ux/tool-input-stream')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    ToolInputHandler.payloads = []
    ToolInputHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), ToolInputHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        (project / 'a.txt').write_text('alpha\n')
        ToolInputHandler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        ToolInputHandler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    comparisons = {
        'server_errors_empty': not ToolInputHandler.errors,
        'pending_visible_upstream': upstream['pending_wait_seconds'] < 2,
        'pending_visible_blood': blood['pending_wait_seconds'] < 2,
        'reset_before_retry_success_upstream': upstream['reset_seen_before_retry_success'],
        'reset_before_retry_success_blood': blood['reset_seen_before_retry_success'],
        'final_visible_upstream': upstream['final_seen'],
        'final_visible_blood': blood['final_seen'],
        'upstream_backoff_measured': 3.5 <= upstream['final_wait_after_reset_seconds'] <= 8.5,
        'blood_backoff_measured': 3.5 <= blood['final_wait_after_reset_seconds'] <= 8.5,
        'retry_notice_absent_upstream': upstream['retry_notice_absent_during_backoff'],
        'retry_notice_absent_blood': blood['retry_notice_absent_during_backoff'],
        'three_tool_payloads_each': len(upstream['payloads']) == 3 and len(blood['payloads']) == 3,
        'retried_payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 3,
        'pending_tool_shape_upstream': all(all(tool_input_shape(row).values()) for row in upstream['pending_rows'][2:]),
        'pending_tool_shape_blood': all(all(tool_input_shape(row).values()) for row in blood['pending_rows'][2:]),
        'reset_spinner_shape_exact': spinner_shape(upstream['reset_rows'][2]) == spinner_shape(blood['reset_rows'][2]),
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'pending_static_row', upstream['pending_rows'][:2], blood['pending_rows'][:2])
    up_input = normalize_tool_input_row(upstream['pending_rows'][2])
    blood_input = normalize_tool_input_row(blood['pending_rows'][2])
    input_cmp = compare_rows(up_input, blood_input)
    reports['pending_input_row_normalized'] = input_cmp
    comparisons['pending_input_row_normalized_canonical_cell_sgr_exact'] = input_cmp['cells'] == 0
    reset_upstream_exact = upstream['reset_rows'][:2] + upstream['reset_rows'][3:]
    reset_blood_exact = blood['reset_rows'][:2] + blood['reset_rows'][3:]
    compare_exact_rows(comparisons, reports, 'reset_row', reset_upstream_exact, reset_blood_exact)
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'], digit_rows=(8,))
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove fullscreen streamed Anthropic tool-input rendering and reset behavior against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x24 with a deterministic loopback Anthropic SSE server. The first tool-bearing response emits a `view` content_block_start and partial input_json_delta, remains open, then closes without terminal events. Captures cover the in-progress tool-input card, retry backoff after reset, and the completed view/final answer after retry. Transcript rows are compared as canonical terminal cells plus SGR. The 15 scrambled animation cells and elapsed/clock digits are normalized because their phase is nondeterministic; their shape, position, count, and payload sequence are structural gates.',
        'scope_limitations': ['Covers one Anthropic `view` streamed input at 80x24. Parallel streamed tool inputs, partial-input field preview, OpenAI/Responses streamed input callbacks, retry exhaustion, cancellation during input streaming, resize/narrow/light-theme variants, non-view tool-specific streaming renderers, running-tool animation after execution begins, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {k:v for k,v in upstream.items() if k not in ('pending_rows','reset_rows','final_rows','payloads')},
        'blood': {k:v for k,v in blood.items() if k not in ('pending_rows','reset_rows','final_rows','payloads')},
        'upstream_payloads': up_payloads,
        'blood_payloads': blood_payloads,
        'row_canonical': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    path = pathlib.Path('docs/ux/tui-tool-input-stream-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k,v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
