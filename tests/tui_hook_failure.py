#!/usr/bin/env python3
"""Paired physical proof for fail-closed hook nonzero-exit and timeout diagnostics, metadata rows, and blocked-tool lifecycle."""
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
    args = {'command': 'python3 hook_probe.py bash', 'description': 'Measure failure hooks'}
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
            body = text_stream('hook failure complete')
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
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'hookfailure{side}', global_data=root / f'global-{side}')
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'hookfailure')
        if not bp.wait_text(session, 'Measure failure hooks', timeout=7)[0]:
            raise RuntimeError(side + ' hook bash card did not start')
        time.sleep(1.3)
        mid_raw = capture_sgr(session, out_dir / f'{side}-mid.sgr.txt')
        time.sleep(0.7)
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


def event_counts(events):
    counts = {}
    for event in events:
        counts[event.get('event')] = counts.get(event.get('event'), 0) + 1
    return counts




def tool_result_texts(payloads):
    texts = []
    for payload in payloads:
        for message in payload.get('messages', []):
            if message.get('role') != 'tool':
                continue
            content = message.get('content', '')
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                texts.append(''.join(part.get('text', '') for part in content if isinstance(part, dict)))
    return texts




def parallel_metrics(events):
    out = {}
    starts = [event.get('start', 0.0) for event in events if event.get('event', '').endswith('-started')]
    if len(starts) >= 2:
        out['pre_spawn_span'] = max(starts) - min(starts)
    for event in events:
        name = event.get('event', 'unknown')
        if 'end' in event:
            out[name + '_duration'] = event.get('end', 0.0) - event.get('start', 0.0)
        else:
            out[name] = 1.0
    return out


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_hook_failure.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='hook-failure-proof-'))
    out_dir = pathlib.Path('docs/ux/hook-failure')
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
def log_event(event, end=None):
    payload = {"event": event, "start": start}
    if end is not None:
        payload["end"] = end
    with open("hook-events.log", "a") as log:
        log.write(json.dumps(payload, separators=(",", ":")) + "\\n")
sys.stdin.read()
log_event(sys.argv[1] + "-started")
if sys.argv[1] == "fail-deny":
    print("failure stderr", file=sys.stderr)
    log_event("fail-deny-finished", time.time())
    sys.exit(7)
if sys.argv[1] == "timeout-deny":
    time.sleep(2.5)
    log_event("timeout-deny-finished", time.time())
    print("timeout finished")
