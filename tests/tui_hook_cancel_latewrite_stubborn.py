#!/usr/bin/env python3
"""Paired physical proof for upstream cancellation of an in-progress PreToolUse hook."""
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
    args = {'command': 'python3 hook_probe.py bash', 'description': 'Stubborn cancel hook tool'}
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
            body = text_stream('after cancel')
        elif tool_results:
            body = text_stream('cancel unexpectedly continued')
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
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'hookstubborn{side}', global_data=root / f'global-{side}')
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'hookstubborn')
        if not bp.wait_text(session, 'Stubborn cancel hook tool', timeout=7)[0]:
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
        canceled_seen, cancel_wait, _ = bp.wait_text(session, 'Tool call interrupted.', timeout=5)
        pre_pid_at_warning = 0
        for line in probe.read_text().splitlines():
            try:
                event = json.loads(line)
                if event.get('event') == 'pre-started': pre_pid_at_warning = int(event.get('pid', 0))
            except json.JSONDecodeError:
                pass
        pre_pid_alive_at_warning = pid_alive(pre_pid_at_warning)
        time.sleep(0.55)
        cancel_raw = capture_sgr(session, out_dir / f'{side}-cancel.sgr.txt')
        bp.type_prompt(session, 'next')
        ack_seen, ack_wait, _ = bp.wait_text(session, 'after cancel', timeout=8)
        time.sleep(1.55)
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
        pre_pid = next((int(event.get('pid', 0)) for event in events if event.get('event') == 'pre-started'), 0)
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
            'pre_pid': pre_pid,
            'pre_pid_alive_at_warning': pre_pid_alive_at_warning,
            'pre_pid_alive_after': pid_alive(pre_pid),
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
        if event.get('event') != 'pre-started':
            continue
        payload = dict(event.get('payload', {}))
        payload['session_id'] = '<session>'
        payloads.append(payload)
    return payloads


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_hook_cancel_stubborn.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='hook-cancel-latewrite-stubborn-proof-'))
    out_dir = pathlib.Path('docs/ux/hook-cancel-latewrite-stubborn')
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
if mode == "bash":
    log_event({"event":"bash-started","pid":os.getpid()})
    print("bash should not run")
    sys.exit(0)
payload = json.load(sys.stdin)
log_event({
    "event": "pre-started",
    "pid": os.getpid(),
    "payload": payload,
    "env_event": os.environ.get("CRUSH_EVENT", ""),
    "env_tool": os.environ.get("CRUSH_TOOL_NAME", ""),
    "env_command": os.environ.get("CRUSH_TOOL_INPUT_COMMAND", ""),
})
signal.signal(signal.SIGINT, signal.SIG_IGN)
log_event({"event":"stubborn-sigint-armed","pid":os.getpid()})
# Cancellation is deliberately triggered about 2.1 seconds after hook start.
# Writing at 3.6 seconds lands after the one-second abandon boundary but
# before the two-second SIGINT-to-SIGKILL escalation finishes.
time.sleep(3.6)
try:
    print(json.dumps({"context":"late abandoned write"}, separators=(",", ":")), flush=True)
    log_event({"event":"late-write-ok","pid":os.getpid()})
except BrokenPipeError:
    log_event({"event":"late-write-broken","pid":os.getpid()})
