#!/usr/bin/env python3
"""Paired physical proof for repeated focus switching around one hidden running tool."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import capture_sgr
from tui_queue_report_unicode import compare_exact_rows
from tui_session_switch_busy import rewrite_titles, picker_select, terminal_rows, UPSTREAM_SHA
from tui_queue_expanded import plain_terminal


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'hiddenrepeat{side}', global_data=root / f'global-{side}')
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'streamone')
        if not bp.wait_token(session, 'stream-token-one', timeout=7)[0]:
            raise RuntimeError(side + ' first prompt did not complete')
        time.sleep(0.3)
        bp.send(session, 'C-n')
        time.sleep(0.35)
        bp.type_prompt(session, 'streamtwo')
        if not bp.wait_token(session, 'stream-token-two', timeout=7)[0]:
            raise RuntimeError(side + ' second prompt did not complete')
        time.sleep(0.45)
        rewrite_titles(data, side)

        picker_select(session, 'alpha session')
        bp.type_prompt(session, 'toolhiddenrepeat')
        picker_select(session, 'beta session')
        time.sleep(1.0)
        beta_hidden_raw = capture_sgr(session, out_dir / f'{side}-beta-hidden.sgr.txt')
        picker_select(session, 'alpha session')
        time.sleep(0.2)
        alpha_mid1_raw = capture_sgr(session, out_dir / f'{side}-alpha-mid1.sgr.txt')
        picker_select(session, 'beta session')
        time.sleep(0.2)
        beta_repeat_raw = capture_sgr(session, out_dir / f'{side}-beta-repeat.sgr.txt')
        picker_select(session, 'alpha session')
        time.sleep(0.2)
        alpha_mid2_raw = capture_sgr(session, out_dir / f'{side}-alpha-mid2.sgr.txt')
        if not bp.wait_text(session, 'hidden-final-repeat-alpha', timeout=12)[0]:
            raise RuntimeError(side + ' repeated hidden tool turn did not finish')
        time.sleep(0.45)
        alpha_final_raw = capture_sgr(session, out_dir / f'{side}-alpha-final.sgr.txt')
        rows = list(range(3, 30))
        return {
            'beta_hidden_rows': terminal_rows(beta_hidden_raw, rows),
            'alpha_mid1_rows': terminal_rows(alpha_mid1_raw, rows),
            'beta_repeat_rows': terminal_rows(beta_repeat_raw, rows),
            'alpha_mid2_rows': terminal_rows(alpha_mid2_raw, rows),
            'alpha_final_rows': terminal_rows(alpha_final_raw, rows),
            'beta_hidden_plain': plain_terminal(beta_hidden_raw),
            'alpha_mid1_plain': plain_terminal(alpha_mid1_raw),
            'beta_repeat_plain': plain_terminal(beta_repeat_raw),
            'alpha_mid2_plain': plain_terminal(alpha_mid2_raw),
            'alpha_final_plain': plain_terminal(alpha_final_raw),
        }
    finally:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_session_hidden_tool_repeat.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='session-hidden-tool-repeat-proof-'))
    out_dir = pathlib.Path('docs/ux/session-hidden-tool-repeat')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    bp.BenchHandler.close_times = {}
    bp.BenchHandler.drop_attempts = {}
    bp.BenchHandler.request_count = 0
    bp.BenchHandler.agent_count = 0
    bp.BenchHandler.request_models = []
    bp.BenchHandler.tool_prompt_delays = {'toolhiddenrepeat': 2}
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
        'beta_hides_alpha_tool_upstream': 'benchmark hidden repeat bash' not in upstream['beta_hidden_plain'],
        'beta_hides_alpha_tool_blood': 'benchmark hidden repeat bash' not in blood['beta_hidden_plain'],
        'first_restore_tool_card_upstream': 'benchmark hidden repeat bash' in upstream['alpha_mid1_plain'],
        'first_restore_tool_card_blood': 'benchmark hidden repeat bash' in blood['alpha_mid1_plain'],
        'beta_repeat_hides_alpha_tool_upstream': 'benchmark hidden repeat bash' not in upstream['beta_repeat_plain'],
        'beta_repeat_hides_alpha_tool_blood': 'benchmark hidden repeat bash' not in blood['beta_repeat_plain'],
        'second_restore_tool_card_upstream': 'benchmark hidden repeat bash' in upstream['alpha_mid2_plain'],
        'second_restore_tool_card_blood': 'benchmark hidden repeat bash' in blood['alpha_mid2_plain'],
        'second_restore_running_upstream': 'Running ' in upstream['alpha_mid2_plain'],
        'second_restore_running_blood': 'Running ' in blood['alpha_mid2_plain'],
        'final_completed_upstream': 'hidden-final-repeat-alpha' in upstream['alpha_final_plain'],
        'final_completed_blood': 'hidden-final-repeat-alpha' in blood['alpha_final_plain'],
    }
    reports = {}
    for name in ('beta_hidden', 'alpha_mid1', 'beta_repeat', 'alpha_mid2', 'alpha_final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove repeated focus switching around one long-running hidden foreground bash tool against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 with the deterministic local mock provider. The provider delays ToolStart for two seconds so alpha switches to beta first. The fixture returns to alpha, switches away a second time, returns again before the ten-second tool finishes, and compares hidden/restored/final captures. Captures compare canonical terminal cells plus SGR state with dynamic placeholders/durations normalized.',
        'scope_limitations': ['Covers one no-output foreground bash call in one hidden session at 100x30 and two returns to the owning session. It does not cover streamed input, stdout/stderr progress, permission waits, nested/multiple/parallel tools, cancellation, process restart recovery, multiple hidden sessions, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-session-hidden-tool-repeat-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
