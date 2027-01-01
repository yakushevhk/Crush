#!/usr/bin/env python3
"""Paired physical proof for auto-approved running bash background job_output wait live-output lifecycle."""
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


def wait_stripped_line(session, text, timeout=3.0):
    start = time.time()
    while time.time() - start < timeout:
        if any(line.strip() == text for line in bp.capture(session).splitlines()):
            return True, time.time() - start
        time.sleep(0.01)
    return False, time.time() - start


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
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':'toolu_background_bash','name':'bash','input':{}}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'{"command":"python3 streamjob.py","description":"Stream job","run_in_background":true}'}}),
                    cw.event({'type':'content_block_stop','index':0}),
                    cw.event({'type':'message_delta','delta':{'stop_reason':'tool_use'},'usage':{'output_tokens':5}}),
                    cw.event({'type':'message_stop'}),
                ]
                for raw in pieces:
                    self.wfile.write(raw)
                    self.wfile.flush()
                    time.sleep(0.025)
                return
            if tool_index == 2:
                pieces = [
                    cw.message_start(),
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':'toolu_job_output','name':'job_output','input':{}}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'{"shell_id":"001","wait":true}'}}),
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
    session, _ = bp.launch(binary, side, project, data, 80, 30, 'jobwait' + side, global_data=root / f'global-{side}')
    with RunningHandler.lock:
        start_count = len(RunningHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.send(session, 'x')
        time.sleep(0.1)
        bp.send(session, 'Enter')
        running_seen, running_wait, _ = bp.wait_text(session, 'Running ', timeout=3)
        if not running_seen:
            raise RuntimeError(side + ' running timer missing')
        # Key lifecycle captures to rows whose whole stripped content is the
        # job output. That compares equivalent states rather than accidental
        # wall positions around the two-second tool-timer threshold.
        one_seen, one_wait = wait_stripped_line(session, 'job1', timeout=4)
        if not one_seen:
            raise RuntimeError(side + ' initial live output missing')
        first_raw = capture_sgr(session, out_dir / f'{side}-live-first.sgr.txt')
        two_seen, two_wait = wait_stripped_line(session, 'job2', timeout=4)
        if not two_seen:
            raise RuntimeError(side + ' second live output missing')
        job_took_seen, job_took_wait, _ = bp.wait_text(session, '(took=', timeout=3)
        if not job_took_seen:
            raise RuntimeError(side + ' live job_output took missing')
        second_raw = capture_sgr(session, out_dir / f'{side}-live-second.sgr.txt')
        # Keep the state running after the synchronized live took-bearing
        # capture, then compare the still-running viewport before the job
        # finishes.
        took_wait = 0.0
        time.sleep(1.2)
        late_raw = capture_sgr(session, out_dir / f'{side}-live-late.sgr.txt')
        final_seen, final_wait, _ = bp.wait_text(session, 'done', timeout=5)
        time.sleep(0.3)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        with RunningHandler.lock:
            payloads = list(RunningHandler.payloads[start_count:])
        return {
            'running_wait_seconds': running_wait,
            'first_output_wait_seconds': one_wait,
            'second_output_wait_seconds': two_wait,
            'took_wait_seconds': job_took_wait,
            'final_seen': final_seen,
            'final_wait_seconds': final_wait,
            'first_rows': terminal_rows(first_raw, [3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23]),
            'second_rows': terminal_rows(second_raw, [3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23]),
            'late_rows': terminal_rows(late_raw, [3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23]),
            'final_rows': terminal_rows(final_raw, [3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23]),
            'first_plain': first_raw,
            'second_plain': second_raw,
            'late_plain': late_raw,
            'final_plain': final_raw,
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows, digit_rows=()):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        if index in digit_rows or 'Running ' in plain_row(up) or '(took=' in plain_row(up) or 'via local' in plain_row(up):
            up = normalize_digits(up)
            blood = normalize_digits(blood)
        cmp = compare_rows(up, blood)
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def stripped_rows(rows):
    return [plain_row(row).strip() for row in rows]


def live_shape_first(rows):
    texts = stripped_rows(rows)
    return {
        'job_header': any('Job' in text and 'Output' in text and '001' in text for text in texts),
        'first_output': 'job1' in texts,
        'no_second_yet': 'job2' not in texts,
        'running': any(text.startswith('Running ') and text.endswith('s...') for text in texts),
    }


def live_shape_second(rows):
    texts = stripped_rows(rows)
    return {
        'job_header': any('Job' in text and 'Output' in text and '001' in text for text in texts),
        'both_outputs': 'job1' in texts and 'job2' in texts,
        'running': any(text.startswith('Running ') and text.endswith('s...') for text in texts),
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_job_output_wait.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='bash-job-output-proof-'))
    out_dir = pathlib.Path('docs/ux/bash-job-output-wait')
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
        (project / 'streamjob.py').write_text('import time\nprint(\'job1\', flush=True)\ntime.sleep(3)\nprint(\'job2\', flush=True)\ntime.sleep(2)\n')
        config = json.loads((project / 'crush.json').read_text())
        config['permissions'] = {'safe_commands': ['python3 streamjob.py']}
        (project / 'crush.json').write_text(json.dumps(config))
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
        'running_visible_upstream': upstream['running_wait_seconds'] < 3,
        'running_visible_blood': blood['running_wait_seconds'] < 3,
        'final_visible_upstream': upstream['final_seen'],
        'final_visible_blood': blood['final_seen'],
        'first_shape_upstream': all(live_shape_first(upstream['first_rows']).values()),
        'first_shape_blood': all(live_shape_first(blood['first_rows']).values()),
        'second_shape_upstream': all(live_shape_second(upstream['second_rows']).values()),
        'second_shape_blood': all(live_shape_second(blood['second_rows']).values()),
        'first_took_absent_upstream': '(took=' not in plain_row(upstream['first_rows'][2]),
        'first_took_absent_blood': '(took=' not in plain_row(blood['first_rows'][2]),
        'late_running_upstream': 'Running ' in upstream['late_plain'],
        'late_running_blood': 'Running ' in blood['late_plain'],
        'no_permission_wait_upstream': 'Requesting permission' not in upstream['first_plain'] and 'Requesting permission' not in upstream['late_plain'],
        'no_permission_wait_blood': 'Requesting permission' not in blood['first_plain'] and 'Requesting permission' not in blood['late_plain'],
        'final_output_rows_upstream': 'Status: completed' in stripped_rows(upstream['final_rows']) and 'job1' in stripped_rows(upstream['final_rows']) and 'job2' in stripped_rows(upstream['final_rows']),
        'final_output_rows_blood': 'Status: completed' in stripped_rows(blood['final_rows']) and 'job1' in stripped_rows(blood['final_rows']) and 'job2' in stripped_rows(blood['final_rows']),
        'three_tool_payloads_each': len(upstream['payloads']) == 3 and len(blood['payloads']) == 3,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 3,
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'first_row', upstream['first_rows'], blood['first_rows'], digit_rows=(2,9))
    compare_exact_rows(comparisons, reports, 'second_row', upstream['second_rows'], blood['second_rows'], digit_rows=(2,11))
    compare_exact_rows(comparisons, reports, 'late_row', upstream['late_rows'], blood['late_rows'], digit_rows=(2,11))
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'], digit_rows=(2,12,13))
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove fullscreen explicit-background bash job-start rendering, job_output wait live progress, and live/final job duration labels for an auto-approved background bash command against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The model calls bash with `run_in_background=true` for `python3 streamjob.py`; an exact configured `python3 streamjob.py` safe-command entry auto-approves the script. Captures cover the first live background-output snapshot, the updated two-line snapshot, a later still-running viewport after the two-second tool timer threshold and the job_output took-bearing state, and the completed turn. Canonical terminal cells plus SGR are compared with only clock/duration digits normalized. Random editor placeholder wording and machine-specific project paths are outside the compared rows.',
        'scope_limitations': ['Covers one auto-approved explicit background bash command with a two-line background job read through job_output wait=true at 80x30, including the one-second fast-failure window and live progress inside the job_output card. Output truncation beyond the measured two-line output, stderr combination, CRLF/tabs/ANSI/control normalization, binary/invalid UTF-8, permission-interacted/timeout/failing job output, job_kill and job reports, multi-tool concurrent execution, resize/narrow/light themes, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {k:v for k,v in upstream.items() if k not in ('first_rows','second_rows','late_rows','final_rows','payloads')},
        'blood': {k:v for k,v in blood.items() if k not in ('first_rows','second_rows','late_rows','final_rows','payloads')},
        'upstream_payloads': up_payloads,
        'blood_payloads': blood_payloads,
        'row_canonical': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    path = pathlib.Path('docs/ux/tui-job-output-wait-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k,v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
