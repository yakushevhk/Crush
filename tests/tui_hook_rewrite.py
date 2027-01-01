#!/usr/bin/env python3
"""Paired physical proof for upstream hook input/output rewrite aggregation and rendering."""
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
    args = {'command': 'python3 hook_probe.py original', 'description': 'Original description'}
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
            body = text_stream('hook rewrite complete')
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
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'hookrewrite{side}', global_data=root / f'global-{side}')
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'hookrewrite')
        if not bp.wait_text(session, 'Original description', timeout=7)[0]:
            raise RuntimeError(side + ' hook bash card did not start')
        time.sleep(2.0)
        mid_raw = capture_sgr(session, out_dir / f'{side}-mid.sgr.txt')
        if not bp.wait_text(session, 'hook rewrite complete', timeout=12)[0]:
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
    pres = [event for event in events if event.get('event') in ('pre-input-a', 'pre-input-b')]
    out = {}
    if len(pres) == 2:
        starts = [event.get('start', 0.0) for event in pres]
        ends = [event.get('end', 0.0) for event in pres]
        out['pre_span'] = max(ends) - min(starts)
        out['pre_overlap'] = min(ends) - max(starts)
        bash = next((event for event in events if event.get('event') == 'bash'), None)
        if bash is not None:
            out['bash_after_pre_hooks'] = bash.get('start', 0.0) - max(ends)
    for event in events:
        out[event.get('event', 'unknown') + '_duration'] = event.get('end', 0.0) - event.get('start', 0.0)
    return out


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_hook_rewrite.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='hook-rewrite-proof-'))
    out_dir = pathlib.Path('docs/ux/hook-rewrite')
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
end = time.time()
mode = sys.argv[1]
log_path = pathlib.Path(__file__).resolve().parent / "hook-events.log"
with open(log_path, "a") as log:
    log.write(json.dumps({"event": mode, "start": start, "end": end, "cwd": str(pathlib.Path.cwd())}, separators=(",", ":")) + "\\n")
if mode == "rewritten":
    print("actual rewritten output")
elif mode == "pre-input-a":
    print(json.dumps({"decision":"allow","context":"pre context","updated_input":{"working_dir":"subdir","command":"python3 hook_probe.py first"}}, separators=(",", ":")))
elif mode == "pre-input-b":
    print(json.dumps({"updated_input":{"command":"python3 ../hook_probe.py rewritten","description":"Measure rewrite hooks"}}, separators=(",", ":")))
elif mode == "post-output-a":
    print(json.dumps({"context":"post context a","updated_output":"first replacement"}, separators=(",", ":")))
elif mode == "post-output-b":
    print(json.dumps({"context":"post context b","updated_output":"final replacement"}, separators=(",", ":")))
