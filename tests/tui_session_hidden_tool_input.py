#!/usr/bin/env python3
"""Paired physical proof for restoring hidden streamed Anthropic tool input."""
import hashlib, json, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_tool_wire as cw
import coder_anthropic_stream_lifecycle as lifecycle
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import blank_dynamic_placeholders
from tui_session_switch_busy import rewrite_titles, picker_select, terminal_rows, UPSTREAM_SHA
from tui_queue_expanded import plain_terminal


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def normalize_digits(cells):
    return [('0' if ch.isdigit() else ch, style) for ch, style in cells]


def plain_row(cells):
    return ''.join(ch for ch, _ in cells).rstrip()


def normalize_tool_input_row(cells):
    out = []
    for index, (ch, style) in enumerate(cells):
        if 10 <= index < 25:
            out.append(('~', {'animation': True}))
        elif ch.isdigit():
            out.append(('0', style))
        else:
            out.append((ch, style))
    return out


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        up_plain = plain_row(up)
        if '● View ' in up_plain:
            up = normalize_tool_input_row(up)
            blood = normalize_tool_input_row(blood)
        elif re.match(r'^   \S{15} \d+s$', up_plain):
            up = normalize_digits(up)
            blood = normalize_digits(blood)
        cmp = compare_rows(blank_dynamic_placeholders(up), blank_dynamic_placeholders(blood))
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def latest_user_text(payload):
    for message in reversed(payload.get('messages', [])):
        if message.get('role') != 'user':
            continue
        content = message.get('content')
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            texts = [block.get('text', '') for block in content if isinstance(block, dict) and block.get('type') == 'text' and not block.get('text', '').startswith('<system_reminder>')]
            if texts:
                return texts[-1]
    return ''


def has_tool_result(payload):
    encoded = json.dumps(payload)
    return 'toolu_hidden_input' in encoded and 'tool_result' in encoded


class HiddenInputHandler(BaseHTTPRequestHandler):
    payloads = []
    errors = []
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get('content-length', '0'))))
            with type(self).lock:
                type(self).payloads.append(payload)
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.end_headers()
            if not payload.get('tools'):
                self.wfile.write(cw.text_stream('title'))
                return
            if has_tool_result(payload):
                self.wfile.write(cw.text_stream('hidden-input-final'))
                return
            prompt = latest_user_text(payload)
            if prompt == 'initone':
                self.wfile.write(cw.text_stream('init-one-complete'))
                return
            if prompt == 'inittwo':
                self.wfile.write(cw.text_stream('init-two-complete'))
                return
            if prompt == 'x':
                time.sleep(3.0)
                pieces = [
                    cw.message_start(),
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':'toolu_hidden_input','name':'view','input':{}}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'{"file_path":"a'}}),
                ]
                for raw in pieces:
                    self.wfile.write(raw)
                    self.wfile.flush()
                    time.sleep(0.08)
                time.sleep(8.0)
                pieces = [
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'.txt"}'}}),
                    cw.event({'type':'content_block_stop','index':0}),
                    cw.event({'type':'message_delta','delta':{'stop_reason':'tool_use'},'usage':{'output_tokens':5}}),
                    cw.event({'type':'message_stop'}),
                ]
                for raw in pieces:
                    self.wfile.write(raw)
                    self.wfile.flush()
                    time.sleep(0.06)
                return
            self.wfile.write(cw.text_stream('unexpected-prompt'))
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
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'hiddeninput{side}', global_data=root / f'global-{side}')
    with HiddenInputHandler.lock:
        start_count = len(HiddenInputHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'initone')
        if not bp.wait_text(session, 'init-one-complete', timeout=7)[0]:
            raise RuntimeError(side + ' first prompt did not complete')
        time.sleep(0.3)
        bp.send(session, 'C-n')
        time.sleep(0.35)
        bp.type_prompt(session, 'inittwo')
        if not bp.wait_text(session, 'init-two-complete', timeout=7)[0]:
            raise RuntimeError(side + ' second prompt did not complete')
        time.sleep(0.45)
        rewrite_titles(data, side)

        picker_select(session, 'alpha session')
        bp.type_prompt(session, 'x')
        picker_select(session, 'beta session')
        time.sleep(1.0)
        beta_hidden_raw = capture_sgr(session, out_dir / f'{side}-beta-hidden.sgr.txt')
        picker_select(session, 'alpha session')
        time.sleep(0.25)
        alpha_input_raw = capture_sgr(session, out_dir / f'{side}-alpha-input.sgr.txt')
        if not bp.wait_text(session, 'hidden-input-final', timeout=12)[0]:
            raise RuntimeError(side + ' hidden input turn did not finish')
        time.sleep(0.45)
        alpha_final_raw = capture_sgr(session, out_dir / f'{side}-alpha-final.sgr.txt')
        with HiddenInputHandler.lock:
            payloads = list(HiddenInputHandler.payloads[start_count:])
        rows = list(range(3, 30))
        return {
            'beta_hidden_rows': terminal_rows(beta_hidden_raw, rows),
            'alpha_input_rows': terminal_rows(alpha_input_raw, rows),
            'alpha_final_rows': terminal_rows(alpha_final_raw, rows),
            'beta_hidden_plain': plain_terminal(beta_hidden_raw),
            'alpha_input_plain': plain_terminal(alpha_input_raw),
            'alpha_final_plain': plain_terminal(alpha_final_raw),
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_session_hidden_tool_input.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='session-hidden-input-proof-'))
    out_dir = pathlib.Path('docs/ux/session-hidden-tool-input')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    HiddenInputHandler.payloads = []
    HiddenInputHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), HiddenInputHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    comparisons = {
        'server_errors_empty': not HiddenInputHandler.errors,
        'beta_hides_input_card_upstream': '● View' not in upstream['beta_hidden_plain'],
        'beta_hides_input_card_blood': '● View' not in blood['beta_hidden_plain'],
        'restored_input_card_upstream': '● View' in upstream['alpha_input_plain'],
        'restored_input_card_blood': '● View' in blood['alpha_input_plain'],
        'restored_input_timer_upstream': re.search(r'^   ● View \S{15} \d+s$', upstream['alpha_input_plain'], re.M) is not None,
        'restored_input_timer_blood': re.search(r'^   ● View \S{15} \d+s$', blood['alpha_input_plain'], re.M) is not None,
        'final_completed_upstream': 'hidden-input-final' in upstream['alpha_final_plain'],
        'final_completed_blood': 'hidden-input-final' in blood['alpha_final_plain'],
        'payload_shapes_exact': [p.get('messages', [])[-1].get('role') for p in up_payloads] == [p.get('messages', [])[-1].get('role') for p in blood_payloads] and len(up_payloads) == len(blood_payloads),
    }
    reports = {}
    for name in ('beta_hidden', 'alpha_input', 'alpha_final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove restoration of an Anthropic streamed tool-input card that starts and remains incomplete while its session is hidden, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 with a deterministic loopback Anthropic SSE server. The server delays content_block_start until after alpha switches to beta, emits one partial input_json_delta, holds the stream open during the return to alpha, then completes the view input and final answer. Captures compare canonical terminal cells plus SGR state; animation placeholders and elapsed digits are normalized because their phase is nondeterministic.',
        'scope_limitations': ['Covers one Anthropic view tool input in one hidden session at 100x30. Parallel streamed inputs, OpenAI/Responses input callbacks, partial-input field preview, cancellation/retry during hidden input streaming, process restart recovery, multiple hidden sessions, repeated focus switching, narrow widths/themes, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream_payloads': up_payloads,
        'blood_payloads': blood_payloads,
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-session-hidden-tool-input-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
