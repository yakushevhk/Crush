#!/usr/bin/env python3
"""Paired physical proof for Unicode hidden job-report label width and expanded queue rendering."""
import hashlib, json, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_tool_wire as cw
import coder_anthropic_stream_lifecycle as lifecycle
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import parse_cells, blank_dynamic_placeholders

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
QUEUED_PROMPT = 'visible queued prompt'
REPORT_DESCRIPTION = 'Report\u3000e\u0301 \u2728\ufe0f \U0001f468\u200d\U0001f469\u200d\U0001f467 \U0001f1eb\U0001f1ee 🙂 ' + '\u6f22' * 32 + ' tail'


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def terminal_rows(raw, rows):
    lines = strip_zero_width_joiners(raw).splitlines()
    return [parse_cells(lines[row]) if row < len(lines) else [] for row in rows]


def normalize_digits(cells):
    return [('0' if ch.isdigit() else ch, style) for ch, style in cells]


def strip_zero_width_joiners(text):
    # tmux capture-pane retains ZWJ bytes as zero-width text elements while
    # parse_cells indexes Python characters rather than shaped terminal cells.
    # The measured terminal in this fixture has no grapheme-cluster mode, so
    # these bytes are invisible; remove them before visible-cell comparison.
    return text.replace('\u200d', '')


def plain_row(cells):
    return ''.join(ch for ch, _ in cells).rstrip()


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        if 'after ' in plain_row(up) or 'via local' in plain_row(up) or 'Running ' in plain_row(up) or '(took=' in plain_row(up):
            up = normalize_digits(up)
            blood = normalize_digits(blood)
        cmp = compare_rows(blank_dynamic_placeholders(up), blank_dynamic_placeholders(blood))
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


