#!/usr/bin/env python3
"""Paired physical proof for upstream shared cancellation of two stubborn parallel PreToolUse hooks."""
import hashlib, json, os, pathlib, shutil, subprocess, sys, tempfile, threading, time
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
    args = {'command': 'python3 hook_probe.py bash', 'description': 'Parallel stubborn cancel hook tool'}
    return sse([
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "hook-cancel-bash", "type": "function", "function": {"name": "bash", "arguments": json.dumps(args, separators=(',', ':'))}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    ])


def normalize_payload(payload):
    return json.dumps(payload, sort_keys=True, separators=(',', ':'))


def pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def run_side(binary, side, project, root, out_dir, state):
    state.clear()
    state.update({'errors': [], 'payloads': []})
    probe = project / 'hook-events.log'
    probe.write_text('')

    def post(handler, payload):
        state['payloads'].append(payload)
        user_text = ''.join(str(m.get('content', '')) for m in payload.get('messages', []) if m.get('role') == 'user')
        tool_results = [m for m in payload.get('messages', []) if m.get('role') == 'tool']
        if not payload.get('tools'):
            body = text_stream('synthetic title')
        elif 'next' in user_text:
            body = text_stream('after parallel stubborn cancel')
        elif tool_results:
            body = text_stream('parallel-stubborn-cancel unexpectedly continued')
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
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'parallelstubborncancel{side}', global_data=root / f'global-{side}')
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'parallelstubborncancel')
        if not bp.wait_text(session, 'Parallel stubborn cancel hook tool', timeout=7)[0]:
            raise RuntimeError(side + ' bash card did not start behind the pre hook')
        deadline = time.time() + 5
        while time.time() < deadline and not probe.read_text():
            time.sleep(0.03)
        if not probe.read_text():
            raise RuntimeError(side + ' pre hook did not start')
        time.sleep(2.1)
        mid_raw = capture_sgr(session, out_dir / f'{side}-mid.sgr.txt')
        cancel_started = time.time()
        bp.send(session, 'Escape')
        if not bp.wait_text(session, 'press again', timeout=2)[0]:
            raise RuntimeError(side + ' cancellation did not arm')
        bp.send(session, 'Escape')
        canceled_seen, cancel_wait, _ = bp.wait_text(session, 'Tool call interrupted.', timeout=4)
        events_at_warning = []
        for line in probe.read_text().splitlines():
            try:
                events_at_warning.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        alpha_pid_at_warning = next((int(event.get('pid', 0)) for event in events_at_warning if event.get('event') == 'alpha-started'), 0)
        beta_pid_at_warning = next((int(event.get('pid', 0)) for event in events_at_warning if event.get('event') == 'beta-started'), 0)
        alpha_alive_at_warning = pid_alive(alpha_pid_at_warning)
        beta_alive_at_warning = pid_alive(beta_pid_at_warning)
        time.sleep(0.55)
        cancel_raw = capture_sgr(session, out_dir / f'{side}-cancel.sgr.txt')
        bp.type_prompt(session, 'next')
        ack_seen, ack_wait, _ = bp.wait_text(session, 'after parallel stubborn cancel', timeout=8)
        time.sleep(0.45)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        time.sleep(0.35)
        reaper_root = data / 'hook-reapers'
        reaper_markers = sorted(item.name for item in reaper_root.iterdir()) if reaper_root.exists() else []
        rows = list(range(3, 30))
        events = []
        for line in probe.read_text().splitlines():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        alpha_pid = next((int(event.get('pid', 0)) for event in events if event.get('event') == 'alpha-started'), 0)
        beta_pid = next((int(event.get('pid', 0)) for event in events if event.get('event') == 'beta-started'), 0)
        return {
            'mid_rows': terminal_rows(mid_raw, rows),
            'cancel_rows': terminal_rows(cancel_raw, rows),
            'final_rows': terminal_rows(final_raw, rows),
            'mid_plain': plain_terminal(mid_raw),
            'cancel_plain': plain_terminal(cancel_raw),
            'final_plain': plain_terminal(final_raw),
            'payloads': [p for p in state['payloads'] if p.get('tools')],
            'events': events,
            'errors': list(state['errors']),
            'canceled_seen': canceled_seen,
            'cancel_wait_seconds': cancel_wait,
            'cancel_elapsed_seconds': time.time() - cancel_started,
            'ack_seen': ack_seen,
            'ack_wait_seconds': ack_wait,
            'alpha_pid': alpha_pid,
            'alpha_pid_alive_at_warning': alpha_alive_at_warning,
            'alpha_pid_alive_after': pid_alive(alpha_pid),
            'beta_pid': beta_pid,
            'beta_pid_alive_at_warning': beta_alive_at_warning,
            'beta_pid_alive_after': pid_alive(beta_pid),
            'reaper_markers': reaper_markers,
        }
    finally:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def event_counts(events):
    counts = {}
    for event in events:
        counts[event.get('event')] = counts.get(event.get('event'), 0) + 1
    return counts