time.sleep(6.4)
log_event({"event":"pre-finished","pid":os.getpid()})
''')
        (project / 'hook_probe.py').chmod(0o755)
        (project / 'crush.json').write_text(json.dumps({
            'providers': {'local': {'type': 'openai-compat', 'base_url': f'http://127.0.0.1:{server.server_port}/v1', 'api_key': 'synthetic', 'models': [{'id': 'synthetic-model'}]}},
            'models': {'large': {'provider': 'local', 'model': 'synthetic-model'}},
            'permissions': {'safe_commands': ['python3 hook_probe.py bash']},
            'hooks': {
                'PreToolUse': [{'name': 'cancel-latewrite-stubborn', 'matcher': '^bash$', 'command': 'python3 hook_probe.py stubborn', 'timeout': 30, 'on_error': 'deny'}],
            },
        }))
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir, state)
        blood = run_side(blood_bin, 'blood', project, root, out_dir, state)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)

    expected_counts = {'pre-started': 1, 'stubborn-sigint-armed': 1, 'late-write-ok': 1}
    upstream_pre_payloads = normalized_pre_payloads(upstream['events'])
    blood_pre_payloads = normalized_pre_payloads(blood['events'])
    upstream_env = next((event for event in upstream['events'] if event.get('event') == 'pre-started'), {})
    blood_env = next((event for event in blood['events'] if event.get('event') == 'pre-started'), {})
    comparisons = {
        'mid_tool_visible_upstream': 'Stubborn cancel hook tool' in upstream['mid_plain'],
        'mid_tool_visible_blood': 'Stubborn cancel hook tool' in blood['mid_plain'],
        'canceled_visible_upstream': upstream['canceled_seen'],
        'canceled_visible_blood': blood['canceled_seen'],
        'cancel_promptly_upstream': upstream['cancel_wait_seconds'] < 3.5,
        'cancel_promptly_blood': blood['cancel_wait_seconds'] < 3.5,
        'ack_after_cancel_upstream': upstream['ack_seen'],
        'ack_after_cancel_blood': blood['ack_seen'],
        'hook_counts_upstream': event_counts(upstream['events']) == expected_counts,
        'hook_counts_blood': event_counts(blood['events']) == expected_counts,
        'pre_payload_exact': len(upstream_pre_payloads) == 1 and upstream_pre_payloads == blood_pre_payloads,
        'pre_event_name_upstream': bool(upstream_pre_payloads) and upstream_pre_payloads[0].get('event') == 'PreToolUse' and upstream_pre_payloads[0].get('hook_event_name') == 'PreToolUse',
        'pre_event_name_blood': bool(blood_pre_payloads) and blood_pre_payloads[0].get('event') == 'PreToolUse' and blood_pre_payloads[0].get('hook_event_name') == 'PreToolUse',
        'pre_omits_response_and_error_upstream': bool(upstream_pre_payloads) and 'tool_response' not in upstream_pre_payloads[0] and 'error' not in upstream_pre_payloads[0],
        'pre_omits_response_and_error_blood': bool(blood_pre_payloads) and 'tool_response' not in blood_pre_payloads[0] and 'error' not in blood_pre_payloads[0],
        'pre_env_exact_upstream': upstream_env.get('env_event') == 'PreToolUse' and upstream_env.get('env_tool') == 'bash' and upstream_env.get('env_command') == 'python3 hook_probe.py bash',
        'pre_env_exact_blood': blood_env.get('env_event') == 'PreToolUse' and blood_env.get('env_tool') == 'bash' and blood_env.get('env_command') == 'python3 hook_probe.py bash',
        'late_write_survives_upstream': any(event.get('event') == 'late-write-ok' for event in upstream['events']),
        'late_write_survives_blood': any(event.get('event') == 'late-write-ok' for event in blood['events']),
        'late_write_no_broken_pipe_blood': not any(event.get('event') == 'late-write-broken' for event in blood['events']),
        'hook_process_alive_at_abandon_upstream': upstream['pre_pid'] > 0 and upstream['pre_pid_alive_at_warning'],
        'hook_process_alive_at_abandon_blood': blood['pre_pid'] > 0 and blood['pre_pid_alive_at_warning'],
        'hook_process_killed_eventually_upstream': upstream['pre_pid'] > 0 and not upstream['pre_pid_alive_after'],
        'hook_process_killed_eventually_blood': blood['pre_pid'] > 0 and not blood['pre_pid_alive_after'],
        'hook_leader_reaped_blood': not blood['reaper_markers'],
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
        'purpose': 'Strictly probe upstream cancellation of a stubborn in-progress PreToolUse hook that keeps writing after the one-second abandon boundary, including captured-output pipe lifetime, survivor lifetime before shell SIGKILL escalation, process cleanup, no bash execution, no continuation, and responsive follow-up input, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 use one deterministic loopback provider. A safe bash call is gated by a fail-closed PreToolUse hook that records its payload/environment/PID, ignores SIGINT, writes after the abandon boundary, and then sleeps ten seconds. Escape is armed and confirmed while the hook is sleeping, after a deterministic two-second delay so the interrupted tool is firmly beyond the two-second duration-label threshold. Captures compare canonical terminal cells plus SGR state with dynamic placeholders/durations normalized; payload keys, environment, process lifetime, asynchronous leader reaping, wires, cancellation latency, and terminal rows are verified exactly where deterministic.',
        'strict_status': 'PASS' if all(comparisons.values()) else 'FAIL/BLOCKED: upstream keeps the SIGINT-ignoring hook survivor alive at the one-second hook-abandon boundary and kills it through the detached two-second shell escalation; Blood must keep detached output writable through the already-open redirection files while the process group is escalated.',
        'scope_limitations': ['Covers one visible foreground bash call with one stubborn fail-closed PreToolUse hook at 100x30. It does not cover parallel stubborn hooks that write after abandonment, fail-open or post-hook variants, nested or hidden hooks, restart persistence, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'hook_payloads': {'upstream': upstream_pre_payloads, 'blood': blood_pre_payloads},
        'hook_events': {'upstream': upstream['events'], 'blood': blood['events']},
        'metrics': {
            'upstream': {'cancel_wait_seconds': upstream['cancel_wait_seconds'], 'ack_wait_seconds': upstream['ack_wait_seconds'], 'pre_pid': upstream['pre_pid'], 'pre_pid_alive_at_warning': upstream['pre_pid_alive_at_warning'], 'pre_pid_alive_after': upstream['pre_pid_alive_after']},
            'blood': {'cancel_wait_seconds': blood['cancel_wait_seconds'], 'ack_wait_seconds': blood['ack_wait_seconds'], 'pre_pid': blood['pre_pid'], 'pre_pid_alive_at_warning': blood['pre_pid_alive_at_warning'], 'pre_pid_alive_after': blood['pre_pid_alive_after'], 'reaper_markers': blood['reaper_markers']},
        },
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-hook-cancel-latewrite-stubborn-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    shutil.rmtree(root, ignore_errors=True)

    print(json.dumps({'passed': artifact['passed'], 'failed': [key for key, value in comparisons.items() if not value], 'metrics': artifact['metrics']}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
