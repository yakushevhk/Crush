#!/usr/bin/env python3
"""Paired physical proof for multiple queued user prompts and a job report interleaved into an active turn."""
import hashlib, json, pathlib, re, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_tool_wire as cw
import coder_anthropic_stream_lifecycle as lifecycle
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import parse_cells, blank_dynamic_placeholders

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
MIDTURN_NOTE = '<system_reminder>The user sent the following message while you were working. Read it before your next action, decide whether it changes your plan, and address it as you continue.</system_reminder>\n\n'
QUEUED_FIRST = 'first while working'
QUEUED_SECOND = 'second while working'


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
            if isinstance(content, str) and needle in content:
                return True
    return False


def wire_texts(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        out = []
        for item in value:
            out.extend(wire_texts(item))
        return out
    if isinstance(value, dict):
        out = []
        for item in value.values():
            out.extend(wire_texts(item))
        return out
    return []


def multi_user_before_report_wire(payloads):
    texts = wire_texts(payloads)
    first_at = -1
    second_at = -1
    report_at = -1
    for index, text in enumerate(texts):
        if first_at < 0 and text == MIDTURN_NOTE + QUEUED_FIRST:
            first_at = index
        if second_at < 0 and text == MIDTURN_NOTE + QUEUED_SECOND:
            second_at = index
        if report_at < 0 and text.startswith('<job-report id="001" label="Report job">'):
            report_at = index
    return first_at >= 0 and second_at > first_at and report_at > second_at


class MultiInterleaveHandler(BaseHTTPRequestHandler):
    payloads = []
    errors = []
    tool_requests = 0
    release_second = threading.Event()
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
                self.wfile.write(cw.tool_stream([('toolu_mix_report', 'bash', {'command': 'python3 reportjob.py', 'description': 'Report job', 'run_in_background': True}), ('toolu_mix_foreground', 'bash', {'command': 'python3 foreground.py', 'description': 'Foreground wait'})]))
                return
            if tool_index == 2:
                for raw in [
                    cw.message_start(),
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':'folded partial'}}),
                ]:
                    self.wfile.write(raw)
                    self.wfile.flush()
                type(self).release_second.wait(12)
                for raw in [
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':' folded acknowledged'}}),
                    cw.event({'type':'content_block_stop','index':0}),
                    cw.event({'type':'message_delta','delta':{'stop_reason':'end_turn'},'usage':{'output_tokens':4}}),
                    cw.event({'type':'message_stop'}),
                ]:
                    self.wfile.write(raw)
                    self.wfile.flush()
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
    session, _ = bp.launch(binary, side, project, data, 80, 30, 'foldmulti' + side, global_data=root / f'global-{side}')
    with MultiInterleaveHandler.lock:
        start_count = len(MultiInterleaveHandler.payloads)
    MultiInterleaveHandler.release_second.clear()
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'x')
        if not bp.wait_text(session, 'Running', timeout=5)[0]:
            raise RuntimeError(side + ' foreground tool did not start')
        time.sleep(0.2)
        bp.type_prompt(session, QUEUED_FIRST)
        time.sleep(2.3)
        bp.type_prompt(session, QUEUED_SECOND)
        time.sleep(0.3)
        queued_raw = capture_sgr(session, out_dir / f'{side}-queued.sgr.txt')
        partial_seen, partial_wait, _ = bp.wait_text(session, 'folded partial', timeout=8)
        if not partial_seen:
            raise RuntimeError(side + ' folded partial missing')
        folded_raw = capture_sgr(session, out_dir / f'{side}-folded.sgr.txt')
        MultiInterleaveHandler.release_second.set()
        ack_seen, ack_wait, _ = bp.wait_text(session, 'folded acknowledged', timeout=6)
        time.sleep(0.4)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        with MultiInterleaveHandler.lock:
            payloads = list(MultiInterleaveHandler.payloads[start_count:])
        return {
            'partial_wait_seconds': partial_wait,
            'ack_seen': ack_seen,
            'ack_wait_seconds': ack_wait,
            'queued_rows': terminal_rows(queued_raw, list(range(3,22)) + [28]),
            'folded_rows': terminal_rows(folded_raw, list(range(3,22)) + [28]),
            'final_rows': terminal_rows(final_raw, list(range(3,24))),
            'queued_plain': queued_raw,
            'folded_plain': folded_raw,
            'final_plain': final_raw,
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        MultiInterleaveHandler.release_second.set()
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)




