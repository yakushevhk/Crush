#!/usr/bin/env python3
"""Paired physical proof for upstream PostToolUse deny/halt feedback lifecycle."""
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


def tool_stream(which):
    command = 'python3 hook_probe.py bashone' if which == 'one' else 'python3 hook_probe.py bashtwo'
    args = {'command': command, 'description': 'Decision tool ' + which}
    return sse([
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "hook-postdecision-" + which, "type": "function", "function": {"name": "bash", "arguments": json.dumps(args, separators=(',', ':'))}}]}}]},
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
        user_text = ''.join(str(m.get('content', '')) for m in payload.get('messages', []) if m.get('role') == 'user')
        if not payload.get('tools'):
            body = text_stream('synthetic title')
        elif 'posthalt' in user_text:
            body = text_stream('halt unexpectedly continued') if len(tool_results) >= 2 else tool_stream('two')
        elif tool_results:
            body = text_stream('post deny complete')
        else:
            body = tool_stream('one')
        encoded = body.encode()
        handler.send_response(200)
        handler.send_header('content-type', 'text/event-stream')
        handler.send_header('content-length', str(len(encoded)))
        handler.end_headers()
        handler.wfile.write(encoded)

    state['post'] = post
    data = root / f'data-{side}'
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'hookpostdec{side}', global_data=root / f'global-{side}')
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'postdeny')
        if not bp.wait_text(session, 'Decision tool one', timeout=7)[0]:
            raise RuntimeError(side + ' first decision bash card did not start')
        if not bp.wait_text(session, 'post deny complete', timeout=10)[0]:
            raise RuntimeError(side + ' deny-only turn did not continue and finish')
        time.sleep(0.45)
        mid_raw = capture_sgr(session, out_dir / f'{side}-mid.sgr.txt')
        bp.type_prompt(session, 'posthalt')
        if not bp.wait_text(session, 'Decision tool two', timeout=7)[0]:
            raise RuntimeError(side + ' halt decision bash card did not start')
        time.sleep(1.35)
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
        if event.get('event') not in ('hook-postalpha', 'hook-postbeta'):
            continue
        payload = dict(event.get('payload', {}))
        payload['session_id'] = '<session>'
        payload['hook_probe'] = event.get('event', '')
        payloads.append(payload)
    payloads.sort(key=lambda payload: (payload.get('tool_use_id', ''), payload.get('hook_probe', '')))
    return payloads


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_hook_postdecision.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='hook-postdecision-proof-'))
    out_dir = pathlib.Path('docs/ux/hook-postdecision')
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
if mode in ("bashone", "bashtwo"):
    log_event({"event": mode})
    print(mode + " output")
    sys.exit(0)
payload = json.load(sys.stdin)
command = os.environ.get("CRUSH_TOOL_INPUT_COMMAND", "")
log_event({
    "event": "hook-" + mode,
    "payload": payload,
    "env_event": os.environ.get("CRUSH_EVENT", ""),
    "env_tool": os.environ.get("CRUSH_TOOL_NAME", ""),
    "env_command": command,
})
second = command.endswith("bashtwo")
if mode == "postalpha":
    print(json.dumps({
        "decision": "deny",
        "reason": "alpha deny two" if second else "alpha deny one",
        "context": "alpha context two" if second else "alpha context one",
    }, separators=(",", ":")))
elif mode == "postbeta":
    if second:
        print(json.dumps({"decision":"deny","halt":True,"reason":"beta halt two","context":"beta context two"}, separators=(",", ":")))
    else:
        print(json.dumps({"context":"beta context one"}, separators=(",", ":")))
