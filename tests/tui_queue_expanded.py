#!/usr/bin/env python3
"""Paired physical proof for expanded queued-prompt pills."""
import hashlib, json, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_stream_lifecycle as lifecycle
import tui_midturn_user_prompt as prompt_base
from tui_main_editor_cursor import capture_sgr
from cell_sgr_compare import blank_dynamic_placeholders
from tui_main_editor_cursor import compare_rows

UPSTREAM_SHA = prompt_base.UPSTREAM_SHA
LONG_PROMPT = 'first queued prompt with enough words to exceed sixty display cells for truncation'
MULTILINE_SECOND = 'second line one\nline two    with   spaces'
EXPECTED_SECOND_ROW = 'second line one line two with spaces'


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def plain_terminal(raw):
    return re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', raw)


def normalize_digits(cells):
    return [('0' if ch.isdigit() else ch, style) for ch, style in cells]


def plain_row(cells):
    return ''.join(ch for ch, _ in cells).rstrip()


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        if 'after ' in plain_row(up) or 'via local' in plain_row(up) or 'Running ' in plain_row(up) or '(took=' in plain_row(up):
            up = normalize_digits(up)
            blood = normalize_digits(blood)
        cmp = compare_rows(blank_dynamic_placeholders(up), blank_dynamic_placeholders(blood))
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def type_multiline_prompt(session, first, second):
    bp.send(session, 'C-u')
    time.sleep(0.02)
    bp.send(session, first)
    time.sleep(0.02)
    bp.send(session, 'C-j')
    time.sleep(0.02)
    bp.send(session, second)
    time.sleep(0.02)
    bp.send(session, 'Enter')


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 80, 30, 'qexpand' + side, global_data=root / f'global-{side}')
    handler = prompt_base.FoldedPromptHandler
    with handler.lock:
        start_count = len(handler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'x')
        if not bp.wait_text(session, 'Running', timeout=5)[0]:
            raise RuntimeError(side + ' foreground tool did not start')
        time.sleep(0.15)
        bp.type_prompt(session, LONG_PROMPT)
        time.sleep(0.12)
        type_multiline_prompt(session, 'second line one', 'line two    with   spaces')
        time.sleep(0.25)
        collapsed_raw = capture_sgr(session, out_dir / f'{side}-collapsed.sgr.txt')
        bp.send(session, 'C-t')
        time.sleep(0.3)
        expanded_raw = capture_sgr(session, out_dir / f'{side}-expanded.sgr.txt')
        bp.send(session, 'C-t')
        time.sleep(0.25)
        closed_raw = capture_sgr(session, out_dir / f'{side}-closed.sgr.txt')
        with handler.lock:
            payloads = list(handler.payloads[start_count:])
        rows = list(range(12, 30))
        return {
            'collapsed_rows': prompt_base.terminal_rows(collapsed_raw, rows),
            'expanded_rows': prompt_base.terminal_rows(expanded_raw, rows),
            'closed_rows': prompt_base.terminal_rows(closed_raw, rows),
            'collapsed_plain': collapsed_raw,
            'expanded_plain': expanded_raw,
            'closed_plain': closed_raw,
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_queue_expanded.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='queue-expanded-proof-'))
    out_dir = pathlib.Path('docs/ux/queue-expanded')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    handler = prompt_base.FoldedPromptHandler
    handler.payloads = []
    handler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        (project / 'foreground.py').write_text('import time\ntime.sleep(4)\nprint(\'fg-out\', flush=True)\n')
        config = json.loads((project / 'crush.json').read_text())
        config['permissions'] = {'safe_commands': ['python3 foreground.py']}
        (project / 'crush.json').write_text(json.dumps(config))
        handler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        handler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    up_collapsed = plain_terminal(upstream['collapsed_plain'])
    blood_collapsed = plain_terminal(blood['collapsed_plain'])
    up_expanded = plain_terminal(upstream['expanded_plain'])
    blood_expanded = plain_terminal(blood['expanded_plain'])
    up_closed = plain_terminal(upstream['closed_plain'])
    blood_closed = plain_terminal(blood['closed_plain'])
    comparisons = {
        'server_errors_empty': not handler.errors,
        'one_agent_payload_each': len(upstream['payloads']) == 1 and len(blood['payloads']) == 1,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 1,
        'collapsed_count_upstream': '2 Queued' in up_collapsed and 'ctrl+t open' in up_collapsed,
        'collapsed_count_blood': '2 Queued' in blood_collapsed and 'ctrl+t open' in blood_collapsed,
        'expanded_count_upstream': '2 Queued' in up_expanded and 'ctrl+t close' in up_expanded,
        'expanded_count_blood': '2 Queued' in blood_expanded and 'ctrl+t close' in blood_expanded,
        'closed_count_upstream': '2 Queued' in up_closed and 'ctrl+t open' in up_closed,
        'closed_count_blood': '2 Queued' in blood_closed and 'ctrl+t open' in blood_closed,
        'expanded_multiline_collapsed_upstream': EXPECTED_SECOND_ROW in up_expanded and 'line two    with' not in up_expanded,
        'expanded_multiline_collapsed_blood': EXPECTED_SECOND_ROW in blood_expanded and 'line two    with' not in blood_expanded,
        'expanded_long_item_truncated_upstream': LONG_PROMPT not in up_expanded and '…' in up_expanded,
        'expanded_long_item_truncated_blood': LONG_PROMPT not in blood_expanded and '…' in blood_expanded,
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'collapsed_row', upstream['collapsed_rows'], blood['collapsed_rows'])
    compare_exact_rows(comparisons, reports, 'expanded_row', upstream['expanded_rows'], blood['expanded_rows'])
    compare_exact_rows(comparisons, reports, 'closed_row', upstream['closed_rows'], blood['closed_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove ctrl+t expanded queue-pill lifecycle, one-row whitespace normalization, sixty-cell truncation, and exact border/item styling for visible queued user prompts against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The first model step executes a four-second safe foreground bash command. While it runs, the user queues one over-sixty-cell prompt and one ctrl+j multiline prompt, captures the collapsed pill, toggles ctrl+t open/closed, and compares canonical terminal cells plus SGR with dynamic placeholder/spinner/duration phases normalized. Decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers two visible user prompts at 80x30 with no todos, attachments, hidden job/subagent reports, mouse/focus/copy interactions, auto-expansion at tall terminals, narrow widths, session switching, cancellation races, themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'payloads': up_payloads},
        'blood': {'payloads': blood_payloads},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-queue-expanded-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())
