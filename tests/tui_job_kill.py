#!/usr/bin/env python3
"""Paired physical proof for explicit-background bash followed by job_kill."""
import hashlib, json, os, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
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


def plain_row(cells):
    return ''.join(ch for ch, _ in cells).rstrip()


def normalize_digits(cells):
    return [('0' if ch.isdigit() else ch, style) for ch, style in cells]




def normalize_animation_row(cells):
    out = []
    for col, (ch, style) in enumerate(cells):
        if 3 <= col < 18 and ch != ' ':
            out.append(('A', {}))
        elif ch.isdigit():
            out.append(('0', style))
        else:
            out.append((ch, style))
    return out


def is_intertool_animation_row(cells):
    text = plain_row(cells).strip()
    return bool(re.match(r'^\S.*\s[0-9]+s$', text)) and not text.startswith(('Running ', 'done', '◇'))

def stripped_rows(rows):
    return [plain_row(row).strip() for row in rows]


class KillHandler(BaseHTTPRequestHandler):
    payloads = []
    errors = []
    tool_requests = 0
    lock = threading.Lock()
    second_started = threading.Event()
    allow_second = threading.Event()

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
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'{"command":"python3 longjob.py","description":"Stream job","run_in_background":true}'}}),
                    cw.event({'type':'content_block_stop','index':0}),
                    cw.event({'type':'message_delta','delta':{'stop_reason':'tool_use'},'usage':{'output_tokens':5}}),
                    cw.event({'type':'message_stop'}),
                ]
                for raw in pieces:
                    self.wfile.write(raw)
                    self.wfile.flush()
                    time.sleep(0.02)
                return
            if tool_index == 2:
                type(self).second_started.set()
                type(self).allow_second.wait(4.0)
                pieces = [
                    cw.message_start(),
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':'toolu_job_kill','name':'job_kill','input':{}}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'{"shell_id":"001"}'}}),
                    cw.event({'type':'content_block_stop','index':0}),
                    cw.event({'type':'message_delta','delta':{'stop_reason':'tool_use'},'usage':{'output_tokens':5}}),
                    cw.event({'type':'message_stop'}),
                ]
                for raw in pieces:
                    self.wfile.write(raw)
                    self.wfile.flush()
                    time.sleep(0.02)
                return
            if tool_index == 3:
                self.wfile.write(cw.text_stream('done'))
                return
            if tool_index == 4:
                pieces = [
                    cw.message_start(),
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':'toolu_job_output_after_kill','name':'job_output','input':{}}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'{"shell_id":"001"}'}}),
                    cw.event({'type':'content_block_stop','index':0}),
                    cw.event({'type':'message_delta','delta':{'stop_reason':'tool_use'},'usage':{'output_tokens':5}}),
                    cw.event({'type':'message_stop'}),
                ]
                for raw in pieces:
                    self.wfile.write(raw)
                    self.wfile.flush()
                    time.sleep(0.02)
                return
            self.wfile.write(cw.text_stream('gone'))
        except Exception as exc:
            type(self).errors.append(repr(exc))
            try:
                self.send_response(500)
                self.end_headers()
            except Exception:
                pass


def process_state(pid):
    try:
        for line in pathlib.Path(f'/proc/{pid}/status').read_text().splitlines():
            if line.startswith('State:'):
                return line.split(':', 1)[1].strip()
        return 'missing-status'
    except FileNotFoundError:
        return 'gone'
    except ProcessLookupError:
        return 'gone'
    except PermissionError:
        return 'permission'


