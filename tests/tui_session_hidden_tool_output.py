#!/usr/bin/env python3
"""Paired physical proof for restoring output from a tool call that starts and finishes while its session is hidden."""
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


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'hiddenout{side}', global_data=root / f'global-{side}')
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
        bp.type_prompt(session, 'toolhiddenout')
        picker_select(session, 'beta session')
        time.sleep(0.2)
        beta_hidden_raw = capture_sgr(session, out_dir / f'{side}-beta-hidden.sgr.txt')
        time.sleep(5.8)
        picker_select(session, 'alpha session')
        time.sleep(0.2)
        alpha_mid_raw = capture_sgr(session, out_dir / f'{side}-alpha-mid.sgr.txt')
        if not bp.wait_text(session, 'hidden-final-out-alpha', timeout=10)[0]:
            raise RuntimeError(side + ' hidden tool turn did not finish')
        time.sleep(0.45)
        alpha_final_raw = capture_sgr(session, out_dir / f'{side}-alpha-final.sgr.txt')
        rows = list(range(3, 30))
        return {
            'beta_hidden_rows': terminal_rows(beta_hidden_raw, rows),
            'alpha_mid_rows': terminal_rows(alpha_mid_raw, rows),
            'alpha_final_rows': terminal_rows(alpha_final_raw, rows),
            'beta_hidden_plain': plain_terminal(beta_hidden_raw),
            'alpha_mid_plain': plain_terminal(alpha_mid_raw),
            'alpha_final_plain': plain_terminal(alpha_final_raw),
        }
    finally:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_session_hidden_tool.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='session-hidden-tool-proof-'))
    out_dir = pathlib.Path('docs/ux/session-hidden-tool-output')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    bp.BenchHandler.close_times = {}
    bp.BenchHandler.drop_attempts = {}
    bp.BenchHandler.request_count = 0
    bp.BenchHandler.agent_count = 0
    bp.BenchHandler.request_models = []
    bp.BenchHandler.tool_prompt_delays = {'toolhiddenout': 2, 'hidden-final-out-alpha': 3}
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
        'beta_hides_alpha_tool_upstream': 'benchmark hidden output bash' not in upstream['beta_hidden_plain'],
        'beta_hides_alpha_tool_blood': 'benchmark hidden output bash' not in blood['beta_hidden_plain'],
        'restored_tool_card_upstream': 'benchmark hidden output bash' in upstream['alpha_mid_plain'],
        'restored_tool_card_blood': 'benchmark hidden output bash' in blood['alpha_mid_plain'],
        'restored_finished_title_upstream': '(took=' in upstream['alpha_mid_plain'],
        'restored_finished_title_blood': '(took=' in blood['alpha_mid_plain'],
        'restored_hidden_output_upstream': any(line.strip() == 'hidden-output' for line in upstream['alpha_mid_plain'].splitlines()),
        'restored_hidden_output_blood': any(line.strip() == 'hidden-output' for line in blood['alpha_mid_plain'].splitlines()),
        'restored_turn_timer_upstream': re.search(r'^   \S{15} \d+s$', upstream['alpha_mid_plain'], re.M) is not None,
        'restored_turn_timer_blood': re.search(r'^   \S{15} \d+s$', blood['alpha_mid_plain'], re.M) is not None,
        'final_completed_upstream': 'hidden-final-out-alpha' in upstream['alpha_final_plain'],
        'final_completed_blood': 'hidden-final-out-alpha' in blood['alpha_final_plain'],
    }
    reports = {}
    for name in ('beta_hidden', 'alpha_mid', 'alpha_final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove output from a foreground bash tool that starts and finishes entirely while its session is hidden is restored when switching back before the turn final, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 with the deterministic local mock provider. The provider delays ToolStart for two seconds so alpha switches to beta first, runs a hidden six-second foreground bash call that prints one short ASCII line, delays the continuation for three seconds, then returns to alpha before the final. Captures compare canonical terminal cells plus SGR state with dynamic placeholders/durations normalized.',
        'scope_limitations': ['Covers one foreground bash call with one short ASCII stdout line in one hidden session at 100x30, with ToolStart and ToolEnd occurring entirely hidden and returning before the assistant final. It does not cover stderr combination, truncation/tailing, live progress before completion, tool input streaming, permission waits, nested tools, multiple tools, cancellation, process restart recovery, multiple hidden sessions, repeated focus switching, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-session-hidden-tool-output-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
