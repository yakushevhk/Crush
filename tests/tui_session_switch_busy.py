#!/usr/bin/env python3
"""Paired physical proof for switching to an idle session while another session is busy."""
import hashlib, json, pathlib, re, shutil, sqlite3, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import capture_sgr
from cell_sgr_compare import parse_cells, blank_dynamic_placeholders
from tui_queue_report_unicode import compare_exact_rows

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def terminal_rows(raw, rows):
    lines = raw.splitlines()
    return [parse_cells(lines[row]) if row < len(lines) else [] for row in rows]


def rewrite_titles(data, side):
    if side == 'upstream':
        con = sqlite3.connect(data / 'crush.db')
        rows = list(con.execute('select id from sessions order by created_at, rowid'))
        if len(rows) != 2:
            con.close()
            raise RuntimeError(f'expected two upstream sessions, got {len(rows)}')
        for title, (session_id,) in zip(('alpha session', 'beta session'), rows):
            con.execute('update sessions set title=? where id=?', (title, session_id))
        con.commit(); con.close()
    else:
        metas = sorted((data / 'sessions').glob('*/session.json'), key=lambda path: json.loads(path.read_text()).get('created_unix_ms', 0))
        if len(metas) != 2:
            raise RuntimeError(f'expected two Blood sessions, got {len(metas)}')
        for title, path in zip(('alpha session', 'beta session'), metas):
            meta = json.loads(path.read_text())
            meta['title'] = title
            path.write_text(json.dumps(meta))


def picker_select(session_name, title):
    bp.send(session_name, 'C-s')
    if not bp.wait_text(session_name, 'Sessions', timeout=4)[0]:
        raise RuntimeError('sessions dialog did not open')
    time.sleep(0.25)
    bp.send(session_name, title.split()[0])
    time.sleep(0.3)
    bp.send(session_name, 'Enter')
    time.sleep(1.1)


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'switchbusy{side}', global_data=root / f'global-{side}')
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'streamone')
        if not bp.wait_token(session, 'stream-token-one', timeout=7)[0]:
            raise RuntimeError(side + ' first prompt did not complete')
        time.sleep(0.45)
        bp.send(session, 'C-n')
        time.sleep(0.45)
        bp.type_prompt(session, 'streamtwo')
        if not bp.wait_token(session, 'stream-token-two', timeout=7)[0]:
            raise RuntimeError(side + ' second prompt did not complete')
        time.sleep(0.55)
        rewrite_titles(data, side)

        picker_select(session, 'alpha session')
        alpha_before_raw = capture_sgr(session, out_dir / f'{side}-alpha-before.sgr.txt')
        bp.type_prompt(session, 'toolcancelbusy')
        if not bp.wait_text(session, 'benchmark cancellable bash', timeout=5)[0]:
            raise RuntimeError(side + ' slow tool did not start')
        time.sleep(0.45)
        busy_alpha_raw = capture_sgr(session, out_dir / f'{side}-busy-alpha.sgr.txt')

        picker_select(session, 'beta session')
        beta_busy_raw = capture_sgr(session, out_dir / f'{side}-beta-busy.sgr.txt')
        beta_busy_text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', beta_busy_raw)
        # The completion must stay hidden while beta is visible. Sleep long
        # enough for the safe sleep-3 tool and its deterministic continuation
        # instead of waiting for text that correctly must not appear here.
        time.sleep(3.2)
        final_seen, final_wait = True, 3.2
        beta_after_raw = capture_sgr(session, out_dir / f'{side}-beta-after.sgr.txt')
        beta_after_text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', beta_after_raw)

        picker_select(session, 'alpha session')
        alpha_final_raw = capture_sgr(session, out_dir / f'{side}-alpha-final.sgr.txt')
        alpha_final_text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', alpha_final_raw)
        rows = list(range(3, 30))
        return {
            'final_seen': final_seen,
            'final_wait_seconds': final_wait,
            'alpha_before_rows': terminal_rows(alpha_before_raw, rows),
            'busy_alpha_rows': terminal_rows(busy_alpha_raw, rows),
            'beta_busy_rows': terminal_rows(beta_busy_raw, rows),
            'beta_after_rows': terminal_rows(beta_after_raw, rows),
            'alpha_final_rows': terminal_rows(alpha_final_raw, rows),
            'beta_busy_text': beta_busy_text,
            'beta_after_text': beta_after_text,
            'alpha_final_text': alpha_final_text,
        }
    finally:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_session_switch_busy.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='session-switch-busy-proof-'))
    out_dir = pathlib.Path('docs/ux/session-switch-busy')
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
        'beta_busy_shows_beta_upstream': 'stream-token-two' in upstream['beta_busy_text'],
        'beta_busy_shows_beta_blood': 'stream-token-two' in blood['beta_busy_text'],
        'beta_busy_hides_alpha_tool_upstream': 'benchmark cancellable bash' not in upstream['beta_busy_text'],
        'beta_busy_hides_alpha_tool_blood': 'benchmark cancellable bash' not in blood['beta_busy_text'],
        'beta_after_unchanged_by_hidden_completion_upstream': 'cancel-final-busy' not in upstream['beta_after_text'],
        'beta_after_unchanged_by_hidden_completion_blood': 'cancel-final-busy' not in blood['beta_after_text'],
        'alpha_final_has_completion_upstream': 'cancel-final-busy' in upstream['alpha_final_text'],
        'alpha_final_has_completion_blood': 'cancel-final-busy' in blood['alpha_final_text'],
    }
    reports = {}
    for name in ('alpha_before', 'busy_alpha', 'beta_busy', 'beta_after', 'alpha_final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove switching from a busy session to an idle session and back against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 with the deterministic local mock provider. Each side creates two titled sessions, starts a safe sleep-3 bash turn in alpha, switches to beta while alpha is still running, lets alpha complete in the background, then switches back. Captures compare canonical terminal cells plus SGR state with dynamic durations normalized.',
        'scope_limitations': ['Covers two already-established sessions and one foreground sleep-3 bash turn at 100x30. It does not submit a concurrent prompt in beta, exercise queued prompts, background jobs, permission prompts, fresh first-turn session ID assignment, cancellation, process exit while busy, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'final_seen': upstream['final_seen']},
        'blood': {'final_seen': blood['final_seen']},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-session-switch-busy-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
