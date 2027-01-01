#!/usr/bin/env python3
"""Paired proof for restoring hidden agentic_fetch nested-tool state."""
import hashlib, json, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import capture_sgr
from tui_queue_report_unicode import compare_exact_rows
from tui_session_switch_busy import rewrite_titles, picker_select, terminal_rows, UPSTREAM_SHA
from tui_queue_expanded import plain_terminal
from visual_permission_parity import normalize_dynamic_placeholders


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def text_stream(text):
    items = [
        {"choices": [{"delta": {"role": "assistant", "content": text}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
    ]
    return ''.join('data: ' + json.dumps(item, separators=(',', ':')) + '\n\n' for item in items) + 'data: [DONE]\n\n'


def tool_stream(call_id, name, args):
    items = [
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args, separators=(',', ':'))}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    ]
    return ''.join('data: ' + json.dumps(item, separators=(',', ':')) + '\n\n' for item in items) + 'data: [DONE]\n\n'


def mask_scramble_loader(rows):
    """Mask Crush's deliberately random scramble frame in the transcript timer.

    The upstream anim package seeds glyph birth randomly, so paired sequential
    processes cannot be expected to show the same transient letter inside the
    dot run. The row shape, spacing, colors, and timer digit are still exact.
    """
    masked = []
    for row in rows:
        plain = ''.join(ch for ch, _style in row)
        if re.match(r'^\s{3}[.A-Za-z0-9()*@]+\s+\d+│', plain):
            row = [('.', style) if index < 20 and ch not in (' ', '│') and not ch.isdigit() else (ch, style) for index, (ch, style) in enumerate(row)]
        masked.append(row)
    return masked


def normalize_payload(value, root, side):
    text = json.dumps(value, sort_keys=True, separators=(',', ':'))
    return re.sub(re.escape(str(root / f'data-{side}')) + r'/crush-fetch-[^\"\\]+', '<FETCH_TMP>', text)


def payload_classes(payloads):
    out = {}
    for payload in payloads:
        messages = payload.get('messages', [])
        system = messages[0].get('content', '') if messages else ''
        blob = json.dumps(payload)
        tool_results = [m.get('tool_call_id', '') for m in messages if m.get('role') == 'tool']
        if not payload.get('tools'):
            out.setdefault('title', payload)
        elif 'web content analysis agent' in system:
            out['subagent_final' if tool_results else 'subagent_initial'] = payload
        elif 'agentic-hidden-1' in tool_results:
            out['outer_final'] = payload
        elif 'hiddennested' in blob:
            out.setdefault('outer_initial', payload)
        elif 'streamone' in blob:
            out.setdefault('streamone', payload)
        elif 'streamtwo' in blob:
            out.setdefault('streamtwo', payload)
    return out


def run_side(binary, side, project, root, out_dir, server_port, state):
    state.clear()
    state.update({'errors': [], 'payloads': [], 'gets': []})

    def post(handler, payload):
        state['payloads'].append(payload)
        messages = payload.get('messages', [])
        system = messages[0].get('content', '') if messages else ''
        blob = json.dumps(payload)
        tool_results = [m.get('tool_call_id', '') for m in messages if m.get('role') == 'tool']
        delay = 0.0
        if not payload.get('tools'):
            body = text_stream('synthetic title')
        elif 'web content analysis agent' in system:
            if tool_results:
                body = text_stream('analysis answer\n\n## Sources\n- http://example.test/page')
            else:
                delay = 2.0
                body = tool_stream('webfetch-hidden-1', 'web_fetch', {'url': f'http://127.0.0.1:{server_port}/stall'})
        elif 'agentic-hidden-1' in tool_results:
            body = text_stream('agentic-hidden-complete')
        elif 'hiddennested' in blob:
            body = tool_stream('agentic-hidden-1', 'agentic_fetch', {'url': f'http://127.0.0.1:{server_port}/page', 'prompt': 'analyze synthetic page'})
        elif 'streamone' in blob:
            body = text_stream('stream-token-one')
        elif 'streamtwo' in blob:
            body = text_stream('stream-token-two')
        else:
            body = text_stream('unexpected prompt')
        if delay:
            time.sleep(delay)
        encoded = body.encode()
        handler.send_response(200)
        handler.send_header('content-type', 'text/event-stream')
        handler.send_header('content-length', str(len(encoded)))
        handler.end_headers()
        handler.wfile.write(encoded)

    state['post'] = post
    data = root / f'data-{side}'
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'hiddennest{side}', global_data=root / f'global-{side}')
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'streamone')
        if not bp.wait_token(session, 'stream-token-one', timeout=7)[0]:
            raise RuntimeError(side + ' first prompt did not complete')
        time.sleep(0.35)
        bp.send(session, 'C-n')
        time.sleep(0.4)
        bp.type_prompt(session, 'streamtwo')
        if not bp.wait_token(session, 'stream-token-two', timeout=7)[0]:
            raise RuntimeError(side + ' second prompt did not complete')
        time.sleep(0.45)
        rewrite_titles(data, side)

        picker_select(session, 'alpha session')
        bp.type_prompt(session, 'hiddennested')
        deadline = time.time() + 6
        permission_raw = ''
        while time.time() < deadline:
            permission_raw = capture_sgr(session, out_dir / f'{side}-permission.sgr.txt')
            if 'Permission Required' in permission_raw:
                break
            time.sleep(0.1)
        if 'Permission Required' not in permission_raw:
            raise RuntimeError(side + ' agentic_fetch permission did not open')
        # Permission dialogs deliberately absorb keystrokes during upstream's input grace window.
        time.sleep(1.0)
        bp.send(session, 'Right')
        time.sleep(0.2)
        bp.send(session, 'Enter')
        time.sleep(0.8)
        picker_select(session, 'beta session')
        time.sleep(0.2)
        beta_hidden_raw = capture_sgr(session, out_dir / f'{side}-beta-hidden.sgr.txt')
        time.sleep(1.5)
        picker_select(session, 'alpha session')
        time.sleep(0.2)
        alpha_mid_raw = capture_sgr(session, out_dir / f'{side}-alpha-mid.sgr.txt')
        if not bp.wait_text(session, 'agentic-hidden-complete', timeout=15)[0]:
            raise RuntimeError(side + ' hidden nested turn did not finish')
        time.sleep(0.45)
        alpha_final_raw = capture_sgr(session, out_dir / f'{side}-alpha-final.sgr.txt')
        rows = list(range(3, 30))
        classes = payload_classes(state['payloads'])
        return {
            'permission_rows': terminal_rows(permission_raw, rows),
            'beta_hidden_rows': terminal_rows(beta_hidden_raw, rows),
            'alpha_mid_rows': terminal_rows(alpha_mid_raw, rows),
            'alpha_final_rows': terminal_rows(alpha_final_raw, rows),
            'permission_plain': plain_terminal(permission_raw),
            'beta_hidden_plain': plain_terminal(beta_hidden_raw),
            'alpha_mid_plain': plain_terminal(alpha_mid_raw),
            'alpha_final_plain': plain_terminal(alpha_final_raw),
            'classes': classes,
            'gets': list(state['gets']),
            'errors': list(state['errors']),
        }
    finally:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_session_hidden_agentic_fetch.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='session-hidden-agentic-proof-'))
    out_dir = pathlib.Path('docs/ux/session-hidden-agentic-fetch')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    state = {'errors': [], 'payloads': [], 'gets': [], 'post': None}

    class Handler(BaseHTTPRequestHandler):
        daemon_threads = True
        block_on_close = False
        def log_message(self, fmt, *args):
            return
        def do_GET(self):
            state['gets'].append(self.path)
            body = b'<html><body>Synthetic nested hidden fixture</body></html>'
            if self.path == '/stall':
                time.sleep(5.0)
            self.send_response(200)
            self.send_header('content-type', 'text/html')
            self.send_header('content-length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def do_POST(self):
            try:
                payload = json.loads(self.rfile.read(int(self.headers.get('content-length', '0'))).decode())
                post = state.get('post')
                if post is None:
                    raise RuntimeError('provider POST without active side')
                post(self, payload)
            except Exception as exc:
                state['errors'].append(repr(exc))
                try:
                    self.send_response(500); self.end_headers()
                except Exception:
                    pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = root / 'project'
        project.mkdir()
        (project / 'AGENTS.md').write_text('# Synthetic fixture\n')
        (project / 'crush.json').write_text(json.dumps({
            'providers': {'local': {'type': 'openai-compat', 'base_url': f'http://127.0.0.1:{server.server_port}/v1', 'api_key': 'synthetic', 'models': [{'id': 'synthetic-model'}]}},
            'models': {'large': {'provider': 'local', 'model': 'synthetic-model'}},
        }))
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir, server.server_port, state)
        blood = run_side(blood_bin, 'blood', project, root, out_dir, server.server_port, state)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)

    up_classes = upstream['classes']
    blood_classes = blood['classes']
    payload_equal = {}
    for cls in ('title', 'streamone', 'streamtwo', 'outer_initial', 'subagent_initial', 'subagent_final', 'outer_final'):
        payload_equal[cls] = cls in up_classes and cls in blood_classes and normalize_payload(up_classes[cls], root, 'upstream') == normalize_payload(blood_classes[cls], root, 'blood')
    comparisons = {
        'permission_open_both': 'Permission Required' in upstream['permission_plain'] and 'Permission Required' in blood['permission_plain'],
        'beta_hides_nested_tool_upstream': 'analyze synthetic page' not in upstream['beta_hidden_plain'] and '/stall' not in upstream['beta_hidden_plain'],
        'beta_hides_nested_tool_blood': 'analyze synthetic page' not in blood['beta_hidden_plain'] and '/stall' not in blood['beta_hidden_plain'],
        'mid_restores_parent_upstream': 'analyze synthetic page' in upstream['alpha_mid_plain'],
        'mid_restores_parent_blood': 'analyze synthetic page' in blood['alpha_mid_plain'],
        'mid_restores_nested_upstream': '/stall' in upstream['alpha_mid_plain'],
        'mid_restores_nested_blood': '/stall' in blood['alpha_mid_plain'],
        'mid_nested_running_upstream': any('● Fetch' in line and '/stall' in line for line in upstream['alpha_mid_plain'].splitlines()),
        'mid_nested_running_blood': any('● Fetch' in line and '/stall' in line for line in blood['alpha_mid_plain'].splitlines()),
        'mid_nested_took_upstream': '(took=' in upstream['alpha_mid_plain'],
        'mid_nested_took_blood': '(took=' in blood['alpha_mid_plain'],
        'final_complete_upstream': 'agentic-hidden-complete' in upstream['alpha_final_plain'],
        'final_complete_blood': 'agentic-hidden-complete' in blood['alpha_final_plain'],
        'get_sequence_upstream': upstream['gets'] == ['/page', '/stall'],
        'get_sequence_blood': blood['gets'] == ['/page', '/stall'],
        'no_server_errors': not upstream['errors'] and not blood['errors'],
    }
    for cls, equal in payload_equal.items():
        comparisons[cls + '_wire_exact'] = equal
    upstream['permission_rows'] = mask_scramble_loader(upstream['permission_rows'])
    blood['permission_rows'] = mask_scramble_loader(blood['permission_rows'])
    reports = {}
    for name in ('permission', 'beta_hidden', 'alpha_mid', 'alpha_final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove hidden agentic_fetch nested web_fetch rows and typed execution timing are restored when switching back before the parent turn finishes, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 share one deterministic loopback provider/server. The outer model calls agentic_fetch; after approval alpha is hidden before the delayed web-analysis subagent emits web_fetch. The nested endpoint stalls five seconds, alpha is restored while it is running, and the run proceeds to the outer final. Captures compare canonical terminal cells plus SGR state with dynamic placeholders/durations normalized; the permission capture additionally masks only the documented random transient glyph inside the scramble-loader dot run.',
        'scope_limitations': ['Covers one visible-then-hidden synchronous agentic_fetch parent with one nested web_fetch at 100x30. It does not cover process restart persistence, nested bash live output, agent_dispatch trees, cancellation, resize/themes/narrow widths, multiple nested sessions, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'payload_equal': payload_equal,
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-session-hidden-agentic-fetch-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    shutil.rmtree(root, ignore_errors=True)
    print(json.dumps({'passed': artifact['passed'], 'failed': [key for key, value in comparisons.items() if not value]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