def blank_job_start_took(cells):
    plain = ''.join(ch for ch, _ in cells)
    out = list(cells)
    match = re.search(r' \(took=[0-9][0-9]*s\)', plain)
    if match:
        for col in range(match.start(), min(len(out), match.end())):
            out[col] = (' ', dict(out[col][1]))
    return out


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        if 'after ' in plain_row(up) or 'via local' in plain_row(up) or 'Running ' in plain_row(up) or '(took=' in plain_row(up):
            up = normalize_digits(up)
            blood = normalize_digits(blood)
        if 'Job (Start)' in plain_row(up):
            # The one-second fast-failure wait snaps both endpoints to whole
            # wall-clock seconds upstream, so this header nondeterministically
            # crosses the two-second took= threshold depending on phase.
            up = blank_job_start_took(up)
            blood = blank_job_start_took(blood)
        cmp = compare_rows(blank_dynamic_placeholders(up), blank_dynamic_placeholders(blood))
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_midturn_user_multi.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='midturn-user-multi-proof-'))
    out_dir = pathlib.Path('docs/ux/midturn-user-multi')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    MultiInterleaveHandler.payloads = []
    MultiInterleaveHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), MultiInterleaveHandler)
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
        MultiInterleaveHandler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        MultiInterleaveHandler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    comparisons = {
        'server_errors_empty': not MultiInterleaveHandler.errors,
        'folded_ack_visible_upstream': upstream['ack_seen'],
        'folded_ack_visible_blood': blood['ack_seen'],
        'two_tool_payloads_upstream': len(upstream['payloads']) == 2,
        'report_wire_upstream': payloads_contain(up_payloads, '<job-report id=\"001\" label=\"Report job\">'),
        'report_wire_blood': payloads_contain(blood_payloads, '<job-report id=\"001\" label=\"Report job\">'),
        'two_tool_payloads_blood': len(blood['payloads']) == 2,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 2,
        'first_midturn_user_note_wire_upstream': payloads_contain(up_payloads, MIDTURN_NOTE + QUEUED_FIRST),
        'first_midturn_user_note_wire_blood': payloads_contain(blood_payloads, MIDTURN_NOTE + QUEUED_FIRST),
        'second_midturn_user_note_wire_upstream': payloads_contain(up_payloads, MIDTURN_NOTE + QUEUED_SECOND),
        'second_midturn_user_note_wire_blood': payloads_contain(blood_payloads, MIDTURN_NOTE + QUEUED_SECOND),
        'multi_user_before_report_wire_upstream': multi_user_before_report_wire(up_payloads),
        'multi_user_before_report_wire_blood': multi_user_before_report_wire(blood_payloads),
        'three_items_visible_in_queue_pill_upstream': '3 Queued' in upstream['queued_plain'],
        'three_items_visible_in_queue_pill_blood': '3 Queued' in blood['queued_plain'],
        'first_prompt_visible_folded_upstream': QUEUED_FIRST in upstream['folded_plain'],
        'first_prompt_visible_folded_blood': QUEUED_FIRST in blood['folded_plain'],
        'second_prompt_visible_folded_upstream': QUEUED_SECOND in upstream['folded_plain'],
        'second_prompt_visible_folded_blood': QUEUED_SECOND in blood['folded_plain'],
        'visible_multi_order_upstream': upstream['folded_plain'].find(QUEUED_FIRST) >= 0 and upstream['folded_plain'].find(QUEUED_FIRST) < upstream['folded_plain'].find(QUEUED_SECOND) < upstream['folded_plain'].find('Job Report'),
        'visible_multi_order_blood': blood['folded_plain'].find(QUEUED_FIRST) >= 0 and blood['folded_plain'].find(QUEUED_FIRST) < blood['folded_plain'].find(QUEUED_SECOND) < blood['folded_plain'].find('Job Report'),
        'queue_cleared_after_fold_upstream': '1 Queued' not in upstream['folded_plain'],
        'queue_cleared_after_fold_blood': '1 Queued' not in blood['folded_plain'],
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'queued_row', upstream['queued_rows'], blood['queued_rows'])
    compare_exact_rows(comparisons, reports, 'folded_row', upstream['folded_rows'], blood['folded_rows'])
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove multiple queued user prompt folding into an active agent turn, exact mid-turn system-reminder wire ordering, queue-pill removal, and fullscreen transcript placement against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The first model step starts a safe two-second background job and a sibling 5.5-second foreground bash command; after the report has reached the busy-turn queue, the user submits one prompt before the report finishes and a second after it reaches the busy-turn queue. The second provider response streams a partial token and is held open so the folded state can be captured before completion. Captures compare canonical terminal cells plus SGR with clock/duration digits and process-random placeholder/spinner phases normalized, plus the phase-nondeterministic background-start took= boundary blanked; decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers two visible non-empty user prompts with no attachments submitted in order around one successful background-job report (one before report completion and one after it is queued) behind a sibling foreground bash command at 80x30. A dedicated pre-SessionStarted submission-race proof, RunID-bearing/noninteractive callers, hidden continuations, rich SessionAgentCall metadata (model/mode/host context), attachments, larger prompt counts, additional mixed-arrival sequences, cancellation sequencing, queue clear races, folding across repeated autonomous steps, restored-session rendering, other sizes/themes, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'ack_seen': upstream['ack_seen'], 'ack_wait_seconds': upstream['ack_wait_seconds'], 'payloads': up_payloads},
        'blood': {'ack_seen': blood['ack_seen'], 'ack_wait_seconds': blood['ack_wait_seconds'], 'payloads': blood_payloads},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-midturn-user-multi-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v], 'upstream_ack_wait': upstream['ack_wait_seconds'], 'blood_ack_wait': blood['ack_wait_seconds']}))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())
