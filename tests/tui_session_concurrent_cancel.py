#!/usr/bin/env python3
"""Paired physical proof that cancellation is routed to the visible busy session only."""
import hashlib, json, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import capture_sgr
from tui_queue_report_unicode import compare_exact_rows
from tui_session_switch_busy import rewrite_titles, picker_select, terminal_rows, UPSTREAM_SHA
from tui_queue_expanded import plain_terminal


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def wait_cancel_armed(session, side):
    for _ in range(4):
        bp.send(session, 'Escape')
        time.sleep(0.16)
        if 'press again' in bp.capture(session):
            return True
    raise RuntimeError(side + ' cancel did not arm')


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'conccancel{side}', global_data=root / f'global-{side}')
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
        bp.type_prompt(session, 'toolcancelalpha')
        if not bp.wait_text(session, 'benchmark cancellable bash', timeout=5)[0]:
            raise RuntimeError(side + ' alpha slow tool did not start')
        time.sleep(0.35)
        picker_select(session, 'beta session')
        bp.type_prompt(session, 'toolcancelbeta')
        if not bp.wait_text(session, 'benchmark cancellable bash', timeout=5)[0]:
            raise RuntimeError(side + ' beta slow tool did not start concurrently')
        time.sleep(0.45)
        running_raw = capture_sgr(session, out_dir / f'{side}-beta-running.sgr.txt')

        wait_cancel_armed(session, side)
        bp.send(session, 'Escape')
        time.sleep(0.65)
        cancel_raw = capture_sgr(session, out_dir / f'{side}-beta-cancel.sgr.txt')
        # Alpha started first and must survive beta's cancellation. Let it finish hidden.
        time.sleep(2.9)
        beta_after_raw = capture_sgr(session, out_dir / f'{side}-beta-after.sgr.txt')
        picker_select(session, 'alpha session')
        time.sleep(0.4)
        alpha_final_raw = capture_sgr(session, out_dir / f'{side}-alpha-final.sgr.txt')
        rows = list(range(3, 30))
        return {
            'running_rows': terminal_rows(running_raw, rows),
            'cancel_rows': terminal_rows(cancel_raw, rows),
            'beta_after_rows': terminal_rows(beta_after_raw, rows),
            'alpha_final_rows': terminal_rows(alpha_final_raw, rows),
            'running_plain': plain_terminal(running_raw),
            'cancel_plain': plain_terminal(cancel_raw),
            'beta_after_plain': plain_terminal(beta_after_raw),
            'alpha_final_plain': plain_terminal(alpha_final_raw),
        }
    finally:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_session_concurrent_cancel.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='session-concurrent-cancel-proof-'))
    out_dir = pathlib.Path('docs/ux/session-concurrent-cancel')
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
        'beta_cancel_interrupted_upstream': 'Tool call interrupted' in upstream['cancel_plain'] or 'Tool call interrupted' in upstream['beta_after_plain'],
        'beta_cancel_interrupted_blood': 'Tool call interrupted' in blood['cancel_plain'] or 'Tool call interrupted' in blood['beta_after_plain'],
        'beta_no_completion_upstream': 'cancel-final-beta' not in upstream['beta_after_plain'],
        'beta_no_completion_blood': 'cancel-final-beta' not in blood['beta_after_plain'],
        'beta_after_hides_alpha_upstream': 'cancel-final-alpha' not in upstream['beta_after_plain'],
        'beta_after_hides_alpha_blood': 'cancel-final-alpha' not in blood['beta_after_plain'],
        'alpha_survived_upstream': 'cancel-final-alpha' in upstream['alpha_final_plain'],
        'alpha_survived_blood': 'cancel-final-alpha' in blood['alpha_final_plain'],
        'alpha_not_cancelled_upstream': 'Tool call interrupted' not in upstream['alpha_final_plain'],
        'alpha_not_cancelled_blood': 'Tool call interrupted' not in blood['alpha_final_plain'],
    }
    reports = {}
    for name in ('running', 'cancel', 'beta_after', 'alpha_final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove cancellation is routed to the visible busy session without cancelling a hidden concurrent session, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 with the deterministic local mock provider. Each side creates alpha and beta, starts sleep-3 foreground bash turns in both sessions concurrently, cancels beta with the upstream two-Escape gesture, lets hidden alpha finish, and switches back to alpha. Captures compare canonical terminal cells plus SGR state with dynamic durations normalized.',
        'scope_limitations': ['Covers two concurrent foreground bash turns and one visible cancellation at 100x30. It does not exercise cancellation during streaming text before tool start, permission prompts, queued prompts, more than two sessions, process exit while busy, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-session-concurrent-cancel-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