def wait_process_end(pid, timeout=3.0):
    start = time.time()
    state = process_state(pid)
    while time.time() - start < timeout:
        state = process_state(pid)
        if state == 'gone' or state.startswith('Z'):
            return True, state, time.time() - start
        time.sleep(0.03)
    return False, state, time.time() - start


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    for marker in ('job.pid', 'finished', 'got-int'):
        try:
            (project / marker).unlink()
        except FileNotFoundError:
            pass
    KillHandler.second_started = threading.Event()
    KillHandler.allow_second = threading.Event()
    session, _ = bp.launch(binary, side, project, data, 80, 30, 'jobkill' + side, global_data=root / f'global-{side}')
    with KillHandler.lock:
        start_count = len(KillHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.send(session, 'x')
        time.sleep(0.1)
        bp.send(session, 'Enter')
        if not KillHandler.second_started.wait(6.0):
            raise RuntimeError(side + ' second tool request missing')
        pid_text = ''
        pid_wait_start = time.time()
        while time.time() - pid_wait_start < 3.0:
            try:
                pid_text = (project / 'job.pid').read_text().strip()
                if pid_text:
                    break
            except FileNotFoundError:
                pass
            time.sleep(0.02)
        if not pid_text:
            raise RuntimeError(side + ' job pid file missing')
        pid = int(pid_text)
        time.sleep(0.25)
        mid_raw = capture_sgr(session, out_dir / f'{side}-mid.sgr.txt')
        KillHandler.allow_second.set()
        final_seen, final_wait, _ = bp.wait_text(session, 'done', timeout=7)
        time.sleep(0.25)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        bp.send(session, 'y')
        time.sleep(0.1)
        bp.send(session, 'Enter')
        post_seen, post_wait, _ = bp.wait_text(session, 'gone', timeout=7)
        time.sleep(0.25)
        post_raw = capture_sgr(session, out_dir / f'{side}-post.sgr.txt')
        process_done, end_state, process_wait = wait_process_end(pid)
        finished_exists = (project / 'finished').exists()
        with KillHandler.lock:
            payloads = list(KillHandler.payloads[start_count:])
        return {
            'mid_rows': terminal_rows(mid_raw, list(range(3, 24))),
            'final_rows': terminal_rows(final_raw, list(range(3, 24))),
            'post_rows': terminal_rows(post_raw, list(range(3, 24))),
            'mid_plain': mid_raw,
            'final_plain': final_raw,
            'post_plain': post_raw,
            'final_seen': final_seen,
            'final_wait_seconds': final_wait,
            'post_seen': post_seen,
            'post_wait_seconds': post_wait,
            'pid': pid,
            'process_done': process_done,
            'process_end_state': end_state,
            'process_wait_seconds': process_wait,
            'finished_exists': finished_exists,
            'got_int_exists': (project / 'got-int').exists(),
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        if is_intertool_animation_row(up) or is_intertool_animation_row(blood):
            up = normalize_animation_row(up)
            blood = normalize_animation_row(blood)
        elif 'Running ' in plain_row(up) or '(took=' in plain_row(up) or 'via local' in plain_row(up):
            up = normalize_digits(up)
            blood = normalize_digits(blood)
        cmp = compare_rows(up, blood)
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_job_kill.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='bash-job-kill-proof-'))
    out_dir = pathlib.Path('docs/ux/bash-job-kill')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    KillHandler.payloads = []
    KillHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), KillHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        (project / 'longjob.py').write_text('import os, pathlib, signal, time\ndef interrupted(signum, frame):\n    pathlib.Path(\'got-int\').write_text(str(signum))\n    raise SystemExit(4)\nsignal.signal(signal.SIGINT, interrupted)\npathlib.Path(\'job.pid\').write_text(str(os.getpid()))\nprint(\'job-start\', flush=True)\ntime.sleep(30)\npathlib.Path(\'finished\').write_text(\'bad\')\n')
        config = json.loads((project / 'crush.json').read_text())
        config['permissions'] = {'safe_commands': ['python3 longjob.py']}
        (project / 'crush.json').write_text(json.dumps(config))
        KillHandler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        KillHandler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    comparisons = {
        'server_errors_empty': not KillHandler.errors,
        'final_visible_upstream': upstream['final_seen'],
        'final_visible_blood': blood['final_seen'],
        'job_process_ended_upstream': upstream['process_done'],
        'job_process_ended_blood': blood['process_done'],
        'job_never_finished_upstream': not upstream['finished_exists'],
        'job_never_finished_blood': not blood['finished_exists'],
        'sigint_observed_upstream': upstream['got_int_exists'],
        'sigint_observed_blood': blood['got_int_exists'],
        'mid_job_start_upstream': any('Job' in text and '(Start)' in text and 'PID 001' in text for text in stripped_rows(upstream['mid_rows'])),
        'mid_job_start_blood': any('Job' in text and '(Start)' in text and 'PID 001' in text for text in stripped_rows(blood['mid_rows'])),
        'mid_intertool_animation_upstream': any(is_intertool_animation_row(row) for row in upstream['mid_rows']),
        'mid_intertool_animation_blood': any(is_intertool_animation_row(row) for row in blood['mid_rows']),
        'final_job_kill_upstream': any('Job' in text and '(Kill)' in text and 'PID 001' in text and 'Stream job' in text for text in stripped_rows(upstream['final_rows'])),
        'final_job_kill_blood': any('Job' in text and '(Kill)' in text and 'PID 001' in text and 'Stream job' in text for text in stripped_rows(blood['final_rows'])),
        'final_kill_output_upstream': 'Background shell 001 terminated successfully' in stripped_rows(upstream['final_rows']),
        'final_kill_output_blood': 'Background shell 001 terminated successfully' in stripped_rows(blood['final_rows']),
        'five_tool_payloads_each': len(upstream['payloads']) == 5 and len(blood['payloads']) == 5,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 5,
        'post_visible_upstream': upstream['post_seen'],
        'post_visible_blood': blood['post_seen'],
        'post_not_found_upstream': any('background shell not found: 001' in text for text in stripped_rows(upstream['post_rows'])),
        'post_not_found_blood': any('background shell not found: 001' in text for text in stripped_rows(blood['post_rows'])),
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'mid_row', upstream['mid_rows'], blood['mid_rows'])
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'])
    compare_exact_rows(comparisons, reports, 'post_row', upstream['post_rows'], blood['post_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove fullscreen explicit-background bash followed by job_kill execution metadata, rendering, provider wires, and child-process termination against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The model starts `python3 longjob.py` with run_in_background=true; the second provider response is held briefly so the completed Job (Start) card can be captured, then the model calls job_kill for shell 001. Canonical terminal cells plus SGR are compared with only clock/duration digits normalized; the 15-cell nondeterministic inter-tool spinner phase is shape/color-masked because paired processes cannot be cycle-aligned. Process state is checked through /proc after the turn and the long job must never reach its 30-second completion marker.',
        'scope_limitations': ['Covers one auto-approved explicit background job killed while running at 80x30. Pending job_kill streaming-input animation, missing/unknown/already-exited shell IDs, stubborn descendant cleanup and kill timeout errors, concurrent jobs, job reports, cancellation, resize/narrow/light themes, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {k:v for k,v in upstream.items() if k not in ('mid_rows','final_rows','post_rows','payloads')},
        'blood': {k:v for k,v in blood.items() if k not in ('mid_rows','final_rows','post_rows','payloads')},
        'upstream_payloads': up_payloads,
        'blood_payloads': blood_payloads,
        'row_canonical': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    path = pathlib.Path('docs/ux/tui-job-kill-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k,v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
