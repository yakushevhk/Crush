#!/usr/bin/env python3
"""Paired physical proof for auto-approved running bash stdout/stderr live output lifecycle."""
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




def without_optional_took(cells):
    plain = plain_row(cells)
    at = plain.find(' (took=')
    if at < 0:
        return cells
    return cells[:at]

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
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':'toolu_running_bash','name':'bash','input':{}}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'{"command":"python3 streamerr.py","description":"Stream stderr"}'}}),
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
    session, _ = bp.launch(binary, side, project, data, 80, 24, 'bashstderr' + side, global_data=root / f'global-{side}')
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
        # `one` and `two` also occur in the echoed command line, so key the
        # lifecycle captures to rows whose whole stripped content is the tool
        # output. That compares equivalent states rather than accidental wall
        # positions around the two-second tool-timer threshold.
        one_seen, one_wait = wait_stripped_line(session, 'err', timeout=3)
        if not one_seen:
            raise RuntimeError(side + ' first live stderr output missing')
        first_raw = capture_sgr(session, out_dir / f'{side}-live-first.sgr.txt')
        two_seen, two_wait = wait_stripped_line(session, 'err2', timeout=3)
        if not two_seen:
            raise RuntimeError(side + ' second live stderr output missing')
        second_raw = capture_sgr(session, out_dir / f'{side}-live-second.sgr.txt')
        took_seen, took_wait, _ = bp.wait_text(session, '(took=', timeout=3)
        if not took_seen:
            raise RuntimeError(side + ' live took missing')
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
            'took_wait_seconds': took_wait,
            'final_seen': final_seen,
            'final_wait_seconds': final_wait,
            'first_rows': terminal_rows(first_raw, [3,4,5,6,7,8,9,10,11,12,13,14,15]),
            'second_rows': terminal_rows(second_raw, [3,4,5,6,7,8,9,10,11,12,13,14,15]),
            'late_rows': terminal_rows(late_raw, [3,4,5,6,7,8,9,10,11,12,13,14,15]),
            'final_rows': terminal_rows(final_raw, [3,4,5,6,7,8,9,10,11,12,13,14,15,16]),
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
        if prefix == 'second_row' and index == 2:
            up = without_optional_took(up)
            blood = without_optional_took(blood)
        if index in digit_rows:
            up = normalize_digits(up)
            blood = normalize_digits(blood)
        cmp = compare_rows(up, blood)
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def live_shape_first(rows):
    return {
        'header': plain_row(rows[2]).startswith('   ● Bash Stream stderr'),
        'command': plain_row(rows[4]) == '     python3 streamerr.py',
        'stdout_first': plain_row(rows[6]).strip() == 'out',
        'stderr_first': plain_row(rows[7]).strip() == 'err',
        'spacer': plain_row(rows[8]) == '',
        'running': plain_row(rows[9]).startswith('   Running ') and plain_row(rows[9]).endswith('s...'),
    }


def live_shape_second(rows):
    return {
        'stdout_first': plain_row(rows[6]).strip() == 'out',
        'stdout_second': plain_row(rows[7]).strip() == 'out2',
        'stderr_first': plain_row(rows[8]).strip() == 'err',
        'stderr_second': plain_row(rows[9]).strip() == 'err2',
        'spacer': plain_row(rows[10]) == '',
        'running': plain_row(rows[11]).startswith('   Running ') and plain_row(rows[11]).endswith('s...'),
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_bash_live_output_stderr.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='bash-stderr-proof-'))
    out_dir = pathlib.Path('docs/ux/bash-live-output-stderr')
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
        (project / 'streamerr.py').write_text('import sys, time\nprint(\'out\', flush=True)\nprint(\'err\', file=sys.stderr, flush=True)\ntime.sleep(1)\nprint(\'out2\', flush=True)\nprint(\'err2\', file=sys.stderr, flush=True)\ntime.sleep(3)\n')
        config = json.loads((project / 'crush.json').read_text())
        config['permissions'] = {'safe_commands': ['python3 streamerr.py']}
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
        'late_live_took_upstream': '(took=' in plain_row(upstream['late_rows'][2]),
        'late_live_took_blood': '(took=' in plain_row(blood['late_rows'][2]),
        'no_permission_wait_upstream': 'Requesting permission' not in upstream['first_plain'] and 'Requesting permission' not in upstream['late_plain'],
        'no_permission_wait_blood': 'Requesting permission' not in blood['first_plain'] and 'Requesting permission' not in blood['late_plain'],
        'final_output_rows_upstream': [plain_row(upstream['final_rows'][i]).strip() for i in (3,4,7,8)] == ['out','out2','err','err2'],
        'final_output_rows_blood': [plain_row(blood['final_rows'][i]).strip() for i in (3,4,7,8)] == ['out','out2','err','err2'],
        'two_tool_payloads_each': len(upstream['payloads']) == 2 and len(blood['payloads']) == 2,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 2,
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'first_row', upstream['first_rows'], blood['first_rows'], digit_rows=(2,9))
    compare_exact_rows(comparisons, reports, 'second_row', upstream['second_rows'], blood['second_rows'], digit_rows=(2,11))
    compare_exact_rows(comparisons, reports, 'late_row', upstream['late_rows'], blood['late_rows'], digit_rows=(2,11))
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'], digit_rows=(2,12,13))
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove fullscreen running bash tool state, live timers, and combined stdout/stderr live output rendering for an auto-approved foreground bash command against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x24 with a deterministic loopback Anthropic SSE server. The model calls bash with `python3 streamerr.py`; an exact configured `python3 streamerr.py` safe-command entry auto-approves the script. Captures cover the first live output snapshot, the updated stdout-block/stderr-block snapshot, a later state after the two-second tool timer threshold, and the completed turn. Canonical terminal cells plus SGR are compared with only clock/duration digits normalized. Because upstream intentionally truncates both wall-clock endpoints to whole seconds, the optional `(took=` header at the immediate second-output capture is phase-dependent when paired processes run sequentially; that suffix is masked only in second_row2, while first-capture absence and late/final presence remain asserted. Random editor placeholder wording and machine-specific project paths are outside the compared rows.',
        'scope_limitations': ['Covers one auto-approved foreground bash command with short ASCII stdout plus stderr at 80x24. Output truncation/tailing, stderr interleaving/chronological ordering beyond upstream stdout-block/stderr-block combination, CRLF/tabs/ANSI/control normalization, binary/invalid UTF-8, live stderr-only output, permission-interacted live output, background jobs/job_output progress, multi-tool concurrent execution, resize/narrow/light themes, and pixel parity remain open.'],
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
    path = pathlib.Path('docs/ux/tui-bash-live-output-stderr-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k,v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
