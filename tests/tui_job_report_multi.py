#!/usr/bin/env python3
"""Paired physical proof for multiple mid-turn background-job completion reports."""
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


def payloads_contain(payloads, needle):
    for payload in payloads:
        for message in payload.get('messages', []):
            content = message.get('content')
            blocks = content if isinstance(content, list) else []
            for block in blocks:
                if isinstance(block, dict) and needle in str(block.get('text', '')):
                    return True
    return False


def report_order_index(payloads, needle):
    serialized = json.dumps(payloads, sort_keys=True)
    found = serialized.find(needle)
    return found if found >= 0 else 10**9


class MultiReportHandler(BaseHTTPRequestHandler):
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
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':'toolu_multi_slow','name':'bash','input':{}}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'{"command":"python3 jobslow.py","description":"Slow report","run_in_background":true}'}}),
                    cw.event({'type':'content_block_stop','index':0}),
                    cw.event({'type':'content_block_start','index':1,'content_block':{'type':'tool_use','id':'toolu_multi_fast','name':'bash','input':{}}}),
                    cw.event({'type':'content_block_delta','index':1,'delta':{'type':'input_json_delta','partial_json':'{"command":"python3 jobfast.py","description":"Fast report","run_in_background":true}'}}),
                    cw.event({'type':'content_block_stop','index':1}),
                    cw.event({'type':'content_block_start','index':2,'content_block':{'type':'tool_use','id':'toolu_multi_foreground','name':'bash','input':{}}}),
                    cw.event({'type':'content_block_delta','index':2,'delta':{'type':'input_json_delta','partial_json':'{"command":"python3 foreground.py","description":"Foreground wait"}'}}),
                    cw.event({'type':'content_block_stop','index':2}),
                    cw.event({'type':'message_delta','delta':{'stop_reason':'tool_use'},'usage':{'output_tokens':5}}),
                    cw.event({'type':'message_stop'}),
                ]
                for raw in pieces:
                    self.wfile.write(raw)
                    self.wfile.flush()
                    time.sleep(0.02)
                return
            self.wfile.write(cw.text_stream('multi acknowledged'))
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
    session, _ = bp.launch(binary, side, project, data, 80, 30, 'jobmulti' + side, global_data=root / f'global-{side}')
    with MultiReportHandler.lock:
        start_count = len(MultiReportHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.send(session, 'x')
        time.sleep(0.1)
        bp.send(session, 'Enter')
        initial_seen, initial_wait, _ = bp.wait_text(session, 'fg-out', timeout=13)
        if not initial_seen:
            raise RuntimeError(side + ' initial final missing')
        initial_raw = capture_sgr(session, out_dir / f'{side}-initial.sgr.txt')
        ack_seen, ack_wait, _ = bp.wait_text(session, 'multi acknowledged', timeout=4)
        time.sleep(0.5)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        with MultiReportHandler.lock:
            payloads = list(MultiReportHandler.payloads[start_count:])
        return {
            'initial_wait_seconds': initial_wait,
            'ack_seen': ack_seen,
            'ack_wait_seconds': ack_wait,
            'initial_rows': terminal_rows(initial_raw, list(range(3,24))),
            'final_rows': terminal_rows(final_raw, list(range(3,24))),
            'initial_plain': initial_raw,
            'final_plain': final_raw,
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        if 'after ' in plain_row(up) or 'via local' in plain_row(up) or 'Running ' in plain_row(up) or '(took=' in plain_row(up):
            up = normalize_digits(up)
            blood = normalize_digits(blood)
        cmp = compare_rows(up, blood)
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_job_report.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='bash-job-report-multi-proof-'))
    out_dir = pathlib.Path('docs/ux/bash-job-report-multi')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    MultiReportHandler.payloads = []
    MultiReportHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), MultiReportHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        (project / 'jobslow.py').write_text('import time\nprint(\'slow-out\', flush=True)\ntime.sleep(4)\n')
        (project / 'jobfast.py').write_text('import time\nprint(\'fast-out\', flush=True)\ntime.sleep(2)\n')
        (project / 'foreground.py').write_text('import time\ntime.sleep(7)\nprint(\'fg-out\', flush=True)\n')
        config = json.loads((project / 'crush.json').read_text())
        config['permissions'] = {'safe_commands': ['python3 jobslow.py', 'python3 jobfast.py', 'python3 foreground.py']}
        (project / 'crush.json').write_text(json.dumps(config))
        MultiReportHandler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        MultiReportHandler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    comparisons = {
        'server_errors_empty': not MultiReportHandler.errors,
        'report_ack_visible_upstream': upstream['ack_seen'],
        'report_ack_visible_blood': blood['ack_seen'],
        'two_tool_payloads_upstream': len(upstream['payloads']) == 2,
        'two_tool_payloads_blood': len(blood['payloads']) == 2,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 2,
        'slow_report_wire_upstream': payloads_contain(up_payloads, '<job-report id="001" label="Slow report">'),
        'slow_report_wire_blood': payloads_contain(blood_payloads, '<job-report id="001" label="Slow report">'),
        'fast_report_wire_upstream': payloads_contain(up_payloads, '<job-report id="002" label="Fast report">'),
        'fast_report_wire_blood': payloads_contain(blood_payloads, '<job-report id="002" label="Fast report">'),
        'fast_before_slow_wire_upstream': report_order_index(up_payloads, 'background job 002') < report_order_index(up_payloads, 'background job 001'),
        'fast_before_slow_wire_blood': report_order_index(blood_payloads, 'background job 002') < report_order_index(blood_payloads, 'background job 001'),
        'report_card_visible_upstream': 'Job Report' in upstream['final_plain'],
        'report_card_visible_blood': 'Job Report' in blood['final_plain'],
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove multiple mid-turn background-job completion report folding order, exact system-reminder wire shape, and fullscreen Job Report rendering against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The model starts two explicit safe background jobs whose completion order is the reverse of shell-ID order, then keeps its turn busy with a sibling foreground bash call, requiring both reports to fold into the next provider step in completion order rather than start separate turns. Captures compare the final viewport canonical terminal cells plus SGR with only clock/duration digits normalized; decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers two successful auto-approved background jobs finishing one second apart in reverse shell-ID order while a sibling foreground bash tool keeps the turn busy at 80x30. Exact simultaneous-completion ties, reports arriving during final streaming/no-next-step fallback, no-output/multi-line/truncated reports, deleted/missing sessions, repeated wake failure recording, subagent owner scoping, cancellation, restore/restart, focus/copy/expand interactions, other widths/themes, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'ack_seen': upstream['ack_seen'], 'ack_wait_seconds': upstream['ack_wait_seconds'], 'payloads': up_payloads},
        'blood': {'ack_seen': blood['ack_seen'], 'ack_wait_seconds': blood['ack_wait_seconds'], 'payloads': blood_payloads},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-job-report-multi-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v], 'upstream_ack_wait': upstream['ack_wait_seconds'], 'blood_ack_wait': blood['ack_wait_seconds']}))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())
