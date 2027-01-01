#!/usr/bin/env python3
"""Paired physical proof for two concurrently hidden tool-running sessions."""
import hashlib, json, pathlib, shutil, sqlite3, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import capture_sgr
from tui_queue_report_unicode import compare_exact_rows
from tui_session_switch_busy import picker_select, terminal_rows, UPSTREAM_SHA
from tui_queue_expanded import plain_terminal


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def mask_dynamic_duration_width(cells):
    plain = ''.join(ch for ch, _style in cells)
    out = list(cells)
    for token, width in (('(took=', 7), ('Running ', 8)):
        start = plain.find(token)
        if start >= 0:
            first = start + len(token)
            for col in range(first, min(len(out), first + width)):
                out[col] = (' ', {})
    return out


def normalized_terminal_rows(raw, rows):
    return [mask_dynamic_duration_width(row) for row in terminal_rows(raw, rows)]


def rewrite_titles3(data, side):
    titles = ('alpha session', 'beta session', 'gamma session')
    if side == 'upstream':
        con = sqlite3.connect(data / 'crush.db')
        rows = list(con.execute('select id from sessions order by created_at, rowid'))
        if len(rows) != 3:
            con.close()
            raise RuntimeError(f'expected three upstream sessions, got {len(rows)}')
        for title, (session_id,) in zip(titles, rows):
            con.execute('update sessions set title=? where id=?', (title, session_id))
        con.commit(); con.close()
    else:
        metas = sorted((data / 'sessions').glob('*/session.json'), key=lambda path: json.loads(path.read_text()).get('created_unix_ms', 0))
        if len(metas) != 3:
            raise RuntimeError(f'expected three Blood sessions, got {len(metas)}')
        for title, path in zip(titles, metas):
            meta = json.loads(path.read_text())
            meta['title'] = title
            path.write_text(json.dumps(meta))


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f'hiddenmulti{side}', global_data=root / f'global-{side}')
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        for prompt, token in (('streamone', 'stream-token-one'), ('streamtwo', 'stream-token-two'), ('streamthree', 'stream-token-three')):
            bp.type_prompt(session, prompt)
            if not bp.wait_token(session, token, timeout=7)[0]:
                raise RuntimeError(side + ' setup prompt did not complete: ' + prompt)
            time.sleep(0.3)
            if prompt != 'streamthree':
                bp.send(session, 'C-n')
                time.sleep(0.35)
        time.sleep(0.45)
        rewrite_titles3(data, side)

        picker_select(session, 'alpha session')
        bp.type_prompt(session, 'toolhiddensessalpha')
        picker_select(session, 'gamma session')
        bp.type_prompt(session, 'toolhiddensessgamma')
        picker_select(session, 'beta session')
        time.sleep(0.4)
        beta_hidden_raw = capture_sgr(session, out_dir / f'{side}-beta-hidden.sgr.txt')
        picker_select(session, 'alpha session')
        time.sleep(0.2)
        alpha_mid_raw = capture_sgr(session, out_dir / f'{side}-alpha-mid.sgr.txt')
        bp.type_prompt(session, 'streamfour')
        if not bp.wait_text(session, 'clear queue', timeout=4)[0]:
            raise RuntimeError(side + ' alpha queued prompt did not settle in server queue')
        time.sleep(0.15)
        alpha_queued_raw = capture_sgr(session, out_dir / f'{side}-alpha-queued.sgr.txt')
        bp.send(session, 'Escape')
        time.sleep(0.4)
        alpha_queue_cleared_raw = capture_sgr(session, out_dir / f'{side}-alpha-queue-cleared.sgr.txt')
        picker_select(session, 'gamma session')
        if not bp.wait_text(session, 'Running ', timeout=3)[0]:
            raise RuntimeError(side + ' gamma running restoration missing')
        gamma_mid_raw = capture_sgr(session, out_dir / f'{side}-gamma-mid.sgr.txt')
        if not bp.wait_text(session, 'hidden-final-gamma', timeout=14)[0]:
            raise RuntimeError(side + ' gamma hidden tool turn did not finish')
        time.sleep(0.45)
        gamma_final_raw = capture_sgr(session, out_dir / f'{side}-gamma-final.sgr.txt')
        picker_select(session, 'alpha session')
        if not bp.wait_text(session, 'Running ', timeout=4)[0]:
            raise RuntimeError(side + ' alpha adopted running restoration missing')
        alpha_adopted_raw = capture_sgr(session, out_dir / f'{side}-alpha-adopted.sgr.txt')
        if not bp.wait_text(session, 'hidden-final-alpha', timeout=8)[0]:
            raise RuntimeError(side + ' alpha hidden final missing after return')
        time.sleep(0.35)
        alpha_final_raw = capture_sgr(session, out_dir / f'{side}-alpha-final.sgr.txt')
        rows = list(range(3, 30))
        result = {}
        for name, raw in (
            ('beta_hidden', beta_hidden_raw), ('alpha_mid', alpha_mid_raw), ('alpha_queued', alpha_queued_raw), ('alpha_queue_cleared', alpha_queue_cleared_raw), ('gamma_mid', gamma_mid_raw),
            ('gamma_final', gamma_final_raw), ('alpha_adopted', alpha_adopted_raw), ('alpha_final', alpha_final_raw),
        ):
            result[name + '_rows'] = normalized_terminal_rows(raw, rows)
            result[name + '_plain'] = plain_terminal(raw)
        return result
    finally:
        subprocess.run(['tmux', 'kill-session', '-t', session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_session_hidden_multi.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='session-hidden-multi-proof-'))
    out_dir = pathlib.Path('docs/ux/session-hidden-multi')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    bp.BenchHandler.close_times = {}
    bp.BenchHandler.drop_attempts = {}
    bp.BenchHandler.request_count = 0
    bp.BenchHandler.agent_count = 0
    bp.BenchHandler.request_models = []
    bp.BenchHandler.tool_prompt_delays = {'toolhiddensessalpha': 2, 'toolhiddensessgamma': 2}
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
        'beta_hides_alpha_tool_upstream': 'benchmark hidden session alpha' not in upstream['beta_hidden_plain'],
        'beta_hides_alpha_tool_blood': 'benchmark hidden session alpha' not in blood['beta_hidden_plain'],
        'beta_hides_gamma_tool_upstream': 'benchmark hidden session gamma' not in upstream['beta_hidden_plain'],
        'beta_hides_gamma_tool_blood': 'benchmark hidden session gamma' not in blood['beta_hidden_plain'],
        'alpha_restored_upstream': 'benchmark hidden session alpha' in upstream['alpha_mid_plain'],
        'alpha_restored_blood': 'benchmark hidden session alpha' in blood['alpha_mid_plain'],
        'alpha_excludes_gamma_upstream': 'benchmark hidden session gamma' not in upstream['alpha_mid_plain'],
        'alpha_excludes_gamma_blood': 'benchmark hidden session gamma' not in blood['alpha_mid_plain'],
        'alpha_non_owner_hides_running_upstream': 'Running ' not in upstream['alpha_mid_plain'],
        'alpha_non_owner_hides_running_blood': 'Running ' not in blood['alpha_mid_plain'],
        'alpha_queue_pill_upstream': '1 Queued' in upstream['alpha_queued_plain'],
        'alpha_queue_pill_blood': '1 Queued' in blood['alpha_queued_plain'],
        'alpha_queued_non_owner_hides_running_upstream': 'Running ' not in upstream['alpha_queued_plain'],
        'alpha_queued_non_owner_hides_running_blood': 'Running ' not in blood['alpha_queued_plain'],
        'alpha_queue_cleared_upstream': '1 Queued' not in upstream['alpha_queue_cleared_plain'],
        'alpha_queue_cleared_blood': '1 Queued' not in blood['alpha_queue_cleared_plain'],
        'alpha_queue_cleared_still_hides_running_upstream': 'Running ' not in upstream['alpha_queue_cleared_plain'],
        'alpha_queue_cleared_still_hides_running_blood': 'Running ' not in blood['alpha_queue_cleared_plain'],
        'gamma_restored_upstream': 'benchmark hidden session gamma' in upstream['gamma_mid_plain'],
        'gamma_restored_blood': 'benchmark hidden session gamma' in blood['gamma_mid_plain'],
        'gamma_excludes_alpha_upstream': 'benchmark hidden session alpha' not in upstream['gamma_mid_plain'],
        'gamma_excludes_alpha_blood': 'benchmark hidden session alpha' not in blood['gamma_mid_plain'],
        'gamma_final_completed_upstream': 'hidden-final-gamma' in upstream['gamma_final_plain'],
        'gamma_final_completed_blood': 'hidden-final-gamma' in blood['gamma_final_plain'],
        'alpha_adopted_running_upstream': 'Running ' in upstream['alpha_adopted_plain'],
        'alpha_adopted_running_blood': 'Running ' in blood['alpha_adopted_plain'],
        'alpha_final_completed_upstream': 'hidden-final-alpha' in upstream['alpha_final_plain'],
        'alpha_final_completed_blood': 'hidden-final-alpha' in blood['alpha_final_plain'],
    }
    reports = {}
    for name in ('beta_hidden', 'alpha_mid', 'alpha_queued', 'alpha_queue_cleared', 'gamma_mid', 'gamma_final', 'alpha_adopted', 'alpha_final'):
        compare_exact_rows(comparisons, reports, name + '_row', upstream[name + '_rows'], blood[name + '_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove concurrent hidden tool lifecycle state for two non-visible sessions against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 with the deterministic local mock provider. Alpha starts a delayed fourteen-second foreground bash call and gamma then starts a delayed six-second foreground bash call; both are hidden behind beta, focus returns to alpha and gamma while both are running (waiting only for gamma, the latest client-owned turn; alpha is the non-owning hidden turn and therefore must not show the Running timer). A streamfour prompt is then queued behind alpha and must not take ownership; after it is cleared with Escape, gamma completes visibly while alpha remains active, alpha is reopened and must adopt the running timer after gamma completion, and alpha reaches its final transcript. Captures compare canonical terminal cells plus SGR state with dynamic placeholders normalized and fixed-width wall-clock duration fields masked.',
        'scope_limitations': ['Covers two hidden sessions plus one idle visible session at 100x30, one no-output foreground bash call per hidden session, with unequal durations so ownership returns to alpha. It does not cover streamed input, stdout/stderr progress, permissions, nested/multiple/parallel tools within one session, cancellation, process restart recovery, more than two hidden sessions, narrow widths/themes, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-session-hidden-multi-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