''')
        (project / 'subdir').mkdir()
        (project / 'hook_probe.py').chmod(0o755)
        (project / 'crush.json').write_text(json.dumps({
            'providers': {'local': {'type': 'openai-compat', 'base_url': f'http://127.0.0.1:{server.server_port}/v1', 'api_key': 'synthetic', 'models': [{'id': 'synthetic-model'}]}},
            'models': {'large': {'provider': 'local', 'model': 'synthetic-model'}},
            'permissions': {'safe_commands': ['python3 hook_probe.py original']},
            'hooks': {
                'PreToolUse': [
                    {'name': 'pre-input-a', 'matcher': '^bash$', 'command': 'python3 hook_probe.py pre-input-a', 'timeout': 10},
                    {'name': 'pre-input-b', 'matcher': '^bash$', 'command': 'python3 hook_probe.py pre-input-b', 'timeout': 10},
                ],
                'PostToolUse': [
                    {'name': 'post-output-a', 'matcher': '^bash$', 'command': 'python3 hook_probe.py post-output-a', 'timeout': 10},
                    {'name': 'post-output-b', 'matcher': '^bash$', 'command': 'python3 hook_probe.py post-output-b', 'timeout': 10},
                ],
            },
        }))
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir, server.server_port, state)
        blood = run_side(blood_bin, 'blood', project, root, out_dir, server.server_port, state)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)

    up_times = parallel_metrics(upstream['events'])
    blood_times = parallel_metrics(blood['events'])
    expected_counts = {'pre-input-a': 1, 'pre-input-b': 1, 'rewritten': 1, 'post-output-a': 1, 'post-output-b': 1}
    comparisons = {
        'mid_tool_visible_upstream': 'Original description' in upstream['mid_plain'] or 'Measure rewrite hooks' in upstream['mid_plain'],
        'mid_tool_visible_blood': 'Original description' in blood['mid_plain'] or 'Measure rewrite hooks' in blood['mid_plain'],
        'final_complete_upstream': 'hook rewrite complete' in upstream['final_plain'],
        'final_complete_blood': 'hook rewrite complete' in blood['final_plain'],
        'hook_counts_upstream': event_counts(upstream['events']) == expected_counts,
        'hook_counts_blood': event_counts(blood['events']) == expected_counts,
        'original_command_not_run_upstream': 'original_duration' not in up_times,
        'original_command_not_run_blood': 'original_duration' not in blood_times,
        'rewritten_command_ran_upstream': up_times.get('rewritten_duration', -1.0) >= 0.0,
        'rewritten_command_ran_blood': blood_times.get('rewritten_duration', -1.0) >= 0.0,
        'working_dir_patch_preserved_upstream': any(event.get('event') == 'rewritten' and event.get('cwd', '').endswith('/subdir') for event in upstream['events']),
        'working_dir_patch_preserved_blood': any(event.get('event') == 'rewritten' and event.get('cwd', '').endswith('/subdir') for event in blood['events']),
        'rewritten_tool_content_upstream': 'final replacement\npre context\npost context a\npost context b' in tool_result_texts(upstream['payloads']),
        'rewritten_tool_content_blood': 'final replacement\npre context\npost context a\npost context b' in tool_result_texts(blood['payloads']),
        'rewrite_rows_visible_upstream': upstream['final_plain'].count('Rewrote Output') >= 4,
        'rewrite_rows_visible_blood': blood['final_plain'].count('Rewrote Output') >= 4,
        'final_replacement_visible_upstream': 'final replacement' in upstream['final_plain'] and 'first replacement' not in upstream['final_plain'],
        'final_replacement_visible_blood': 'final replacement' in blood['final_plain'] and 'first replacement' not in blood['final_plain'],
        'instant_tool_omits_took_upstream': '(took=' not in upstream['final_plain'],
        'instant_tool_omits_took_blood': '(took=' not in blood['final_plain'],
        'initial_wire_exact': len(upstream['payloads']) >= 2 and len(blood['payloads']) >= 2 and normalize_payload(upstream['payloads'][0]) == normalize_payload(blood['payloads'][0]),
        'continuation_wire_exact': len(upstream['payloads']) >= 2 and len(blood['payloads']) >= 2 and normalize_payload(upstream['payloads'][1]) == normalize_payload(blood['payloads'][1]),
        'no_server_errors': not upstream['errors'] and not blood['errors'],
    }
    reports = {}
    for name in ('mid', 'final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove upstream-shaped input/output rewrite aggregation, contexts, explicit allow, and typed timing of matching tool hooks, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 use one deterministic loopback provider. A safe bash command itself exits immediately, while two matching PreToolUse hooks shallow-merge input patches in config order: the first adds working_dir plus a superseded command and explicitly allows the call, while the second overwrites only command/description; two PostToolUse hooks then exercise last-output-rewrite-wins and ordered context feedback. Captures compare canonical terminal cells plus SGR state with dynamic placeholders/durations normalized; rewritten command execution, aggregate model-facing content, hook row details, and terminal rows are verified exactly where deterministic.',
        'scope_limitations': ['Covers one visible foreground bash call with two input-rewriting pre hooks and two output-rewriting/context post hooks at 100x30. It does not cover non-string rewrite values, hookSpecificOutput compatibility, context arrays, deny/halt feedback variants, hook timeouts/failures, nested or hidden hooks, cancellation, restart persistence, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'hook_metrics': {'upstream': up_times, 'blood': blood_times},
        'hook_events': {'upstream': upstream['events'], 'blood': blood['events']},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-hook-rewrite-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    shutil.rmtree(root, ignore_errors=True)
    print(json.dumps({'passed': artifact['passed'], 'failed': [key for key, value in comparisons.items() if not value], 'hook_metrics': artifact['hook_metrics']}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
