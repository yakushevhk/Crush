#!/usr/bin/env python3
"""Paired physical proof for tall-terminal automatic queue-pill expansion."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_stream_lifecycle as lifecycle
import tui_midturn_user_prompt as prompt_base
import tui_queue_expanded as qexp
from tui_main_editor_cursor import capture_sgr

UPSTREAM_SHA = prompt_base.UPSTREAM_SHA
QUEUED = 'tall queued prompt'


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 80, 50, 'qauto' + side, global_data=root / f'global-{side}')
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
        bp.type_prompt(session, QUEUED)
        time.sleep(1.6)
        initial_raw = capture_sgr(session, out_dir / f'{side}-initial.sgr.txt')
        bp.send(session, 'C-t')
        time.sleep(0.28)
        toggled_raw = capture_sgr(session, out_dir / f'{side}-toggled.sgr.txt')
        bp.send(session, 'C-t')
        time.sleep(0.28)
        retoggled_raw = capture_sgr(session, out_dir / f'{side}-retoggled.sgr.txt')
        with handler.lock:
            payloads = list(handler.payloads[start_count:])
        rows = list(range(35, 50))
        return {
            'initial_rows': prompt_base.terminal_rows(initial_raw, rows),
            'toggled_rows': prompt_base.terminal_rows(toggled_raw, rows),
            'retoggled_rows': prompt_base.terminal_rows(retoggled_raw, rows),
            'initial_plain': qexp.plain_terminal(initial_raw),
            'toggled_plain': qexp.plain_terminal(toggled_raw),
            'retoggled_plain': qexp.plain_terminal(retoggled_raw),
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_queue_tall_toggle.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='queue-tall-toggle-proof-'))
    out_dir = pathlib.Path('docs/ux/queue-tall-toggle')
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
    comparisons = {
        'server_errors_empty': not handler.errors,
        'one_agent_payload_each': len(upstream['payloads']) == 1 and len(blood['payloads']) == 1,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 1,
        'initial_stays_collapsed_upstream': 'ctrl+t open' in upstream['initial_plain'] and QUEUED not in upstream['initial_plain'],
        'initial_stays_collapsed_blood': 'ctrl+t open' in blood['initial_plain'] and QUEUED not in blood['initial_plain'],
        'first_toggle_expands_upstream': 'ctrl+t close' in upstream['toggled_plain'] and QUEUED in upstream['toggled_plain'],
        'first_toggle_expands_blood': 'ctrl+t close' in blood['toggled_plain'] and QUEUED in blood['toggled_plain'],
        'second_toggle_collapses_upstream': 'ctrl+t open' in upstream['retoggled_plain'] and QUEUED not in upstream['retoggled_plain'],
        'second_toggle_collapses_blood': 'ctrl+t open' in blood['retoggled_plain'] and QUEUED not in blood['retoggled_plain'],
    }
    reports = {}
    qexp.compare_exact_rows(comparisons, reports, 'initial_row', upstream['initial_rows'], blood['initial_rows'])
    qexp.compare_exact_rows(comparisons, reports, 'toggled_row', upstream['toggled_rows'], blood['toggled_rows'])
    qexp.compare_exact_rows(comparisons, reports, 'retoggled_row', upstream['retoggled_rows'], blood['retoggled_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove the measured tall-terminal queue-pill lifecycle: a newly submitted queued prompt stays collapsed, then manual ctrl+t opens and closes it against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x50 with a deterministic loopback Anthropic SSE server. The first model step executes a four-second safe foreground bash command. While it runs, the user queues one prompt and, after 1.6 seconds without pressing any key, the harness captures the still-collapsed pill state; it then toggles ctrl+t twice. Captures compare canonical terminal cells plus SGR with dynamic placeholder/spinner/duration phases normalized. Decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers one visible user prompt at 80x50 with no todos, attachments, hidden reports, resize-triggered crossing, session restore/switching, inline editors, compaction replacement, narrow widths, themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'payloads': up_payloads},
        'blood': {'payloads': blood_payloads},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-queue-tall-toggle-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())
