#!/usr/bin/env python3
"""Paired physical proof that pre/post tool hooks are inside tool timing."""
import hashlib, json, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import capture_sgr
from tui_queue_report_unicode import compare_exact_rows
from tui_session_switch_busy import terminal_rows, UPSTREAM_SHA
from tui_queue_expanded import plain_terminal


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def sse(items):
    return ''.join('data: ' + json.dumps(item, separators=(',', ':')) + '\n\n' for item in items) + 'data: [DONE]\n\n'


def text_stream(text):
    return sse([
        {"choices": [{"delta": {"role": "assistant", "content": text}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
    ])


def tool_stream():
    args = {'command': 'python3 hook_probe.py bash', 'description': 'Measure hook timing'}
    return sse([
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "hook-timing-bash", "type": "function", "function": {"name": "bash", "arguments": json.dumps(args, separators=(',', ':'))}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    ])


def normalize_payload(payload):
    return json.dumps(payload, sort_keys=True, separators=(',', ':'))


def run_side(binary, side, project, root, out_dir, server_port, state):
    state.clear()
    state.update({'errors': [], 'payloads': []})
    probe = project / 'hook-events.log'
    probe.write_text('')

    def post(handler, payload):
        state['payloads'].append(payload)
        tool_results = [m for m in payload.get('messages', []) if m.get('role') == 'tool']
        if not payload.get('tools'):
            body = text_stream('synthetic title')
        elif tool_results:
            body = text_stream('hook timing complete')
        else:
            body = tool_stream()
        encoded = body.encode()
        handler.send_response(200)
        handler.send_header('content-type', 'text/event-stream')
        handler.send_header('content-length', str(len(encoded)))
        handler.end_headers()
        handler.wfile.write(encoded)

    state['post'] = post
    data = root / f'data-{side}'
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'hooktime{side}', global_data=root / f'global-{side}')
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'hooktiming')
        if not bp.wait_text(session, 'Measure hook timing', timeout=7)[0]:
            raise RuntimeError(side + ' hook bash card did not start')
        time.sleep(1.9)
        if not bp.wait_text(session, '(took=2s)', timeout=0.35)[0]:
            raise RuntimeError(side + ' live hook bash duration did not reach 2s')
        mid_raw = capture_sgr(session, out_dir / f'{side}-mid.sgr.txt')
        if not bp.wait_text(session, 'hook timing complete', timeout=12)[0]:
            raise RuntimeError(side + ' hook timing turn did not finish')
        time.sleep(0.45)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        rows = list(range(3, 30))
        tool_payloads = [p for p in state['payloads'] if p.get('tools')]
        events = []
        for line in probe.read_text().splitlines():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        return {
            'mid_rows': terminal_rows(mid_raw, rows),
            'final_rows': terminal_rows(final_raw, rows),
            'mid_plain': plain_terminal(mid_raw),
            'final_plain': plain_terminal(final_raw),
            'payloads': tool_payloads,
            'events': events,
            'errors': list(state['errors']),
        }
    finally:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def hook_shape(events):
    return [event.get('event') for event in events]


def hook_durations(events):
    by_event = {event.get('event'): event for event in events}
    out = {}
    for name in ('pre', 'post'):
        if name in by_event:
            out[name] = by_event[name].get('end', 0.0) - by_event[name].get('start', 0.0)
    if 'pre' in by_event and 'post' in by_event:
        out['pre_to_post'] = by_event['post'].get('end', 0.0) - by_event['pre'].get('start', 0.0)
    return out


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_hook_timing.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='hook-timing-proof-'))
    out_dir = pathlib.Path('docs/ux/hook-timing')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    state = {'errors': [], 'payloads': [], 'post': None}

    class Handler(BaseHTTPRequestHandler):
        daemon_threads = True
        block_on_close = False
        def log_message(self, fmt, *args):
            return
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
        (project / 'hook_probe.py').write_text('''#!/usr/bin/env python3
import json, pathlib, sys, time
sys.stdin.read()
start = time.time()
if sys.argv[1] in ("pre", "post"):
    time.sleep(1.15)
end = time.time()
with open("hook-events.log", "a") as log:
    log.write(json.dumps({"event": sys.argv[1], "start": start, "end": end}, separators=(",", ":")) + "\\n")
''')
        (project / 'hook_probe.py').chmod(0o755)
        (project / 'crush.json').write_text(json.dumps({
            'providers': {'local': {'type': 'openai-compat', 'base_url': f'http://127.0.0.1:{server.server_port}/v1', 'api_key': 'synthetic', 'models': [{'id': 'synthetic-model'}]}},
            'models': {'large': {'provider': 'local', 'model': 'synthetic-model'}},
            'permissions': {'safe_commands': ['python3 hook_probe.py bash']},
            'hooks': {
                'PreToolUse': [{'name': 'pre-sleep', 'matcher': '^bash$', 'command': 'python3 hook_probe.py pre', 'timeout': 10}],
                'PostToolUse': [{'name': 'post-sleep', 'matcher': '^bash$', 'command': 'python3 hook_probe.py post', 'timeout': 10}],
            },
        }))
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir, server.server_port, state)
        blood = run_side(blood_bin, 'blood', project, root, out_dir, server.server_port, state)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)

    up_times = hook_durations(upstream['events'])
    blood_times = hook_durations(blood['events'])
    comparisons = {
        'mid_tool_visible_upstream': 'Measure hook timing' in upstream['mid_plain'],
        'mid_tool_visible_blood': 'Measure hook timing' in blood['mid_plain'],
        'final_complete_upstream': 'hook timing complete' in upstream['final_plain'],
        'final_complete_blood': 'hook timing complete' in blood['final_plain'],
        'hook_order_upstream': hook_shape(upstream['events']) == ['pre', 'bash', 'post'],
        'hook_order_blood': hook_shape(blood['events']) == ['pre', 'bash', 'post'],
        'pre_hook_sleep_upstream': up_times.get('pre', 0.0) >= 1.0,
        'pre_hook_sleep_blood': blood_times.get('pre', 0.0) >= 1.0,
        'post_hook_sleep_upstream': up_times.get('post', 0.0) >= 1.0,
        'post_hook_sleep_blood': blood_times.get('post', 0.0) >= 1.0,
        'hook_window_over_two_seconds_upstream': up_times.get('pre_to_post', 0.0) >= 2.0,
        'hook_window_over_two_seconds_blood': blood_times.get('pre_to_post', 0.0) >= 2.0,
        'final_took_visible_upstream': '(took=' in upstream['final_plain'],
        'final_took_visible_blood': '(took=' in blood['final_plain'],
        'initial_wire_exact': len(upstream['payloads']) >= 2 and len(blood['payloads']) >= 2 and normalize_payload(upstream['payloads'][0]) == normalize_payload(blood['payloads'][0]),
        'continuation_wire_exact': len(upstream['payloads']) >= 2 and len(blood['payloads']) >= 2 and normalize_payload(upstream['payloads'][1]) == normalize_payload(blood['payloads'][1]),
        'no_server_errors': not upstream['errors'] and not blood['errors'],
    }
    reports = {}
    for name in ('mid', 'final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove upstream-shaped inclusion of pre/post tool-hook execution in typed tool timing, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 use one deterministic loopback provider. A safe bash command itself exits immediately, while matching PreToolUse and PostToolUse hooks each sleep about 1.15 seconds and record timestamps. Captures compare canonical terminal cells plus SGR state with dynamic placeholders/durations normalized; hook ordering and sleep windows are verified structurally rather than as equal wall-clock measurements because the paired sides run sequentially.',
        'scope_limitations': ['Covers one visible foreground bash call with one successful pre hook and one successful post hook at 100x30. It does not cover hook deny/halt/input rewrite/output rewrite/context behavior, parallel hook execution, hook timeouts/failures, nested or hidden hooks, cancellation, restart persistence, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'hook_times': {'upstream': up_times, 'blood': blood_times},
        'hook_events': {'upstream': upstream['events'], 'blood': blood['events']},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-hook-timing-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    shutil.rmtree(root, ignore_errors=True)
    print(json.dumps({'passed': artifact['passed'], 'failed': [key for key, value in comparisons.items() if not value], 'hook_times': artifact['hook_times']}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
