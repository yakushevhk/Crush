#!/usr/bin/env python3
"""Paired physical proof for restoring a hidden in-progress stream on session switch."""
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
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'hiddenstream{side}', global_data=root / f'global-{side}')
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
        bp.type_prompt(session, 'hiddenstream')
        if not bp.wait_text(session, 'hidden-alpha-one', timeout=5)[0]:
            raise RuntimeError(side + ' first hidden-stream token missing')
        picker_select(session, 'beta session')
        time.sleep(0.2)
        beta_hidden_raw = capture_sgr(session, out_dir / f'{side}-beta-hidden.sgr.txt')
        picker_select(session, 'alpha session')
        time.sleep(0.2)
        alpha_mid_raw = capture_sgr(session, out_dir / f'{side}-alpha-mid.sgr.txt')
        bp.BenchHandler.hiddenstream_release = True
        if not bp.wait_text(session, 'hidden-alpha-final', timeout=8)[0]:
            raise RuntimeError(side + ' hidden stream did not finish')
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
        raise SystemExit('usage: tui_session_hidden_stream.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='session-hidden-stream-proof-'))
    out_dir = pathlib.Path('docs/ux/session-hidden-stream')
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
        bp.BenchHandler.hiddenstream_release = False
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        bp.BenchHandler.hiddenstream_release = False
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    comparisons = {
        'beta_hides_alpha_stream_upstream': 'hidden-alpha-two' not in upstream['beta_hidden_plain'],
        'beta_hides_alpha_stream_blood': 'hidden-alpha-two' not in blood['beta_hidden_plain'],
        'restored_first_chunk_upstream': 'hidden-alpha-one' in upstream['alpha_mid_plain'],
        'restored_first_chunk_blood': 'hidden-alpha-one' in blood['alpha_mid_plain'],
        'restored_hidden_chunk_upstream': 'hidden-alpha-two' in upstream['alpha_mid_plain'],
        'restored_hidden_chunk_blood': 'hidden-alpha-two' in blood['alpha_mid_plain'],
        'future_chunk_not_yet_visible_upstream': 'hidden-alpha-three' not in upstream['alpha_mid_plain'],
        'future_chunk_not_yet_visible_blood': 'hidden-alpha-three' not in blood['alpha_mid_plain'],
        'final_completed_upstream': 'hidden-alpha-final' in upstream['alpha_final_plain'],
        'final_completed_blood': 'hidden-alpha-final' in blood['alpha_final_plain'],
    }
    reports = {}
    for name in ('beta_hidden', 'alpha_mid', 'alpha_final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove a text stream that advances while its session is hidden is restored when switching back before completion, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 with the deterministic local mock provider. Alpha starts a timed four-chunk text stream, the fixture switches to beta before the second chunk, switches back after the second chunk, and uses a mock-provider release gate so the third chunk cannot race the alpha-midstream capture. Captures compare canonical terminal cells plus SGR state with dynamic placeholders/durations normalized.',
        'scope_limitations': ['Covers one ordinary text stream in one hidden session at 100x30. It does not cover hidden tool progress/results, streaming markdown constructs, plan or compaction streams, cancellation, switching away a second time, process restart recovery, multiple hidden sessions, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-session-hidden-stream-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
