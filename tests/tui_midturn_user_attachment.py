#!/usr/bin/env python3
"""Paired physical proof for queued user prompt attachments folded into active turns."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_tool_wire as cw
import coder_anthropic_stream_lifecycle as lifecycle
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import parse_cells, blank_dynamic_placeholders

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
MIDTURN_NOTE = '<system_reminder>The user sent the following message while you were working. Read it before your next action, decide whether it changes your plan, and address it as you continue.</system_reminder>\n\n'
QUEUED_PROMPT = 'while working'
PASTE_CONTENT = '\n'.join(f'attached line {index}' for index in range(1, 12))
ATTACHMENT_WIRE = "\n<system_info>The files below have been attached by the user, consider them in your response</system_info>\n<file path='paste_1.txt'>\n\n" + PASTE_CONTENT + "\n</file>\n"


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def paste_text(session, text):
    subprocess.run(['tmux', 'send-keys', '-t', session, '-l', '\x1b[200~' + text + '\x1b[201~'], check=True, stdout=subprocess.DEVNULL)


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


class AttachmentFoldHandler(BaseHTTPRequestHandler):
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
                self.wfile.write(cw.tool_stream([('toolu_fold_foreground', 'bash', {'command': 'python3 foreground.py', 'description': 'Foreground wait'})]))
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


def run_side(binary, side, project, root, out_dir, before_queued=None):
    data = root / f'data-{side}'
    data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 80, 30, 'foldattach' + side, global_data=root / f'global-{side}')
    with AttachmentFoldHandler.lock:
        start_count = len(AttachmentFoldHandler.payloads)
    AttachmentFoldHandler.release_second.clear()
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'x')
        if not bp.wait_text(session, 'Running', timeout=5)[0]:
            raise RuntimeError(side + ' foreground tool did not start')
        time.sleep(0.2)
        if before_queued is not None:
            before_queued(session)
        else:
            paste_text(session, PASTE_CONTENT)
            time.sleep(0.25)
        bp.type_prompt(session, QUEUED_PROMPT)
        time.sleep(0.25)
        queued_raw = capture_sgr(session, out_dir / f'{side}-queued.sgr.txt')
        partial_seen, partial_wait, _ = bp.wait_text(session, 'folded partial', timeout=8)
        if not partial_seen:
            raise RuntimeError(side + ' folded partial missing')
        folded_raw = capture_sgr(session, out_dir / f'{side}-folded.sgr.txt')
        AttachmentFoldHandler.release_second.set()
        ack_seen, ack_wait, _ = bp.wait_text(session, 'folded acknowledged', timeout=6)
        time.sleep(0.4)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        restored_session = ''
        restored_raw = ''
        restored_seen = False
        try:
            restored_session, _ = bp.launch(binary, side, project, data, 80, 30, 'foldattach' + side + 'r', global_data=root / f'global-{side}', extra_args='--continue')
            restored_transcript, _, _ = bp.wait_text(restored_session, 'folded acknowledged', timeout=8)
            if not restored_transcript:
                raise RuntimeError(side + ' did not restore folded transcript')
            time.sleep(0.25)
            bp.type_prompt(restored_session, 'after restart')
            restored_seen, _, _ = bp.wait_text(restored_session, 'unexpected extra step', timeout=6)
            time.sleep(0.4)
            restored_raw = capture_sgr(restored_session, out_dir / f'{side}-restored.sgr.txt')
        finally:
            if restored_session:
                subprocess.run(['tmux','kill-session','-t',restored_session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with AttachmentFoldHandler.lock:
            payloads = list(AttachmentFoldHandler.payloads[start_count:])
        return {
            'partial_wait_seconds': partial_wait,
            'ack_seen': ack_seen,
            'ack_wait_seconds': ack_wait,
            'restored_seen': restored_seen,
            'queued_rows': terminal_rows(queued_raw, list(range(3,22)) + [28]),
            'folded_rows': terminal_rows(folded_raw, list(range(3,22)) + [28]),
            'final_rows': terminal_rows(final_raw, list(range(3,24))),
            'restored_rows': terminal_rows(restored_raw, list(range(3,24))),
            'queued_plain': queued_raw,
            'folded_plain': folded_raw,
            'final_plain': final_raw,
            'restored_plain': restored_raw,
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        AttachmentFoldHandler.release_second.set()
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
        raise SystemExit('usage: tui_midturn_user_attachment.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='midturn-user-attachment-proof-'))
    out_dir = pathlib.Path('docs/ux/midturn-user-attachment')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    AttachmentFoldHandler.payloads = []
    AttachmentFoldHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), AttachmentFoldHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        (project / 'foreground.py').write_text('import time\ntime.sleep(4)\nprint(\'fg-out\', flush=True)\n')
        config = json.loads((project / 'crush.json').read_text())
        config['permissions'] = {'safe_commands': ['python3 foreground.py']}
        (project / 'crush.json').write_text(json.dumps(config))
        AttachmentFoldHandler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        AttachmentFoldHandler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    comparisons = {
        'server_errors_empty': not AttachmentFoldHandler.errors,
        'folded_ack_visible_upstream': upstream['ack_seen'],
        'folded_ack_visible_blood': blood['ack_seen'],
        'restored_followup_visible_upstream': upstream['restored_seen'],
        'restored_followup_visible_blood': blood['restored_seen'],
        'three_tool_payloads_after_restart_upstream': len(upstream['payloads']) == 3,
        'three_tool_payloads_after_restart_blood': len(blood['payloads']) == 3,
        'at_least_two_tool_payloads_upstream': len(upstream['payloads']) >= 2,
        'at_least_two_tool_payloads_blood': len(blood['payloads']) >= 2,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 3,
        'midturn_user_note_wire_upstream': payloads_contain(up_payloads, MIDTURN_NOTE + QUEUED_PROMPT),
        'midturn_user_note_wire_blood': payloads_contain(blood_payloads, MIDTURN_NOTE + QUEUED_PROMPT),
        'midturn_attachment_wire_upstream': payloads_contain(up_payloads, MIDTURN_NOTE + QUEUED_PROMPT + ATTACHMENT_WIRE),
        'midturn_attachment_wire_blood': payloads_contain(blood_payloads, MIDTURN_NOTE + QUEUED_PROMPT + ATTACHMENT_WIRE),
        'restored_midturn_context_wire_upstream': len(up_payloads) == 3 and payloads_contain([up_payloads[-1]], MIDTURN_NOTE + QUEUED_PROMPT),
        'restored_midturn_context_wire_blood': len(blood_payloads) == 3 and payloads_contain([blood_payloads[-1]], MIDTURN_NOTE + QUEUED_PROMPT),
        'restored_attachment_wire_upstream': len(up_payloads) == 3 and payloads_contain([up_payloads[-1]], MIDTURN_NOTE + QUEUED_PROMPT + ATTACHMENT_WIRE),
        'restored_attachment_wire_blood': len(blood_payloads) == 3 and payloads_contain([blood_payloads[-1]], MIDTURN_NOTE + QUEUED_PROMPT + ATTACHMENT_WIRE),
        'queued_prompt_visible_folded_upstream': QUEUED_PROMPT in upstream['folded_plain'],
        'queued_prompt_visible_folded_blood': QUEUED_PROMPT in blood['folded_plain'],
        'queue_cleared_after_fold_upstream': '1 Queued' not in upstream['folded_plain'],
        'queue_cleared_after_fold_blood': '1 Queued' not in blood['folded_plain'],
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'queued_row', upstream['queued_rows'], blood['queued_rows'])
    compare_exact_rows(comparisons, reports, 'folded_row', upstream['folded_rows'], blood['folded_rows'])
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'])
    compare_exact_rows(comparisons, reports, 'restored_row', upstream['restored_rows'], blood['restored_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove queued user prompt text-attachment folding into an active agent turn, exact mid-turn system-reminder plus attachment wire shape, queue-pill removal, and fullscreen transcript placement against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The first model step executes a four-second safe foreground bash command; the user creates an eleven-line large-paste text attachment and submits a second prompt while that tool is busy. The second provider response streams a partial token and is held open so the folded state can be captured before completion; each process is then restarted with --continue and a third follow-up prompt proves persisted context replay. Captures compare canonical terminal cells plus SGR with clock/duration digits and process-random placeholder/spinner phases normalized; decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers one visible non-empty user prompt with one eleven-line text paste attachment queued behind one safe foreground bash command at 80x30. A dedicated pre-SessionStarted submission-race proof, RunID-bearing/noninteractive callers, hidden continuations, rich SessionAgentCall metadata (model/mode/host context), binary image/audio attachments, multiple prompts, broader report-interleaving cases, cancellation sequencing, queue clear races, folding across repeated autonomous steps, other sizes/themes, broader restored rendering, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'ack_seen': upstream['ack_seen'], 'ack_wait_seconds': upstream['ack_wait_seconds'], 'payloads': up_payloads},
        'blood': {'ack_seen': blood['ack_seen'], 'ack_wait_seconds': blood['ack_wait_seconds'], 'payloads': blood_payloads},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-midturn-user-attachment-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v], 'upstream_ack_wait': upstream['ack_wait_seconds'], 'blood_ack_wait': blood['ack_wait_seconds']}))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())
