#!/usr/bin/env python3
"""Paired physical proof for queued user prompts that become their own turn."""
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
QUEUED_PROMPT = 'run after first'


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def terminal_rows(raw, rows):
    lines = raw.splitlines()
    return [parse_cells(lines[row]) if row < len(lines) else [] for row in rows]


def normalize_digits(cells):
    return [('0' if ch.isdigit() else ch, style) for ch, style in cells]


def plain_row(cells):
    return ''.join(ch for ch, _ in cells).rstrip()


def plain_terminal_lines(raw):
    return [re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', line) for line in raw.splitlines()]


def spinner_elapsed_seconds(raw):
    for line in plain_terminal_lines(raw):
        match = re.match(r'^   \S{15} (\d+)s', line)
        if match:
            return int(match.group(1))
    return None


def wire_texts(payloads):
    out = []
    for payload in payloads:
        for message in payload.get('messages', []):
            content = message.get('content')
            if isinstance(content, str):
                out.append(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and isinstance(block.get('text'), str):
                        out.append(block['text'])
    return out


class FallbackQueueHandler(BaseHTTPRequestHandler):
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
                for raw in [
                    cw.message_start(),
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':'first partial'}}),
                ]:
                    self.wfile.write(raw)
                    self.wfile.flush()
                time.sleep(2.0)
                for raw in [
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':' first-done'}}),
                    cw.event({'type':'content_block_stop','index':0}),
                    cw.event({'type':'message_delta','delta':{'stop_reason':'end_turn'},'usage':{'output_tokens':4}}),
                    cw.event({'type':'message_stop'}),
                ]:
                    self.wfile.write(raw)
                    self.wfile.flush()
                return
            if tool_index == 2:
                for raw in [
                    cw.message_start(),
                    cw.event({'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}}),
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':'fallback partial'}}),
                ]:
                    self.wfile.write(raw)
                    self.wfile.flush()
                time.sleep(1.0)
                for raw in [
                    cw.event({'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':' fallback-done'}}),
                    cw.event({'type':'content_block_stop','index':0}),
                    cw.event({'type':'message_delta','delta':{'stop_reason':'end_turn'},'usage':{'output_tokens':4}}),
                    cw.event({'type':'message_stop'}),
                ]:
                    self.wfile.write(raw)
                    self.wfile.flush()
                return
            self.wfile.write(cw.text_stream('unexpected extra turn'))
        except Exception as exc:
            type(self).errors.append(repr(exc))
            try:
                self.send_response(500)
                self.end_headers()
            except Exception:
                pass


def run_side(binary, side, project, root, out_dir, before_queued=None):
    data = root / f'data-{side}'
    data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 80, 30, 'qfallback' + side, global_data=root / f'global-{side}')
    with FallbackQueueHandler.lock:
        start_count = len(FallbackQueueHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'x')
        first_seen, first_wait, _ = bp.wait_text(session, 'first partial', timeout=8)
        if not first_seen:
            raise RuntimeError(side + ' first partial missing')
        time.sleep(0.2)
        if before_queued is not None:
            before_queued(session)
        bp.type_prompt(session, QUEUED_PROMPT)
        time.sleep(0.3)
        queued_raw = capture_sgr(session, out_dir / f'{side}-queued.sgr.txt')
        partial_seen, partial_wait, _ = bp.wait_text(session, 'fallback partial', timeout=8)
        if not partial_seen:
            raise RuntimeError(side + ' fallback turn did not start')
        time.sleep(0.6)
        fallback_raw = capture_sgr(session, out_dir / f'{side}-fallback.sgr.txt')
        done_seen, done_wait, _ = bp.wait_text(session, 'fallback-done', timeout=8)
        if not done_seen:
            raise RuntimeError(side + ' fallback completion missing')
        time.sleep(0.35)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        with FallbackQueueHandler.lock:
            payloads = list(FallbackQueueHandler.payloads[start_count:])
        return {
            'first_wait_seconds': first_wait,
            'partial_wait_seconds': partial_wait,
            'done_wait_seconds': done_wait,
            'queued_rows': terminal_rows(queued_raw, list(range(3,22)) + [28]),
            'fallback_rows': terminal_rows(fallback_raw, list(range(3,22)) + [28]),
            'final_rows': terminal_rows(final_raw, list(range(3,24))),
            'queued_plain': queued_raw,
            'fallback_plain': fallback_raw,
            'final_plain': final_raw,
            'payloads': [p for p in payloads if p.get('tools')],
            'fallback_spinner_elapsed_seconds': spinner_elapsed_seconds(fallback_raw),
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        if 'after ' in plain_row(up) or 'via local' in plain_row(up) or 'Running ' in plain_row(up) or '(took=' in plain_row(up):
            up = normalize_digits(up)
            blood = normalize_digits(blood)
        cmp = compare_rows(blank_dynamic_placeholders(up), blank_dynamic_placeholders(blood))
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_midturn_user_fallback.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='midturn-user-fallback-proof-'))
    out_dir = pathlib.Path('docs/ux/midturn-user-fallback')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    FallbackQueueHandler.payloads = []
    FallbackQueueHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), FallbackQueueHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        FallbackQueueHandler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        FallbackQueueHandler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    up_texts = wire_texts(up_payloads)
    blood_texts = wire_texts(blood_payloads)
    comparisons = {
        'server_errors_empty': not FallbackQueueHandler.errors,
        'two_agent_payloads_upstream': len(upstream['payloads']) == 2,
        'two_agent_payloads_blood': len(blood['payloads']) == 2,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 2,
        'no_midturn_note_wire_upstream': not any(MIDTURN_NOTE in text for text in up_texts),
        'no_midturn_note_wire_blood': not any(MIDTURN_NOTE in text for text in blood_texts),
        'second_turn_plain_prompt_wire_upstream': len(up_payloads) == 2 and any(text == QUEUED_PROMPT for text in wire_texts([up_payloads[-1]])),
        'second_turn_plain_prompt_wire_blood': len(blood_payloads) == 2 and any(text == QUEUED_PROMPT for text in wire_texts([blood_payloads[-1]])),
        'queued_prompt_not_echoed_upstream': QUEUED_PROMPT not in upstream['queued_plain'],
        'queued_prompt_not_echoed_blood': QUEUED_PROMPT not in blood['queued_plain'],
        'queue_pill_visible_upstream': '1 Queued' in upstream['queued_plain'],
        'queue_pill_visible_blood': '1 Queued' in blood['queued_plain'],
        'fallback_prompt_visible_upstream': QUEUED_PROMPT in upstream['fallback_plain'],
        'fallback_prompt_visible_blood': QUEUED_PROMPT in blood['fallback_plain'],
        'queue_cleared_for_fallback_upstream': '1 Queued' not in upstream['fallback_plain'],
        'queue_cleared_for_fallback_blood': '1 Queued' not in blood['fallback_plain'],
        'fallback_timer_continues_upstream': upstream['fallback_spinner_elapsed_seconds'] is not None and upstream['fallback_spinner_elapsed_seconds'] >= 2,
        'fallback_timer_continues_blood': blood['fallback_spinner_elapsed_seconds'] is not None and blood['fallback_spinner_elapsed_seconds'] >= 2,
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'queued_row', upstream['queued_rows'], blood['queued_rows'])
    compare_exact_rows(comparisons, reports, 'fallback_row', upstream['fallback_rows'], blood['fallback_rows'])
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove that a visible user prompt queued behind a final no-tool response becomes its own subsequent turn rather than being folded with MidTurnUserNote, matching upstream queue fallback lifecycle against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The first response streams a partial token and then finishes without a tool call after the user has queued a prompt. The queued entry therefore cannot be folded into another model step of the first turn and must become the second agent request. The second response is held at a partial token so the fallback transcript frame can be captured before completion. Captures compare canonical terminal cells plus SGR with dynamic placeholder/clock/duration phases normalized; decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers one visible non-empty user prompt with no attachments at 80x30. Pre-SessionStarted submission races, attachments, multiple fallback prompts, cancellation/queue-clear interleavings, RunID/noninteractive callers, hidden continuations, rich SessionAgentCall metadata, per-session queue indexing, process restart behavior, other sizes/themes, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'first_wait_seconds': upstream['first_wait_seconds'], 'partial_wait_seconds': upstream['partial_wait_seconds'], 'done_wait_seconds': upstream['done_wait_seconds'], 'fallback_spinner_elapsed_seconds': upstream['fallback_spinner_elapsed_seconds'], 'payloads': up_payloads},
        'blood': {'first_wait_seconds': blood['first_wait_seconds'], 'partial_wait_seconds': blood['partial_wait_seconds'], 'done_wait_seconds': blood['done_wait_seconds'], 'fallback_spinner_elapsed_seconds': blood['fallback_spinner_elapsed_seconds'], 'payloads': blood_payloads},
        'row_reports': reports,
        'comparisons': comparisons,
    }
    artifact['passed'] = all(comparisons.values())
    path = pathlib.Path('docs/ux/tui-midturn-user-fallback-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact, indent=2, sort_keys=True))
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v], 'upstream_done_wait': upstream['done_wait_seconds'], 'blood_done_wait': blood['done_wait_seconds']}, sort_keys=True))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
