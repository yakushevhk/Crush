#!/usr/bin/env python3
"""Paired physical proof for dropped background-job report persistence on cancel."""
import hashlib, json, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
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
    return any(needle in json.dumps(payload, sort_keys=True) for payload in payloads)


def strip_ansi(text):
    return re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', text)


class CancelReportHandler(BaseHTTPRequestHandler):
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
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':'toolu_cancel_stream_report','name':'bash','input':{}}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':'{"command":"python3 reportjob.py","description":"Report job","run_in_background":true}'}}),
                    cw.event({'type':'content_block_stop','index':0}),
                    cw.event({'type':'message_delta','delta':{'stop_reason':'tool_use'},'usage':{'output_tokens':5}}),
                    cw.event({'type':'message_stop'}),
                ]
                for raw in pieces:
                    self.wfile.write(raw)
                    self.wfile.flush()
                    time.sleep(0.01)
                return
            if tool_index == 2:
                for raw in [
                    cw.message_start(),
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':'partial stream'}}),
                ]:
                    self.wfile.write(raw)
                    self.wfile.flush()
                end = time.time() + 20
                while time.time() < end:
                    self.wfile.write(b': keepalive\n\n')
                    self.wfile.flush()
                    time.sleep(0.2)
                return
            self.wfile.write(cw.text_stream('after cancel'))
        except Exception as exc:
            type(self).errors.append(repr(exc))


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 80, 30, 'jobreportcancel' + side, global_data=root / f'global-{side}')
    with CancelReportHandler.lock:
        start_count = len(CancelReportHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'x')
        if not bp.wait_text(session, 'partial stream', timeout=7)[0]:
            raise RuntimeError(side + ' partial stream missing')
        # The background job lasts two seconds. Wait until its report has had
        # time to reach the busy-session queue, then use upstream's queue-first
        # Escape semantics: first Escape drops the queued report, second arms
        # cancellation, and third cancels the stream.
        time.sleep(3.5)
        pre_raw = capture_sgr(session, out_dir / f'{side}-queued.sgr.txt')
        bp.send(session, 'Escape')
        time.sleep(0.4)
        cleared_raw = capture_sgr(session, out_dir / f'{side}-queue-cleared.sgr.txt')
        bp.send(session, 'Escape')
        time.sleep(0.2)
        armed_raw = capture_sgr(session, out_dir / f'{side}-cancel-armed.sgr.txt')
        if not bp.wait_text(session, 'press again', timeout=2)[0]:
            raise RuntimeError(side + ' cancel did not arm after queue clear')
        # Upstream's first-Escape cancel arming is a two-second deadline.
        # Let it lapse, verify the footer returns to plain cancel, then re-arm
        # and cancel with a second quick Escape.
        time.sleep(2.0)
        expired_raw = capture_sgr(session, out_dir / f'{side}-cancel-expired.sgr.txt')
        bp.send(session, 'Escape')
        time.sleep(0.2)
        if not bp.wait_text(session, 'press again', timeout=2)[0]:
            raise RuntimeError(side + ' cancel did not re-arm after timer expiry')
        bp.send(session, 'Escape')
        time.sleep(1.0)
        cancel_raw = capture_sgr(session, out_dir / f'{side}-cancel.sgr.txt')
        cancel_seen = 'Canceled' in cancel_raw
        bp.type_prompt(session, 'next')
        ack_seen, ack_wait, _ = bp.wait_text(session, 'after cancel', timeout=8)
        time.sleep(0.5)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        with CancelReportHandler.lock:
            payloads = list(CancelReportHandler.payloads[start_count:])
        return {
            'cancel_seen': cancel_seen,
            'ack_seen': ack_seen,
            'ack_wait_seconds': ack_wait,
            'queued_rows': terminal_rows(pre_raw, list(range(3,14)) + list(range(15,23)) + [28]),
            'cleared_rows': terminal_rows(cleared_raw, list(range(3,21)) + [28]),
            'armed_rows': terminal_rows(armed_raw, list(range(3,21)) + [28]),
            'expired_rows': terminal_rows(expired_raw, list(range(3,21)) + [28]),
            'cancel_rows': terminal_rows(cancel_raw, list(range(3,24))),
            'final_rows': terminal_rows(final_raw, list(range(3,24))),
            'queued_plain': pre_raw,
            'cleared_plain': cleared_raw,
            'armed_plain': armed_raw,
            'expired_plain': expired_raw,
            'cancel_plain': cancel_raw,
            'final_plain': final_raw,
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def report_user_text_sequence(payload):
    for message in payload.get('messages', []):
        content = message.get('content')
        if not isinstance(content, list):
            continue
        texts = []
        for block in content:
            if isinstance(block, dict) and isinstance(block.get('text'), str):
                texts.append(block['text'])
        if any(text.startswith('<job-report ') for text in texts):
            return texts
    return []


def report_before_next_wire(payload):
    texts = report_user_text_sequence(payload)
    report_index = -1
    next_index = -1
    for index, text in enumerate(texts):
        if report_index < 0 and text.startswith('<job-report '):
            report_index = index
        if text == 'next' and next_index < 0:
            next_index = index
    return report_index >= 0 and next_index > report_index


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
        raise SystemExit('usage: tui_job_report_cancel.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='bash-job-report-cancel-proof-'))
    out_dir = pathlib.Path('docs/ux/bash-job-report-cancel')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    CancelReportHandler.payloads = []
    CancelReportHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), CancelReportHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        (project / 'reportjob.py').write_text('import time\nprint(\'report-out\', flush=True)\ntime.sleep(2)\n')
        config = json.loads((project / 'crush.json').read_text())
        config['permissions'] = {'safe_commands': ['python3 reportjob.py']}
        (project / 'crush.json').write_text(json.dumps(config))
        CancelReportHandler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        CancelReportHandler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, project, root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, project, root / 'data-blood') for p in blood['payloads']]
    report_wire = '<job-report id=\\"001\\" label=\\"Report job\\">'
    comparisons = {
        'server_errors_only_expected_disconnects': all('BrokenPipe' in error or 'ConnectionReset' in error for error in CancelReportHandler.errors),
        'cancel_visible_upstream': upstream['cancel_seen'],
        'cancel_visible_blood': blood['cancel_seen'],
        'after_cancel_visible_upstream': upstream['ack_seen'],
        'after_cancel_visible_blood': blood['ack_seen'],
        'three_tool_payloads_upstream': len(upstream['payloads']) == 3,
        'three_tool_payloads_blood': len(blood['payloads']) == 3,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 3,
        'partial_assistant_wire_upstream': payloads_contain(up_payloads, 'partial stream'),
        'partial_assistant_wire_blood': payloads_contain(blood_payloads, 'partial stream'),
        'dropped_report_wire_upstream': payloads_contain(up_payloads, '<job-report id=\\"001\\"'),
        'dropped_report_wire_blood': payloads_contain(blood_payloads, '<job-report id=\\"001\\"'),
        'dropped_report_has_no_midturn_reminder_upstream': not payloads_contain(up_payloads, 'arrived while you were working'),
        'dropped_report_has_no_midturn_reminder_blood': not payloads_contain(blood_payloads, 'arrived while you were working'),
        'cancel_timer_expired_upstream': 'press again' not in strip_ansi(upstream['expired_plain']) and 'esc cancel' in strip_ansi(upstream['expired_plain']),
        'cancel_timer_expired_blood': 'press again' not in strip_ansi(blood['expired_plain']) and 'esc cancel' in strip_ansi(blood['expired_plain']),
        'report_card_visible_upstream': 'Job Report' in upstream['cancel_plain'] and 'Job Report' in upstream['final_plain'],
        'report_card_visible_blood': 'Job Report' in blood['cancel_plain'] and 'Job Report' in blood['final_plain'],
        'report_before_next_wire_upstream': report_before_next_wire(up_payloads[-1]),
        'report_before_next_wire_blood': report_before_next_wire(blood_payloads[-1]),
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'queued_row', upstream['queued_rows'], blood['queued_rows'])
    compare_exact_rows(comparisons, reports, 'cleared_row', upstream['cleared_rows'], blood['cleared_rows'])
    compare_exact_rows(comparisons, reports, 'armed_row', upstream['armed_rows'], blood['armed_rows'])
    compare_exact_rows(comparisons, reports, 'expired_row', upstream['expired_rows'], blood['expired_rows'])
    compare_exact_rows(comparisons, reports, 'cancel_row', upstream['cancel_rows'], blood['cancel_rows'])
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove upstream queue-first Escape cancellation semantics and dropped background-job report persistence against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The first model step starts a safe explicit background job; the second step streams partial text and remains open, so the job completion report is queued mid-turn. First Escape clears that queued report without cancelling, second Escape arms cancellation, the upstream two-second arming deadline is allowed to expire, and a quick re-arm plus third effective Escape cancels the stream. Captures compare canonical terminal cells plus SGR with only clock/duration digits normalized; decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers one successful report queued behind a streaming assistant response at 80x30. Cancellation during active foreground tools, multiple dropped reports, user-prompt/report queue interleaving, wake-failure process crashes, restored-session pixel parity, narrow sizes, themes, interrupted tool-result settlement breadth, and upstream insertion-order journaling inside one busy tool turn remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'ack_seen': upstream['ack_seen'], 'ack_wait_seconds': upstream['ack_wait_seconds'], 'payloads': up_payloads},
        'blood': {'ack_seen': blood['ack_seen'], 'ack_wait_seconds': blood['ack_wait_seconds'], 'payloads': blood_payloads},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-job-report-cancel-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v], 'upstream_ack_wait': upstream['ack_wait_seconds'], 'blood_ack_wait': blood['ack_wait_seconds']}))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())
