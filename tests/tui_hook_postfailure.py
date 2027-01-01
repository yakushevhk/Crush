#!/usr/bin/env python3
"""Paired physical proof for upstream PostToolUseFailure payload and feedback lifecycle."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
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
    args = {'command': '', 'description': 'Fail tool'}
    return sse([
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "hook-postfailure-bash", "type": "function", "function": {"name": "bash", "arguments": json.dumps(args, separators=(',', ':'))}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    ])


def normalize_payload(payload):
    return json.dumps(payload, sort_keys=True, separators=(',', ':'))


def run_side(binary, side, project, root, out_dir, state):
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
            body = text_stream('post failure complete')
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
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'hookpostfail{side}', global_data=root / f'global-{side}')
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'hookpostfailure')
        if not bp.wait_text(session, 'Fail tool', timeout=7)[0]:
            raise RuntimeError(side + ' failing bash card did not start')
        time.sleep(0.8)
        mid_raw = capture_sgr(session, out_dir / f'{side}-mid.sgr.txt')
        if not bp.wait_text(session, 'post failure complete', timeout=10)[0]:
            raise RuntimeError(side + ' post-failure turn did not finish')
        time.sleep(0.45)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        rows = list(range(3, 30))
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
            'payloads': [p for p in state['payloads'] if p.get('tools')],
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


def normalized_hook_payloads(events):
    payloads = []
    for event in events:
        if event.get('event') != 'hook-postfailure':
            continue
        payload = dict(event.get('payload', {}))
        payload['session_id'] = '<session>'
        payloads.append(payload)
    return payloads


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_hook_postfailure.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='hook-postfailure-proof-'))
    out_dir = pathlib.Path('docs/ux/hook-postfailure')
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
import json, os, pathlib, sys
log_path = pathlib.Path(__file__).resolve().parent / "hook-events.log"
def log_event(payload):
    with open(log_path, "a") as log:
        log.write(json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\\n")
mode = sys.argv[1]
if mode == "bashfail":
    log_event({"event":"bashfail"})
    print("failure stdout")
    print("failure stderr", file=sys.stderr)
    sys.exit(3)
payload = json.load(sys.stdin)
log_event({
    "event": "hook-" + mode,
    "payload": payload,
    "env_event": os.environ.get("CRUSH_EVENT", ""),
    "env_tool": os.environ.get("CRUSH_TOOL_NAME", ""),
    "env_command": os.environ.get("CRUSH_TOOL_INPUT_COMMAND", ""),
})
if mode == "postfailure":
    print(json.dumps({"context":"seen failure"}, separators=(",", ":")))
''')
        (project / 'hook_probe.py').chmod(0o755)
        (project / 'crush.json').write_text(json.dumps({
            'providers': {'local': {'type': 'openai-compat', 'base_url': f'http://127.0.0.1:{server.server_port}/v1', 'api_key': 'synthetic', 'models': [{'id': 'synthetic-model'}]}},
            'models': {'large': {'provider': 'local', 'model': 'synthetic-model'}},
            'permissions': {'safe_commands': []},
            'hooks': {
                'PostToolUse': [{'name': 'post-success-should-not-run', 'matcher': '^bash$', 'command': 'python3 hook_probe.py postsuccess', 'timeout': 10}],
                'PostToolUseFailure': [{'name': 'post-failure', 'matcher': '^bash$', 'command': 'python3 hook_probe.py postfailure', 'timeout': 10}],
            },
        }))
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir, state)
        blood = run_side(blood_bin, 'blood', project, root, out_dir, state)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)

    expected_counts = {'hook-postfailure': 1}
    upstream_hook_payloads = normalized_hook_payloads(upstream['events'])
    blood_hook_payloads = normalized_hook_payloads(blood['events'])
    upstream_env = next((event for event in upstream['events'] if event.get('event') == 'hook-postfailure'), {})
    blood_env = next((event for event in blood['events'] if event.get('event') == 'hook-postfailure'), {})
    comparisons = {
        'mid_tool_visible_upstream': 'Fail tool' in upstream['mid_plain'],
        'mid_tool_visible_blood': 'Fail tool' in blood['mid_plain'],
        'final_complete_upstream': 'post failure complete' in upstream['final_plain'],
        'final_complete_blood': 'post failure complete' in blood['final_plain'],
        'hook_counts_upstream': event_counts(upstream['events']) == expected_counts,
        'hook_counts_blood': event_counts(blood['events']) == expected_counts,
        'success_hook_not_run_upstream': not any(event.get('event') == 'hook-postsuccess' for event in upstream['events']),
        'success_hook_not_run_blood': not any(event.get('event') == 'hook-postsuccess' for event in blood['events']),
        'failure_payload_exact': len(upstream_hook_payloads) == 1 and upstream_hook_payloads == blood_hook_payloads,
        'failure_event_name_upstream': bool(upstream_hook_payloads) and upstream_hook_payloads[0].get('event') == 'PostToolUseFailure' and upstream_hook_payloads[0].get('hook_event_name') == 'PostToolUseFailure',
        'failure_event_name_blood': bool(blood_hook_payloads) and blood_hook_payloads[0].get('event') == 'PostToolUseFailure' and blood_hook_payloads[0].get('hook_event_name') == 'PostToolUseFailure',
        'failure_omits_tool_response_upstream': bool(upstream_hook_payloads) and 'tool_response' not in upstream_hook_payloads[0],
        'failure_omits_tool_response_blood': bool(blood_hook_payloads) and 'tool_response' not in blood_hook_payloads[0],
        'failure_error_present_upstream': bool(upstream_hook_payloads) and bool(upstream_hook_payloads[0].get('error')),
        'failure_error_present_blood': bool(blood_hook_payloads) and bool(blood_hook_payloads[0].get('error')),
        'failure_tool_input_exact_upstream': bool(upstream_hook_payloads) and upstream_hook_payloads[0].get('tool_input', {}).get('command') == '',
        'failure_tool_input_exact_blood': bool(blood_hook_payloads) and blood_hook_payloads[0].get('tool_input', {}).get('command') == '',
        'failure_env_exact_upstream': upstream_env.get('env_event') == 'PostToolUseFailure' and upstream_env.get('env_tool') == 'bash' and upstream_env.get('env_command') == '',
        'failure_env_exact_blood': blood_env.get('env_event') == 'PostToolUseFailure' and blood_env.get('env_tool') == 'bash' and blood_env.get('env_command') == '',
        'failure_context_in_tool_content_upstream': any('seen failure' in text for text in tool_result_texts(upstream['payloads'])),
        'failure_context_in_tool_content_blood': any('seen failure' in text for text in tool_result_texts(blood['payloads'])),
        'hook_row_visible_upstream': 'Hook post-failure' in upstream['final_plain'] and 'OK' in upstream['final_plain'],
        'hook_row_visible_blood': 'Hook post-failure' in blood['final_plain'] and 'OK' in blood['final_plain'],
        'two_provider_requests_upstream': len(upstream['payloads']) == 2,
        'two_provider_requests_blood': len(blood['payloads']) == 2,
        'initial_wire_exact': len(upstream['payloads']) >= 1 and len(blood['payloads']) >= 1 and normalize_payload(upstream['payloads'][0]) == normalize_payload(blood['payloads'][0]),
        'continuation_wire_exact': len(upstream['payloads']) == 2 and len(blood['payloads']) == 2 and normalize_payload(upstream['payloads'][1]) == normalize_payload(blood['payloads'][1]),
        'no_server_errors': not upstream['errors'] and not blood['errors'],
    }
    reports = {}
    for name in ('mid', 'final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove upstream PostToolUseFailure payload shape, failure feedback, metadata rows, and success-hook exclusion, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 use one deterministic loopback provider. The bash tool receives an empty command and returns the upstream missing-command error; a PostToolUseFailure hook records its stdin payload and environment then emits context, while a PostToolUse hook is configured but must not run. Captures compare canonical terminal cells plus SGR state with dynamic placeholders/durations normalized; payload keys, environment, model-facing feedback, wires, and terminal rows are verified exactly where deterministic.',
        'scope_limitations': ['Covers one visible foreground bash missing-command failure with one failure hook and one excluded success hook at 100x30. It does not cover Go-error tool paths, hook rewrites/deny/halt, hook timeouts/failures, nested or hidden hooks, cancellation, restart persistence, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'hook_payloads': {'upstream': upstream_hook_payloads, 'blood': blood_hook_payloads},
        'hook_events': {'upstream': upstream['events'], 'blood': blood['events']},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-hook-postfailure-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    shutil.rmtree(root, ignore_errors=True)

    print(json.dumps({'passed': artifact['passed'], 'failed': [key for key, value in comparisons.items() if not value]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