''')
        (project / 'hook_probe.py').chmod(0o755)
        (project / 'crush.json').write_text(json.dumps({
            'providers': {'local': {'type': 'openai-compat', 'base_url': f'http://127.0.0.1:{server.server_port}/v1', 'api_key': 'synthetic', 'models': [{'id': 'synthetic-model'}]}},
            'models': {'large': {'provider': 'local', 'model': 'synthetic-model'}},
            'permissions': {'safe_commands': ['python3 hook_probe.py bashone', 'python3 hook_probe.py bashtwo']},
            'hooks': {
                'PostToolUse': [
                    {'name': 'postalpha', 'matcher': '^bash$', 'command': 'python3 hook_probe.py postalpha', 'timeout': 10},
                    {'name': 'postbeta', 'matcher': '^bash$', 'command': 'python3 hook_probe.py postbeta', 'timeout': 10},
                ],
            },
        }))
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir, state)
        blood = run_side(blood_bin, 'blood', project, root, out_dir, state)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)

    expected_counts = {'bashone': 1, 'bashtwo': 1, 'hook-postalpha': 2, 'hook-postbeta': 2}
    upstream_hook_payloads = normalized_hook_payloads(upstream['events'])
    blood_hook_payloads = normalized_hook_payloads(blood['events'])

    def first_feedback_ordered(result):
        if len(result['payloads']) < 2:
            return False
        texts = tool_result_texts([result['payloads'][1]])
        if len(texts) != 1:
            return False
        text = texts[0]
        needles = ['bashone output', 'alpha context one', 'beta context one', 'Hook feedback: alpha deny one']
        if not all(needle in text for needle in needles):
            return False
        positions = [text.index(needle) for needle in needles]
        return positions == sorted(positions) and 'beta halt two' not in text

    def envs_exact(events):
        hook_events = [event for event in events if event.get('event') in ('hook-postalpha', 'hook-postbeta')]
        if len(hook_events) != 4:
            return False
        for command in ('python3 hook_probe.py bashone', 'python3 hook_probe.py bashtwo'):
            matching = [event for event in hook_events if event.get('env_command') == command]
            if len(matching) != 2:
                return False
            if not all(event.get('env_event') == 'PostToolUse' and event.get('env_tool') == 'bash' for event in matching):
                return False
        return True

    comparisons = {
        'mid_deny_complete_upstream': 'post deny complete' in upstream['mid_plain'],
        'mid_deny_complete_blood': 'post deny complete' in blood['mid_plain'],
        'final_halt_card_upstream': 'Decision tool two' in upstream['final_plain'],
        'final_halt_card_blood': 'Decision tool two' in blood['final_plain'],
        'halt_did_not_continue_upstream': 'halt unexpectedly continued' not in upstream['final_plain'],
        'halt_did_not_continue_blood': 'halt unexpectedly continued' not in blood['final_plain'],
        'hook_counts_upstream': event_counts(upstream['events']) == expected_counts,
        'hook_counts_blood': event_counts(blood['events']) == expected_counts,
        'hook_payloads_exact': len(upstream_hook_payloads) == 4 and upstream_hook_payloads == blood_hook_payloads,
        'post_event_names_upstream': len(upstream_hook_payloads) == 4 and all(payload.get('event') == 'PostToolUse' and payload.get('hook_event_name') == 'PostToolUse' for payload in upstream_hook_payloads),
        'post_event_names_blood': len(blood_hook_payloads) == 4 and all(payload.get('event') == 'PostToolUse' and payload.get('hook_event_name') == 'PostToolUse' for payload in blood_hook_payloads),
        'success_tool_response_present_upstream': len(upstream_hook_payloads) == 4 and all('tool_response' in payload and bool(payload.get('tool_response')) for payload in upstream_hook_payloads),
        'success_tool_response_present_blood': len(blood_hook_payloads) == 4 and all('tool_response' in payload and bool(payload.get('tool_response')) for payload in blood_hook_payloads),
        'success_error_omitted_upstream': len(upstream_hook_payloads) == 4 and all('error' not in payload for payload in upstream_hook_payloads),
        'success_error_omitted_blood': len(blood_hook_payloads) == 4 and all('error' not in payload for payload in blood_hook_payloads),
        'hook_env_exact_upstream': envs_exact(upstream['events']),
        'hook_env_exact_blood': envs_exact(blood['events']),
        'first_feedback_order_upstream': first_feedback_ordered(upstream),
        'first_feedback_order_blood': first_feedback_ordered(blood),
        'hook_rows_visible_upstream': 'Hook postalpha' in upstream['final_plain'] and 'Hook postbeta' in upstream['final_plain'],
        'hook_rows_visible_blood': 'Hook postalpha' in blood['final_plain'] and 'Hook postbeta' in blood['final_plain'],
        'no_permission_dialog_upstream': 'Permission Required' not in upstream['mid_plain'] and 'Permission Required' not in upstream['final_plain'],
        'no_permission_dialog_blood': 'Permission Required' not in blood['mid_plain'] and 'Permission Required' not in blood['final_plain'],
        'three_provider_requests_upstream': len(upstream['payloads']) == 3,
        'three_provider_requests_blood': len(blood['payloads']) == 3,
        'initial_wire_exact': len(upstream['payloads']) >= 1 and len(blood['payloads']) >= 1 and normalize_payload(upstream['payloads'][0]) == normalize_payload(blood['payloads'][0]),
        'deny_continuation_wire_exact': len(upstream['payloads']) >= 2 and len(blood['payloads']) >= 2 and normalize_payload(upstream['payloads'][1]) == normalize_payload(blood['payloads'][1]),
        'halt_initial_wire_exact': len(upstream['payloads']) == 3 and len(blood['payloads']) == 3 and normalize_payload(upstream['payloads'][2]) == normalize_payload(blood['payloads'][2]),
        'no_server_errors': not upstream['errors'] and not blood['errors'],
    }
    reports = {}
    for name in ('mid', 'final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove upstream PostToolUse deny feedback, halt stop-turn behavior, success payload shape, environment, metadata rows, and config-order context/reason aggregation, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 use one deterministic loopback provider and two sequential user prompts. Two successful safe bash calls each trigger two PostToolUse hooks. The first call proves deny-without-halt feedback is appended after ordered hook contexts and the agent continues; the second adds a halt decision and must not send another provider continuation. Hook scripts record stdin payloads and environment. Captures compare canonical terminal cells plus SGR state with dynamic placeholders/durations normalized; payload keys, environment, model-facing feedback, wires, and terminal rows are verified exactly where deterministic.',
        'scope_limitations': ['Covers visible foreground successful bash calls with two instant PostToolUse hooks at 100x30. It does not cover PostToolUseFailure deny/halt variants, Go-error tool paths, hook rewrites, hook timeouts/failures, nested or hidden hooks, cancellation, restart persistence, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'hook_payloads': {'upstream': upstream_hook_payloads, 'blood': blood_hook_payloads},
        'hook_events': {'upstream': upstream['events'], 'blood': blood['events']},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-hook-postdecision-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    shutil.rmtree(root, ignore_errors=True)

    print(json.dumps({'passed': artifact['passed'], 'failed': [key for key, value in comparisons.items() if not value]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
