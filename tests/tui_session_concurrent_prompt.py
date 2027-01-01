#!/usr/bin/env python3
"""Paired physical proof for starting a prompt in an idle session while another session is busy."""
import hashlib, json, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import capture_sgr
from cell_sgr_compare import parse_cells
from tui_queue_report_unicode import compare_exact_rows
from tui_session_switch_busy import rewrite_titles, picker_select, terminal_rows, UPSTREAM_SHA


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'concur{side}', global_data=root / f'global-{side}')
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
        time.sleep(0.5)
        rewrite_titles(data, side)

        picker_select(session, 'alpha session')
        bp.type_prompt(session, 'toolcancelbusy')
        if not bp.wait_text(session, 'benchmark cancellable bash', timeout=5)[0]:
            raise RuntimeError(side + ' slow tool did not start')
        time.sleep(0.35)
        picker_select(session, 'beta session')
        beta_before_raw = capture_sgr(session, out_dir / f'{side}-beta-before-submit.sgr.txt')

        bp.type_prompt(session, 'streamthree')
        time.sleep(0.55)
        beta_concurrent_raw = capture_sgr(session, out_dir / f'{side}-beta-concurrent.sgr.txt')
        beta_concurrent_text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', beta_concurrent_raw)
        # Let alpha finish hidden and beta settle if it was serialized behind alpha.
        time.sleep(3.4)
        beta_after_raw = capture_sgr(session, out_dir / f'{side}-beta-after.sgr.txt')
        beta_after_text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', beta_after_raw)
        rows = list(range(3, 30))
        return {
            'beta_before_rows': terminal_rows(beta_before_raw, rows),
            'beta_concurrent_rows': terminal_rows(beta_concurrent_raw, rows),
            'beta_after_rows': terminal_rows(beta_after_raw, rows),
            'beta_concurrent_text': beta_concurrent_text,
            'beta_after_text': beta_after_text,
        }
    finally:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_session_concurrent_prompt.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='session-concurrent-proof-'))
    out_dir = pathlib.Path('docs/ux/session-concurrent-prompt')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    bp.BenchHandler.close_times = {}
    bp.BenchHandler.drop_attempts = {}
    bp.BenchHandler.request_count = 0
    bp.BenchHandler.agent_count = 0
    bp.BenchHandler.request_models = []
    bp.BenchHandler.chat_payloads = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), bp.BenchHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    comparisons = {
        'beta_concurrent_completed_upstream': 'stream-token-three' in upstream['beta_concurrent_text'],
        'beta_concurrent_completed_blood': 'stream-token-three' in blood['beta_concurrent_text'],
        'beta_concurrent_shows_beta_upstream': 'stream-token-two' in upstream['beta_concurrent_text'],
        'beta_concurrent_shows_beta_blood': 'stream-token-two' in blood['beta_concurrent_text'],
        'beta_concurrent_hides_alpha_tool_upstream': 'benchmark cancellable bash' not in upstream['beta_concurrent_text'],
        'beta_concurrent_hides_alpha_tool_blood': 'benchmark cancellable bash' not in blood['beta_concurrent_text'],
        'beta_after_completed_upstream': 'stream-token-three' in upstream['beta_after_text'],
        'beta_after_completed_blood': 'stream-token-three' in blood['beta_after_text'],
    }
    reports = {}
    for name in ('beta_before', 'beta_concurrent', 'beta_after'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove a prompt submitted in an idle visible session can run while another session is busy, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 with the deterministic local mock provider. Each side creates alpha and beta, starts a safe sleep-3 bash turn in alpha, switches to beta, submits streamthree while alpha remains busy, captures after 550ms, then captures after alpha settles. Captures compare canonical terminal cells plus SGR state with dynamic durations normalized.',
        'scope_limitations': ['Covers one fast no-tool beta prompt submitted while alpha runs one foreground sleep-3 bash turn at 100x30. The measured Blood implementation uses a fixed four-worker pool, so this does not establish unbounded upstream concurrency. It does not exercise simultaneous streaming text, concurrent tools, permissions, cancellation, queued prompts, background jobs, more than two sessions, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-session-concurrent-prompt-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
