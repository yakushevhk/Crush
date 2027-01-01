#!/usr/bin/env python3
"""Paired physical proof for permission-approved running bash tool timer/output lifecycle."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_tool_wire as cw
import coder_anthropic_stream_lifecycle as lifecycle
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import parse_cells

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def terminal_rows(raw, rows):
    lines = raw.splitlines()
    return [parse_cells(lines[row]) if row < len(lines) else [] for row in rows]


def normalize_digits(cells):
    return [('0' if ch.isdigit() else ch, style) for ch, style in cells]


def plain_row(cells):
    return ''.join(ch for ch, _ in cells).rstrip()


class RunningHandler(BaseHTTPRequestHandler):
    payloads = []
    errors = []
    tool_requests = 0
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get('content-length', '0'))))
            with type(self).lock:
                type(self).payloads.append(payload)
                if payload.get('tools'):
                    type(self).tool_requests += 1
                    tool_index = type(self).tool_requests
                else:
                    tool_index = 0
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.end_headers()
            if not payload.get('tools'):
                self.wfile.write(cw.text_stream('title'))
                return
            if tool_index == 1:
                pieces = [
                    cw.message_start(),
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':'toolu_running_bash','name':'bash','input':{}}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'{"command":"sleep 4","description":"Sleep"}'}}),
                    cw.event({'type':'content_block_stop','index':0}),
                    cw.event({'type':'message_delta','delta':{'stop_reason':'tool_use'},'usage':{'output_tokens':5}}),
                    cw.event({'type':'message_stop'}),
                ]
                for raw in pieces:
                    self.wfile.write(raw)
                    self.wfile.flush()
                    time.sleep(0.025)
                return
            self.wfile.write(cw.text_stream('done'))
        except Exception as exc:
            type(self).errors.append(repr(exc))
            try:
                self.send_response(500)
                self.end_headers()
            except Exception:
                pass


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 80, 24, 'bashrunning' + side, global_data=root / f'global-{side}')
    with RunningHandler.lock:
        start_count = len(RunningHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.send(session, 'x')
        time.sleep(0.1)
        bp.send(session, 'Enter')
        prompt_seen, prompt_wait, _ = bp.wait_text(session, 'Permission Required', timeout=4)
        if not prompt_seen:
            raise RuntimeError(side + ' permission prompt missing')
        prompt_raw = capture_sgr(session, out_dir / f'{side}-permission-prompt.sgr.txt')
        time.sleep(1.0)
        approval_started = time.monotonic()
        bp.send(session, 'Enter')
        running_seen, running_wait, _ = bp.wait_text(session, 'Running ', timeout=3)
        if not running_seen:
            raise RuntimeError(side + ' running timer missing after approval')
        early_raw = capture_sgr(session, out_dir / f'{side}-approved-running-early.sgr.txt')
        took_seen, took_wait, _ = bp.wait_text(session, '(took=', timeout=4)
        if not took_seen:
            raise RuntimeError(side + ' live took missing after approval')
        late_raw = capture_sgr(session, out_dir / f'{side}-approved-running-late.sgr.txt')
        final_seen, final_wait, _ = bp.wait_text(session, 'done', timeout=5)
        finished_monotonic = time.monotonic()
        time.sleep(0.3)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        with RunningHandler.lock:
            payloads = list(RunningHandler.payloads[start_count:])
        return {
            'prompt_wait_seconds': prompt_wait,
            'approval_to_done_wall_seconds': finished_monotonic - approval_started,
            'running_wait_seconds': running_wait,
            'took_wait_seconds': took_wait,
            'final_seen': final_seen,
            'final_wait_seconds': final_wait,
            'prompt_rows': terminal_rows(prompt_raw, list(range(3,21))),
            'early_rows': terminal_rows(early_raw, [3,4,5,6,7,8,9]),
            'late_rows': terminal_rows(late_raw, [3,4,5,6,7,8,9]),
            'final_rows': terminal_rows(final_raw, [3,4,5,6,7,8,9,10,11]),
            'prompt_plain': prompt_raw,
            'early_plain': early_raw,
            'late_plain': late_raw,
            'final_plain': final_raw,
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows, digit_rows=()):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        if index in digit_rows:
            up = normalize_digits(up)
            blood = normalize_digits(blood)
        cmp = compare_rows(up, blood)
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def running_shape(rows):
    header = plain_row(rows[2])
    running = plain_row(rows[6])
    return {
        'header': header.startswith('   ● Bash Sleep'),
        'command': plain_row(rows[4]) == '     sleep 4',
        'running': running.startswith('   Running ') and running.endswith('s...'),
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_bash_permission_running.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='bash-running-proof-'))
    out_dir = pathlib.Path('docs/ux/bash-permission-running')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    RunningHandler.payloads = []
    RunningHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), RunningHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        RunningHandler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        RunningHandler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    comparisons = {
        'server_errors_empty': not RunningHandler.errors,
        'permission_prompt_visible_upstream': upstream['prompt_wait_seconds'] < 4,
        'permission_prompt_visible_blood': blood['prompt_wait_seconds'] < 4,
        'running_after_approval_upstream': upstream['running_wait_seconds'] < 3,
        'running_after_approval_blood': blood['running_wait_seconds'] < 3,
        'final_visible_upstream': upstream['final_seen'],
        'final_visible_blood': blood['final_seen'],
        'early_shape_upstream': all(running_shape(upstream['early_rows']).values()),
        'early_shape_blood': all(running_shape(blood['early_rows']).values()),
        'late_shape_upstream': all(running_shape(upstream['late_rows']).values()),
        'late_shape_blood': all(running_shape(blood['late_rows']).values()),
        'early_took_absent_upstream': '(took=' not in plain_row(upstream['early_rows'][2]),
        'early_took_absent_blood': '(took=' not in plain_row(blood['early_rows'][2]),
        'late_live_took_upstream': '(took=' in plain_row(upstream['late_rows'][2]),
        'late_live_took_blood': '(took=' in plain_row(blood['late_rows'][2]),
        'running_replaces_permission_wait_upstream': 'Requesting permission' not in upstream['early_plain'] and 'Requesting permission' not in upstream['late_plain'],
        'running_replaces_permission_wait_blood': 'Requesting permission' not in blood['early_plain'] and 'Requesting permission' not in blood['late_plain'],
        'final_took_4s_upstream': '(took=4s)' in plain_row(upstream['final_rows'][2]),
        'final_took_4s_blood': '(took=4s)' in plain_row(blood['final_rows'][2]),
        'empty_output_suppressed_upstream': 'no output' not in upstream['final_plain'],
        'empty_output_suppressed_blood': 'no output' not in blood['final_plain'],
        'two_tool_payloads_each': len(upstream['payloads']) == 2 and len(blood['payloads']) == 2,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 2,
    }
    reports = {}
    up_prompt_dialog = [row[16:64] for row in upstream['prompt_rows']]
    blood_prompt_dialog = [row[16:64] for row in blood['prompt_rows']]
    compare_exact_rows(comparisons, reports, 'prompt_row', up_prompt_dialog, blood_prompt_dialog, digit_rows=tuple(range(18)))
    compare_exact_rows(comparisons, reports, 'early_row', upstream['early_rows'], blood['early_rows'], digit_rows=(2,6))
    compare_exact_rows(comparisons, reports, 'late_row', upstream['late_rows'], blood['late_rows'], digit_rows=(2,6))
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'], digit_rows=(2,8))
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove fullscreen running bash tool state, live timers, and empty-output rendering after explicit Allow-once approval against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x24 with a deterministic loopback Anthropic SSE server. The model calls bash with `sleep 4`; no safe-command rule exists, so both interfaces first show the permission dialog. The harness approves with Enter, then captures the first visible post-approval Running state, a later state after the two-second tool timer threshold, and the completed turn. Canonical terminal cells plus SGR are compared with only clock/duration digits normalized. The permission-prompt comparison is cropped to the dialog rectangle so random editor placeholder wording beneath the overlay is outside the compared cells; machine-specific project paths are outside the compared rows.',
        'scope_limitations': ['Covers one explicitly approved foreground bash command at 80x24. Other permission decision modes, non-bash live took headers, background jobs, live stdout streaming, cancellation, output-bearing bash bodies, multi-tool concurrent execution, resize/narrow/light themes, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {k:v for k,v in upstream.items() if k not in ('early_rows','late_rows','final_rows','payloads')},
        'blood': {k:v for k,v in blood.items() if k not in ('early_rows','late_rows','final_rows','payloads')},
        'upstream_payloads': up_payloads,
        'blood_payloads': blood_payloads,
        'row_canonical': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    path = pathlib.Path('docs/ux/tui-bash-permission-running-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k,v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