''')
        (project / 'hook_probe.py').chmod(0o755)
        (project / 'crush.json').write_text(json.dumps({
            'providers': {'local': {'type': 'openai-compat', 'base_url': f'http://127.0.0.1:{server.server_port}/v1', 'api_key': 'synthetic', 'models': [{'id': 'synthetic-model'}]}},
            'models': {'large': {'provider': 'local', 'model': 'synthetic-model'}},
            'permissions': {'safe_commands': ['python3 hook_probe.py bash']},
            'hooks': {
                'PreToolUse': [
                    {'name': 'fail-deny', 'matcher': '^bash$', 'command': 'python3 hook_probe.py fail-deny', 'timeout': 10, 'on_error': 'deny'},
                    {'name': 'timeout-deny', 'matcher': '^bash$', 'command': 'python3 hook_probe.py timeout-deny', 'timeout': 1, 'on_error': 'deny'},
                ],
                'PostToolUse': [{'name': 'post-should-not-run', 'matcher': '^bash$', 'command': 'python3 hook_probe.py post', 'timeout': 10}],
            },
        }))
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir, server.server_port, state)
        blood = run_side(blood_bin, 'blood', project, root, out_dir, server.server_port, state)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)

    up_times = parallel_metrics(upstream['events'])
    blood_times = parallel_metrics(blood['events'])
    expected_counts = {'fail-deny-started': 1, 'fail-deny-finished': 1, 'timeout-deny-started': 1}
    comparisons = {
        'mid_tool_visible_upstream': 'Measure failure hooks' in upstream['mid_plain'],
        'mid_tool_visible_blood': 'Measure failure hooks' in blood['mid_plain'],
        'final_complete_upstream': 'hook failure complete' in upstream['final_plain'],
        'final_complete_blood': 'hook failure complete' in blood['final_plain'],
        'hook_counts_upstream': event_counts(upstream['events']) == expected_counts,
        'hook_counts_blood': event_counts(blood['events']) == expected_counts,
        'fail_hook_finished_recorded_upstream': up_times.get('fail-deny-finished_duration', -1.0) >= 0.0,
        'fail_hook_finished_recorded_blood': blood_times.get('fail-deny-finished_duration', -1.0) >= 0.0,
        'timeout_hook_started_recorded_upstream': up_times.get('timeout-deny-started', -1.0) >= 0.0,
        'timeout_hook_started_recorded_blood': blood_times.get('timeout-deny-started', -1.0) >= 0.0,
        'post_not_run_upstream': 'post_duration' not in up_times,
        'post_not_run_blood': 'post_duration' not in blood_times,
        'two_provider_requests_upstream': len(upstream['payloads']) == 2,
        'two_provider_requests_blood': len(blood['payloads']) == 2,
        'bash_not_run_upstream': 'bash_duration' not in up_times,
        'timeout_child_killed_upstream': 'timeout-deny-finished_duration' not in up_times,
        'timeout_child_killed_blood': 'timeout-deny-finished_duration' not in blood_times,
        'bash_not_run_blood': 'bash_duration' not in blood_times,
        'final_failure_rows_visible_upstream': 'Denied' in upstream['final_plain'] and 'hook failed: failure stderr (exit code 7)' in upstream['final_plain'] and 'hook failed: timed out after 1s' in upstream['final_plain'],
        'final_failure_rows_visible_blood': 'Denied' in blood['final_plain'] and 'hook failed: failure stderr (exit code 7)' in blood['final_plain'] and 'hook failed: timed out after 1s' in blood['final_plain'],
        'blocked_tool_has_no_execution_took_upstream': '(took=' not in upstream['final_plain'],
        'blocked_tool_has_no_execution_took_blood': '(took=' not in blood['final_plain'],
        'initial_wire_exact': len(upstream['payloads']) >= 1 and len(blood['payloads']) >= 1 and normalize_payload(upstream['payloads'][0]) == normalize_payload(blood['payloads'][0]),
        'continuation_wire_exact': len(upstream['payloads']) == 2 and len(blood['payloads']) == 2 and normalize_payload(upstream['payloads'][1]) == normalize_payload(blood['payloads'][1]),
        'no_server_errors': not upstream['errors'] and not blood['errors'],
    }
    reports = {}
    for name in ('mid', 'final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove upstream-shaped fail-closed nonzero-exit/timeout diagnostics and typed metadata rendering of matching tool hooks, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 use one deterministic loopback provider. A safe bash command itself exits immediately, while one matching fail-closed PreToolUse hook exits 7 with stderr and a second times out after one second; a PostToolUse hook is configured but must not run because the tool is blocked. Captures compare canonical terminal cells plus SGR state with dynamic placeholders/durations normalized; hook execution, aggregate reason order, blocked-tool provider behavior, and terminal rows are verified exactly where deterministic.',
        'scope_limitations': ['Covers one visible foreground bash call with one failing pre hook, one timing-out pre hook, and an unused post hook at 100x30. It does not cover allow/input rewrite/output rewrite/context behavior, allow-mode hook failure, cancellation/abandon-grace races, nested or hidden hooks, restart persistence, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'hook_metrics': {'upstream': up_times, 'blood': blood_times},
        'hook_events': {'upstream': upstream['events'], 'blood': blood['events']},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-hook-failure-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    shutil.rmtree(root, ignore_errors=True)

    print(json.dumps({'passed': artifact['passed'], 'failed': [key for key, value in comparisons.items() if not value], 'hook_metrics': artifact['hook_metrics']}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