def normalized_pre_payloads(events):
    payloads = []
    for event in events:
        if not str(event.get('event', '')).endswith('-started'):
            continue
        payload = dict(event.get('payload', {}))
        payload['session_id'] = '<session>'
        payloads.append(payload)
    return payloads


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_hook_cancel_parallel.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='hook-cancel-parallel-stubborn-proof-'))
    out_dir = pathlib.Path('docs/ux/hook-cancel-parallel-stubborn')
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
import json, os, pathlib, signal, sys, time
log_path = pathlib.Path(__file__).resolve().parent / "hook-events.log"
def log_event(payload):
    with open(log_path, "a") as log:
        log.write(json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\\n")
mode = sys.argv[1]
if mode != "bash":
    signal.signal(signal.SIGINT, signal.SIG_IGN)
if mode == "bash":
    log_event({"event":"bash-started","pid":os.getpid()})
    print("bash should not run")
    sys.exit(0)
payload = json.load(sys.stdin)
log_event({
    "event": mode + "-started",
    "pid": os.getpid(),
    "payload": payload,
    "env_event": os.environ.get("CRUSH_EVENT", ""),
    "env_tool": os.environ.get("CRUSH_TOOL_NAME", ""),
    "env_command": os.environ.get("CRUSH_TOOL_INPUT_COMMAND", ""),
})
time.sleep(10)
log_event({"event":mode+"-finished","pid":os.getpid()})
print(json.dumps({"context":"hook finished despite cancel"}, separators=(",", ":")))
''')
        (project / 'hook_probe.py').chmod(0o755)
        (project / 'crush.json').write_text(json.dumps({
            'providers': {'local': {'type': 'openai-compat', 'base_url': f'http://127.0.0.1:{server.server_port}/v1', 'api_key': 'synthetic', 'models': [{'id': 'synthetic-model'}]}},
            'models': {'large': {'provider': 'local', 'model': 'synthetic-model'}},
            'permissions': {'safe_commands': ['python3 hook_probe.py bash']},
            'hooks': {
                'PreToolUse': [
                    {'name': 'stubborn-alpha', 'matcher': '^bash$', 'command': 'python3 hook_probe.py alpha', 'timeout': 30, 'on_error': 'deny'},
                    {'name': 'stubborn-beta', 'matcher': '^bash$', 'command': 'python3 hook_probe.py beta', 'timeout': 30, 'on_error': 'deny'},
                ],
            },
        }))
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir, state)
        blood = run_side(blood_bin, 'blood', project, root, out_dir, state)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)

    expected_counts = {'alpha-started': 1, 'beta-started': 1}
    upstream_pre_payloads = normalized_pre_payloads(upstream['events'])
    blood_pre_payloads = normalized_pre_payloads(blood['events'])
    upstream_env = next((event for event in upstream['events'] if str(event.get('event', '')).endswith('-started')), {})
    blood_env = next((event for event in blood['events'] if str(event.get('event', '')).endswith('-started')), {})
    comparisons = {
        'mid_tool_visible_upstream': 'Parallel stubborn cancel hook tool' in upstream['mid_plain'],
        'mid_tool_visible_blood': 'Parallel stubborn cancel hook tool' in blood['mid_plain'],
        'canceled_visible_upstream': upstream['canceled_seen'],
        'canceled_visible_blood': blood['canceled_seen'],
        'cancel_promptly_upstream': upstream['cancel_wait_seconds'] < 1.8,
        'cancel_promptly_blood': blood['cancel_wait_seconds'] < 1.8,
        'ack_after_cancel_upstream': upstream['ack_seen'],
        'ack_after_cancel_blood': blood['ack_seen'],
        'hook_counts_upstream': event_counts(upstream['events']) == expected_counts,
        'hook_counts_blood': event_counts(blood['events']) == expected_counts,
        'pre_payload_exact': len(upstream_pre_payloads) == 2 and upstream_pre_payloads == blood_pre_payloads,
        'pre_event_name_upstream': bool(upstream_pre_payloads) and upstream_pre_payloads[0].get('event') == 'PreToolUse' and upstream_pre_payloads[0].get('hook_event_name') == 'PreToolUse',
        'pre_event_name_blood': bool(blood_pre_payloads) and blood_pre_payloads[0].get('event') == 'PreToolUse' and blood_pre_payloads[0].get('hook_event_name') == 'PreToolUse',
        'pre_omits_response_and_error_upstream': bool(upstream_pre_payloads) and 'tool_response' not in upstream_pre_payloads[0] and 'error' not in upstream_pre_payloads[0],
        'pre_omits_response_and_error_blood': bool(blood_pre_payloads) and 'tool_response' not in blood_pre_payloads[0] and 'error' not in blood_pre_payloads[0],
        'pre_env_exact_upstream': upstream_env.get('env_event') == 'PreToolUse' and upstream_env.get('env_tool') == 'bash' and upstream_env.get('env_command') == 'python3 hook_probe.py bash',
        'pre_env_exact_blood': blood_env.get('env_event') == 'PreToolUse' and blood_env.get('env_tool') == 'bash' and blood_env.get('env_command') == 'python3 hook_probe.py bash',
        'alpha_hook_alive_at_abandon_upstream': upstream['alpha_pid_alive_at_warning'],
        'alpha_hook_alive_at_abandon_blood': blood['alpha_pid_alive_at_warning'],
        'alpha_hook_process_killed_upstream': upstream['alpha_pid'] > 0 and not upstream['alpha_pid_alive_after'],
        'alpha_hook_process_killed_blood': blood['alpha_pid'] > 0 and not blood['alpha_pid_alive_after'],
        'beta_hook_process_killed_upstream': upstream['beta_pid'] > 0 and not upstream['beta_pid_alive_after'],
        'beta_hook_process_killed_blood': blood['beta_pid'] > 0 and not blood['beta_pid_alive_after'],
        'beta_hook_alive_at_abandon_upstream': upstream['beta_pid_alive_at_warning'],
        'beta_hook_alive_at_abandon_blood': blood['beta_pid_alive_at_warning'],
        'hook_leaders_reaped_blood': not blood['reaper_markers'],
        'bash_not_started_upstream': not any(event.get('event') == 'bash-started' for event in upstream['events']),
        'bash_not_started_blood': not any(event.get('event') == 'bash-started' for event in blood['events']),
        'two_provider_requests_upstream': len(upstream['payloads']) == 2,
        'two_provider_requests_blood': len(blood['payloads']) == 2,
        'initial_wire_exact': len(upstream['payloads']) >= 1 and len(blood['payloads']) >= 1 and normalize_payload(upstream['payloads'][0]) == normalize_payload(blood['payloads'][0]),
        'next_wire_exact': len(upstream['payloads']) == 2 and len(blood['payloads']) == 2 and normalize_payload(upstream['payloads'][1]) == normalize_payload(blood['payloads'][1]),
        'no_server_errors': not upstream['errors'] and not blood['errors'],
    }
    reports = {}
    for name in ('mid', 'cancel', 'final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove upstream cancellation of an in-progress PreToolUse hook, including process cleanup, parallel stubborn process abandonment and cleanup, no bash execution, no continuation, and responsive follow-up input, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 use one deterministic loopback provider. A safe bash call is gated by two parallel fail-closed PreToolUse hooks that ignore SIGINT, record payload/environment/PID, then sleep ten seconds. Escape is armed and confirmed after a deterministic two-second delay. The proof verifies one shared abandon boundary rather than two serialized waits, survivors at that boundary, escalation cleanup, exact interrupted durations, and asynchronous Blood leader reaping. Captures compare canonical terminal cells plus SGR state with dynamic placeholders/durations normalized; payload keys, environment, process lifetime, wires, cancellation latency, and terminal rows are verified exactly where deterministic.',
        'scope_limitations': ['Covers one visible foreground bash call with two parallel sleeping fail-closed PreToolUse hooks at 100x30. It does not cover fail-open or post-hook cancellation variants separately, hooks that keep writing captured stdout/stderr after abandonment, nested or hidden hooks, restart persistence, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'hook_payloads': {'upstream': upstream_pre_payloads, 'blood': blood_pre_payloads},
        'hook_events': {'upstream': upstream['events'], 'blood': blood['events']},
        'metrics': {
            'upstream': {'cancel_wait_seconds': upstream['cancel_wait_seconds'], 'ack_wait_seconds': upstream['ack_wait_seconds'], 'alpha_pid': upstream['alpha_pid'], 'alpha_pid_alive_after': upstream['alpha_pid_alive_after'], 'beta_pid': upstream['beta_pid'], 'beta_pid_alive_after': upstream['beta_pid_alive_after']},
            'blood': {'cancel_wait_seconds': blood['cancel_wait_seconds'], 'ack_wait_seconds': blood['ack_wait_seconds'], 'alpha_pid': blood['alpha_pid'], 'alpha_pid_alive_after': blood['alpha_pid_alive_after'], 'beta_pid': blood['beta_pid'], 'beta_pid_alive_after': blood['beta_pid_alive_after'], 'reaper_markers': blood['reaper_markers']},
        },
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-hook-cancel-parallel-stubborn-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    shutil.rmtree(root, ignore_errors=True)

    print(json.dumps({'passed': artifact['passed'], 'failed': [key for key, value in comparisons.items() if not value], 'metrics': artifact['metrics']}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