class QueueReportHandler(BaseHTTPRequestHandler):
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
                self.wfile.write(cw.tool_stream([
                    ('toolu_queue_report_bg', 'bash', {'command': 'python3 reportjob.py', 'description': REPORT_DESCRIPTION, 'run_in_background': True}),
                    ('toolu_queue_report_fg', 'bash', {'command': 'python3 foreground.py', 'description': 'Foreground wait'}),
                ]))
                return
            if tool_index == 2:
                self.wfile.write(cw.text_stream('queue report folded'))
                return
            self.wfile.write(cw.text_stream('unexpected extra step'))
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
    session, _ = bp.launch(binary, side, project, data, 80, 30, 'qrepexp' + side, global_data=root / f'global-{side}')
    with QueueReportHandler.lock:
        start_count = len(QueueReportHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'x')
        if not bp.wait_text(session, 'Running', timeout=5)[0]:
            raise RuntimeError(side + ' foreground tool did not start')
        time.sleep(2.8)
        bp.type_prompt(session, QUEUED_PROMPT)
        time.sleep(1.2)
        bp.send(session, 'C-t')
        time.sleep(0.35)
        expanded_raw = capture_sgr(session, out_dir / f'{side}-expanded.sgr.txt')
        bp.send(session, 'C-t')
        time.sleep(0.25)
        closed_raw = capture_sgr(session, out_dir / f'{side}-closed.sgr.txt')
        final_seen, final_wait, _ = bp.wait_text(session, 'queue report folded', timeout=7)
        time.sleep(0.4)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        with QueueReportHandler.lock:
            payloads = list(QueueReportHandler.payloads[start_count:])
        return {
            'final_seen': final_seen,
            'final_wait_seconds': final_wait,
            'expanded_rows': terminal_rows(expanded_raw, list(range(3,30))),
            'closed_rows': terminal_rows(closed_raw, list(range(3,30))),
            'final_rows': terminal_rows(final_raw, list(range(3,30))),
            'expanded_plain': expanded_raw,
            'closed_plain': closed_raw,
            'final_plain': final_raw,
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_queue_report_unicode.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='queue-report-unicode-proof-'))
    out_dir = pathlib.Path('docs/ux/queue-report-unicode')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    QueueReportHandler.payloads = []
    QueueReportHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), QueueReportHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        (project / 'foreground.py').write_text('import time\ntime.sleep(5.5)\nprint(\'fg-out\', flush=True)\n')
        (project / 'reportjob.py').write_text('import time\nprint(\'report-out\', flush=True)\ntime.sleep(2)\n')
        config = json.loads((project / 'crush.json').read_text())
        config['permissions'] = {'safe_commands': ['python3 foreground.py', 'python3 reportjob.py']}
        (project / 'crush.json').write_text(json.dumps(config))
        QueueReportHandler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        QueueReportHandler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    up_expanded = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', upstream['expanded_plain'])
    blood_expanded = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', blood['expanded_plain'])
    up_report_lines = [line for line in up_expanded.splitlines() if '• Job Report' in line]
    blood_report_lines = [line for line in blood_expanded.splitlines() if '• Job Report' in line]
    comparisons = {
        'server_errors_empty': not QueueReportHandler.errors,
        'final_seen_upstream': upstream['final_seen'],
        'final_seen_blood': blood['final_seen'],
        'two_tool_payloads_each': len(upstream['payloads']) == 2 and len(blood['payloads']) == 2,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 2,
        'expanded_count_upstream': '2 Queued' in up_expanded and 'ctrl+t close' in up_expanded,
        'expanded_count_blood': '2 Queued' in blood_expanded and 'ctrl+t close' in blood_expanded,
        'visible_prompt_row_upstream': QUEUED_PROMPT in up_expanded,
        'visible_prompt_row_blood': QUEUED_PROMPT in blood_expanded,
        'job_report_row_upstream': 'Job Report' in up_expanded and 'Report' in up_expanded and '\u6f22' in up_expanded,
        'job_report_row_blood': 'Job Report' in blood_expanded and 'Report' in blood_expanded and '\u6f22' in blood_expanded,
        'long_report_row_truncated_upstream': len(up_report_lines) == 1 and '…' in up_report_lines[0],
        'long_report_row_truncated_blood': len(blood_report_lines) == 1 and '…' in blood_report_lines[0],
        'raw_report_markup_hidden_upstream': '<job-report id=' not in up_expanded,
        'raw_report_markup_hidden_blood': '<job-report id=' not in blood_expanded,
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'expanded_row', upstream['expanded_rows'], blood['expanded_rows'])
    compare_exact_rows(comparisons, reports, 'closed_row', upstream['closed_rows'], blood['closed_rows'])
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove Unicode whitespace collapsing, grapheme/cell-width report-label truncation, and expanded queue rendering for a hidden background-job report against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The first model step starts a safe background report job with an over-sixty-cell Unicode description containing U+3000 ideographic whitespace, combining-mark/VS16/ZWJ/flag/simple-emoji grapheme sequences, and wide CJK text, together with a sibling 5.5-second foreground command; after the report reaches the busy-turn queue, the user submits one visible prompt, waits for the authoritative queue refresh, opens and closes the queue with ctrl+t, then lets the fold complete. Captures compare canonical visible terminal cells plus SGR with dynamic placeholder/spinner/duration digits normalized and invisible zero-width-joiner bytes removed because this tmux fixture has no grapheme-cluster mode; decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers one visible short ASCII user prompt plus one successful long-Unicode-label background-job report at 80x30, including U+3000 whitespace collapsing, combining-mark/VS16/ZWJ/flag/simple-emoji grapheme sequences, wide CJK boundary truncation at the upstream 60-cell report-label cap, and narrower expanded-queue truncation. It does not prove byte-level zero-width-joiner emission or grapheme-aware terminal rendering: upstream passes ZWJ bytes through while Blood\'s wcwidth terminal painter omits them, with no measured visible difference in this tmux fixture. It also does not cover multiple report ordering ties, subagent reports, todos+queue focus switching, cancellation ordering, narrow widths/themes, restored sessions, or pixel parity.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'final_seen': upstream['final_seen'], 'payloads': up_payloads},
        'blood': {'final_seen': blood['final_seen'], 'payloads': blood_payloads},
        'zero_width_joiner_normalized_for_visible_cells': True,
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-queue-report-unicode-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())
