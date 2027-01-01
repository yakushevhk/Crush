#!/usr/bin/env python3
"""Paired proof for dropping a queued prompt accepted before cancellation."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_tool_wire as cw
import coder_anthropic_stream_lifecycle as lifecycle
import tui_midturn_user_prompt as prompt_base
import tui_queue_expanded as qexp
from tui_main_editor_cursor import capture_sgr

UPSTREAM_SHA = prompt_base.UPSTREAM_SHA
QUEUED = 'before cancel'


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class CancelQueuedHandler(BaseHTTPRequestHandler):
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
                self.wfile.write(cw.tool_stream([('toolu_cancel_queued', 'bash', {'command': 'python3 ignore.py', 'description': 'Ignored interrupt wait'})]))
                return
            self.wfile.write(cw.text_stream('queued prompt incorrectly continued'))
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
    session, _ = bp.launch(binary, side, project, data, 80, 30, 'cancelqueue' + side, global_data=root / f'global-{side}')
    with CancelQueuedHandler.lock:
        start_count = len(CancelQueuedHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.type_prompt(session, 'x')
        if not bp.wait_text(session, 'Running', timeout=5)[0]:
            raise RuntimeError(side + ' foreground tool did not start')
        deadline = time.time() + 5
        while time.time() < deadline and not (project / 'ignore-ready').exists():
            time.sleep(0.03)
        if not (project / 'ignore-ready').exists():
            raise RuntimeError(side + ' ignore handler did not become ready')
        ignore_pid = int((project / 'ignore-pid').read_text().strip())
        (project / 'ignore-ready').unlink()
        # Let the initial prompt's optimistic queue entry settle. Otherwise
        # the first Escape can clear that stale entry instead of arming.
        time.sleep(2.4)
        armed = False
        armed_attempts = 0
        for _ in range(4):
            bp.send(session, 'Escape')
            armed_attempts += 1
            time.sleep(0.18)
            if 'press again' in bp.capture(session):
                armed = True
                break
        if not armed:
            raise RuntimeError(side + ' cancel did not arm')
        bp.type_prompt(session, QUEUED)
        # Stay far inside upstream's two-second cancellation arming window;
        # waiting for a repaint here can otherwise consume most of it.
        time.sleep(0.05)
        before_second_raw = capture_sgr(session, out_dir / f'{side}-before-second.sgr.txt')
        queued_seen = '1 Queued' in qexp.plain_terminal(before_second_raw)
        bp.send(session, 'Escape')
        time.sleep(0.15)
        after_second_raw = capture_sgr(session, out_dir / f'{side}-after-second.sgr.txt')
        time.sleep(1.25)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        # The visible turn finishes immediately; the independent process-group
        # escalation still has to reap a SIGINT-ignoring descendant after two seconds.
        time.sleep(1.05)
        try:
            import os, signal
            os.kill(ignore_pid, 0)
            ignore_pid_gone = False
        except (ProcessLookupError, PermissionError):
            ignore_pid_gone = True
        with CancelQueuedHandler.lock:
            payloads = list(CancelQueuedHandler.payloads[start_count:])
        return {
            'armed_attempts': armed_attempts,
            'queued_seen': queued_seen,
            'ignore_pid': ignore_pid,
            'ignore_pid_gone': ignore_pid_gone,
            'before_second_plain': qexp.plain_terminal(before_second_raw),
            'after_second_plain': qexp.plain_terminal(after_second_raw),
            'final_rows': prompt_base.terminal_rows(final_raw, list(range(3, 24))),
            'final_plain': qexp.plain_terminal(final_raw),
            'payloads': [p for p in payloads if p.get('tools')],
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_cancel_queued_prompt.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='cancel-queued-proof-'))
    out_dir = pathlib.Path('docs/ux/cancel-queued-prompt')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    CancelQueuedHandler.payloads = []
    CancelQueuedHandler.errors = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), CancelQueuedHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = lifecycle.make_project(root / 'project', server.server_port)
        (project / 'ignore.py').write_text('import os, pathlib, signal, time\nsignal.signal(signal.SIGINT, signal.SIG_IGN)\npathlib.Path(\'ignore-ready\').write_text(\'ready\')\npathlib.Path(\'ignore-pid\').write_text(str(os.getpid()))\ntime.sleep(8)\n')
        config = json.loads((project / 'crush.json').read_text())
        config['permissions'] = {'safe_commands': ['python3 ignore.py']}
        (project / 'crush.json').write_text(json.dumps(config))
        CancelQueuedHandler.tool_requests = 0
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        CancelQueuedHandler.tool_requests = 0
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [lifecycle.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    comparisons = {
        'server_errors_empty': not CancelQueuedHandler.errors,
        'cancel_armed_upstream': upstream['armed_attempts'] > 0,
        'cancel_armed_blood': blood['armed_attempts'] > 0,
        'queued_before_cancel_upstream': upstream['queued_seen'],
        'queued_before_cancel_blood': blood['queued_seen'],
        'queued_prompt_dropped_upstream': len(upstream['payloads']) == 1,
        'queued_prompt_dropped_blood': len(blood['payloads']) == 1,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 1,
        'tool_interrupted_upstream': 'WARN  Tool call interrupted.' in upstream['final_plain'],
        'tool_interrupted_blood': 'WARN  Tool call interrupted.' in blood['final_plain'],
        'ignore_descendant_cleaned_upstream': upstream['ignore_pid_gone'],
        'ignore_descendant_cleaned_blood': blood['ignore_pid_gone'],
        'queued_prompt_not_in_transcript_upstream': QUEUED not in upstream['final_plain'],
        'queued_prompt_not_in_transcript_blood': QUEUED not in blood['final_plain'],
        'no_incorrect_continuation_upstream': 'queued prompt incorrectly continued' not in upstream['final_plain'],
        'no_incorrect_continuation_blood': 'queued prompt incorrectly continued' not in blood['final_plain'],
    }
    reports = {}
    qexp.compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove cancellation coverage for a visible user prompt accepted before the cancel request: it is dropped with the canceled turn rather than folded or run afterward, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 80x30 with a deterministic loopback Anthropic SSE server. The first model step executes a foreground Python process that has already installed a SIGINT ignore handler. After upstream queue-cache settling, the harness arms Escape cancellation, submits a visible queued prompt behind the busy tool, proves that the queue pill appears, presses Escape once more before the two-second arming deadline, and verifies that the queued prompt neither reaches the provider nor appears in the final transcript. Canonical terminal cells plus SGR are compared with dynamic placeholder/spinner/duration phases normalized; decoded provider wires are compared after machine-path normalization.',
        'scope_limitations': ['Covers one visible non-empty prompt accepted before cancellation behind one safe foreground bash command at 80x30. A post-cancel accepted prompt cannot be separated reliably in this interactive fixture because upstream settles local cancellation in tens of milliseconds and terminal escape-key parsing imposes a similar delay; RunID/noninteractive callers, client/server transport races, hidden continuations, entries already consumed by PrepareStep, repeated cancels, concurrent sessions, queue-clear ordering breadth, narrow sizes/themes, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {'armed_attempts': upstream['armed_attempts'], 'queued_seen': upstream['queued_seen'], 'ignore_pid_gone': upstream['ignore_pid_gone'], 'before_second': upstream['before_second_plain'], 'after_second': upstream['after_second_plain'], 'payloads': up_payloads},
        'blood': {'armed_attempts': blood['armed_attempts'], 'queued_seen': blood['queued_seen'], 'ignore_pid_gone': blood['ignore_pid_gone'], 'before_second': blood['before_second_plain'], 'after_second': blood['after_second_plain'], 'payloads': blood_payloads},
        'row_reports': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    pathlib.Path('docs/ux/tui-cancel-queued-prompt-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k, v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())
