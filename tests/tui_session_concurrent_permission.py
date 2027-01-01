#!/usr/bin/env python3
"""Paired physical proof that concurrent permission answers reach the owning worker."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import capture_sgr
from tui_queue_report_unicode import compare_exact_rows
from tui_session_switch_busy import rewrite_titles, picker_select, terminal_rows, UPSTREAM_SHA
from tui_queue_expanded import plain_terminal


def wait_permission_dialog(session, command, timeout=7.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        text = bp.capture(session)
        if 'Permission Required' in text and command in text:
            return True
        time.sleep(0.01)
    return False


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'concperm{side}', global_data=root / f'global-{side}')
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
        bp.type_prompt(session, 'toolalpha')
        # Alpha's tool response is delayed by the mock server. Switch before its
        # permission request arrives so alpha is hidden while it enters the wait.
        picker_select(session, 'beta session')
        bp.type_prompt(session, 'toolbeta')
        if not wait_permission_dialog(session, 'printf tool-complete-alpha', timeout=7):
            raise RuntimeError(side + ' hidden alpha permission prompt missing')
        # Permission dialogs deliberately absorb keystrokes during upstream's input grace window.
        time.sleep(1.0)
        alpha_permission_raw = capture_sgr(session, out_dir / f'{side}-alpha-permission.sgr.txt')
        bp.send(session, 'Enter')
        if not wait_permission_dialog(session, 'printf tool-complete-beta', timeout=7):
            raise RuntimeError(side + ' queued beta permission prompt missing')
        time.sleep(1.0)
        beta_permission_raw = capture_sgr(session, out_dir / f'{side}-beta-permission.sgr.txt')
        bp.send(session, 'Enter')
        if not bp.wait_text(session, 'tool-final-beta', timeout=8)[0]:
            raise RuntimeError(side + ' beta permission answer did not complete beta')
        time.sleep(0.45)
        done_raw = capture_sgr(session, out_dir / f'{side}-beta-done.sgr.txt')
        picker_select(session, 'alpha session')
        if not bp.wait_text(session, 'tool-final-alpha', timeout=7)[0]:
            raise RuntimeError(side + ' hidden alpha answer did not complete alpha')
        time.sleep(0.35)
        alpha_done_raw = capture_sgr(session, out_dir / f'{side}-alpha-done.sgr.txt')
        rows = list(range(3, 30))
        return {
            'alpha_permission_rows': terminal_rows(alpha_permission_raw, rows),
            'beta_permission_rows': terminal_rows(beta_permission_raw, rows),
            'done_rows': terminal_rows(done_raw, rows),
            'alpha_done_rows': terminal_rows(alpha_done_raw, rows),
            'alpha_permission_plain': plain_terminal(alpha_permission_raw),
            'beta_permission_plain': plain_terminal(beta_permission_raw),
            'done_plain': plain_terminal(done_raw),
            'alpha_done_plain': plain_terminal(alpha_done_raw),
        }
    finally:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_session_concurrent_permission.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='session-concurrent-permission-proof-'))
    out_dir = pathlib.Path('docs/ux/session-concurrent-permission')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    bp.BenchHandler.close_times = {}
    bp.BenchHandler.drop_attempts = {}
    bp.BenchHandler.request_count = 0
    bp.BenchHandler.agent_count = 0
    bp.BenchHandler.request_models = []
    bp.BenchHandler.chat_payloads = []
    bp.BenchHandler.tool_prompt_delays = {'toolalpha': 3.0, 'toolbeta': 2.0}
    server = ThreadingHTTPServer(('127.0.0.1', 0), bp.BenchHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        bp.BenchHandler.tool_prompt_delays = {}
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    comparisons = {
        'alpha_permission_visible_upstream': 'tool-complete-alpha' in upstream['alpha_permission_plain'],
        'alpha_permission_visible_blood': 'tool-complete-alpha' in blood['alpha_permission_plain'],
        'alpha_hides_beta_prompt_upstream': 'tool-complete-beta' not in upstream['alpha_permission_plain'],
        'alpha_hides_beta_prompt_blood': 'tool-complete-beta' not in blood['alpha_permission_plain'],
        'beta_permission_visible_upstream': 'tool-complete-beta' in upstream['beta_permission_plain'],
        'beta_permission_visible_blood': 'tool-complete-beta' in blood['beta_permission_plain'],
        'beta_completed_upstream': 'tool-final-beta' in upstream['done_plain'],
        'beta_completed_blood': 'tool-final-beta' in blood['done_plain'],
        'alpha_not_in_beta_upstream': 'tool-final-alpha' not in upstream['done_plain'],
        'alpha_not_in_beta_blood': 'tool-final-alpha' not in blood['done_plain'],
        'alpha_completed_upstream': 'tool-final-alpha' in upstream['alpha_done_plain'],
        'alpha_completed_blood': 'tool-final-alpha' in blood['alpha_done_plain'],
    }
    reports = {}
    for name in ('alpha_permission', 'beta_permission', 'done', 'alpha_done'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove concurrent permission prompts are serialized in arrival order and each answer is routed to the owning worker/session, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 with the deterministic local mock provider. Alpha receives a delayed bash permission request only after becoming hidden. Beta then receives its own delayed permission request while alpha is still waiting. The proof answers alpha first, verifies that beta queued prompt appears next, answers beta, verifies beta completes without producing alpha output in the beta transcript, and switches back to alpha to verify the hidden alpha answer completed. Captures compare canonical terminal cells plus SGR state with dynamic durations normalized.',
        'scope_limitations': ['Covers one hidden alpha permission and one beta permission serialized in arrival order at 100x30, including hidden alpha completion after switching back. It does not exercise deny/session-wide buttons, cancellation of permission waits, switching while a dialog is already open, more than two sessions, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-session-concurrent-permission-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
