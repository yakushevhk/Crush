#!/usr/bin/env python3
"""Paired physical proof for cancellation during same-message parallel fetch tools."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_file_tool_wire as filewire
import tui_agent_subprocess as base
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import parse_cells

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
INTERRUPTED = 'Tool call interrupted.'


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def terminal_rows(raw, rows):
    lines = raw.splitlines()
    return [parse_cells(lines[row]) if row < len(lines) else [] for row in rows]


def normalize_digits(cells):
    text = ''.join(ch for ch, _ in cells)
    if 'Running ' not in text and 'took=' not in text and ' via ' not in text:
        return cells
    return [('0' if ch.isdigit() else ch, style) for ch, style in cells]


def plain_lines(raw):
    return [''.join(ch for ch, _ in parse_cells(line)).rstrip() for line in raw.splitlines()]


class ParallelCancelHandler(BaseHTTPRequestHandler):
    payloads = []
    endpoint_events = []
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def do_GET(self):
        if not (self.path.startswith('/cancel-one') or self.path.startswith('/cancel-two')):
            self.send_response(404)
            self.send_header('content-length', '0')
            self.end_headers()
            return
        started = time.monotonic()
        self.send_response(200)
        self.send_header('content-type', 'text/plain; charset=utf-8')
        self.end_headers()
        result = 'completed'
        error = ''
        # No content-length: the body ends only when this handler closes the
        # connection. Heartbeat bytes make an early client close observable
        # within about 100ms instead of after a long fixed sleep.
        for index in range(30):
            time.sleep(0.1)
            try:
                self.wfile.write(('heartbeat-%d\n' % index).encode())
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError) as exc:
                result = 'client_closed'
                error = type(exc).__name__
                break
        with type(self).lock:
            type(self).endpoint_events.append({
                'path': self.path,
                'started': started,
                'ended': time.monotonic(),
                'result': result,
                'error': error,
            })

    def sse(self, text):
        self.wfile.write(text.encode())
        self.wfile.flush()

    def do_POST(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get('content-length','0'))))
            with type(self).lock:
                type(self).payloads.append(payload)
            tool_count = sum(1 for message in payload.get('messages',[]) if message.get('role') == 'tool')
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.end_headers()
            if payload.get('tools') and tool_count == 0:
                port = self.server.server_port
                one = json.dumps({'url':f'http://127.0.0.1:{port}/cancel-one','format':'text'}, separators=(',',':'))
                two = json.dumps({'url':f'http://127.0.0.1:{port}/cancel-two','format':'text'}, separators=(',',':'))
                for chunk in [
                    base.sse_chunk({'role':'assistant'}),
                    base.sse_chunk({'tool_calls':[{'id':'parallel_call_one','type':'function','index':0,'function':{'name':'fetch','arguments':''}}]}),
                    base.sse_chunk({'tool_calls':[{'index':0,'function':{'arguments':one}}]}),
                    base.sse_chunk({'tool_calls':[{'id':'parallel_call_two','type':'function','index':1,'function':{'name':'fetch','arguments':''}}]}),
                    base.sse_chunk({'tool_calls':[{'index':1,'function':{'arguments':two}}]}),
                    base.sse_chunk({}, 'tool_calls'),
                    'data: [DONE]\n\n',
                ]:
                    self.sse(chunk)
                return
            # Title/small-model calls and any unexpected continuation receive a
            # complete ordinary response. The proof separately asserts that no
            # continuation carrying tool results is made after cancellation.
            for chunk in [
                base.sse_chunk({'role':'assistant'}),
                base.sse_chunk({'content':'cancel title'}),
                base.sse_chunk({}, 'stop'),
                base.sse_chunk({}, usage={'prompt_tokens': 4, 'completion_tokens': 5, 'total_tokens': 9}),
                'data: [DONE]\n\n',
            ]:
                self.sse(chunk)
        except Exception:
            pass


def wait_for_interrupted_pair(session, timeout=2.0):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        text = bp.capture(session)
        if text.count(INTERRUPTED) >= 2:
            return True, time.monotonic() - start
        time.sleep(0.02)
    return False, time.monotonic() - start


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 100, 30, 'parallelcancel' + side, global_data=root / f'global-{side}')
    with ParallelCancelHandler.lock:
        payload_start = len(ParallelCancelHandler.payloads)
        endpoint_start = len(ParallelCancelHandler.endpoint_events)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.send(session, 'x')
        time.sleep(0.08)
        bp.send(session, 'Enter')
        if not bp.wait_text(session, 'cancel-two', timeout=4)[0]:
            raise RuntimeError(side + ' parallel cards did not render')
        time.sleep(0.35)
        before_raw = capture_sgr(session, out_dir / f'{side}-before.sgr.txt')
        armed = False
        armed_attempts = 0
        for _ in range(4):
            bp.send(session, 'Escape')
            armed_attempts += 1
            time.sleep(0.15)
            if 'press again' in bp.capture(session):
                armed = True
                break
        if not armed:
            raise RuntimeError(side + ' cancel did not arm')
        cancel_sent = time.monotonic()
        bp.send(session, 'Escape')
        interrupted_seen, interrupt_latency = wait_for_interrupted_pair(session)
        after_raw = capture_sgr(session, out_dir / f'{side}-after-cancel.sgr.txt')
        time.sleep(0.45)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        # Give the heartbeat server enough time to observe whether the client
        # closed the sockets, without waiting for the full uncancelled body.
        deadline = time.monotonic() + 1.1
        while time.monotonic() < deadline:
            with ParallelCancelHandler.lock:
                events = ParallelCancelHandler.endpoint_events[endpoint_start:]
            if len(events) >= 2:
                break
            time.sleep(0.03)
        with ParallelCancelHandler.lock:
            payloads = list(ParallelCancelHandler.payloads[payload_start:])
            endpoints = list(ParallelCancelHandler.endpoint_events[endpoint_start:])
        rows = list(range(3, 22))
        return {
            'armed_attempts': armed_attempts,
            'interrupt_seen': interrupted_seen,
            'interrupt_latency_seconds': interrupt_latency,
            'cancel_sent_monotonic': cancel_sent,
            'before_rows': terminal_rows(before_raw, rows),
            'after_rows': terminal_rows(after_raw, rows),
            'final_rows': terminal_rows(final_raw, rows),
            'before_lines': plain_lines(before_raw),
            'after_lines': plain_lines(after_raw),
            'final_lines': plain_lines(final_raw),
            'payloads': payloads,
            'endpoint_events': endpoints,
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        cmp = compare_rows(normalize_digits(up), normalize_digits(blood))
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_parallel_cancel.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='parallel-cancel-proof-'))
    out_dir = pathlib.Path('docs/ux/parallel-cancel')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    server = ThreadingHTTPServer(('127.0.0.1', 0), ParallelCancelHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = bp.make_project(root, server.server_port)
        config = json.loads((project / 'crush.json').read_text())
        config['permissions']['allowed_tools'] = ['fetch']
        (project / 'crush.json').write_text(json.dumps(config))
        ParallelCancelHandler.payloads = []
        ParallelCancelHandler.endpoint_events = []
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_tool_payloads = [p for p in upstream['payloads'] if p.get('tools')]
    blood_tool_payloads = [p for p in blood['payloads'] if p.get('tools')]
    up_payloads = [filewire.normalize_json(p, root / 'project', root / 'data-upstream') for p in up_tool_payloads]
    blood_payloads = [filewire.normalize_json(p, root / 'project', root / 'data-blood') for p in blood_tool_payloads]
    comparisons = {
        'upstream_cancel_armed': upstream['armed_attempts'] > 0,
        'blood_cancel_armed': blood['armed_attempts'] > 0,
        'upstream_interrupted_pair_visible': upstream['interrupt_seen'],
        'blood_interrupted_pair_visible': blood['interrupt_seen'],
        'upstream_interrupt_under_1_5s': upstream['interrupt_latency_seconds'] < 1.5,
        'blood_interrupt_under_1_5s': blood['interrupt_latency_seconds'] < 1.5,
        'upstream_exactly_one_tool_payload': len(up_tool_payloads) == 1,
        'blood_exactly_one_tool_payload': len(blood_tool_payloads) == 1,
        'provider_wire_exact': up_payloads == blood_payloads,
        'upstream_two_endpoints_started': len(upstream['endpoint_events']) == 2,
        'blood_two_endpoints_started': len(blood['endpoint_events']) == 2,
        'upstream_both_clients_closed_early': len(upstream['endpoint_events']) == 2 and all(e['result'] == 'client_closed' for e in upstream['endpoint_events']),
        'blood_both_clients_closed_early': len(blood['endpoint_events']) == 2 and all(e['result'] == 'client_closed' for e in blood['endpoint_events']),
    }
    row_reports = {}
    compare_exact_rows(comparisons, row_reports, 'before_row_', upstream['before_rows'], blood['before_rows'])
    compare_exact_rows(comparisons, row_reports, 'after_row_', upstream['after_rows'], blood['after_rows'])
    compare_exact_rows(comparisons, row_reports, 'final_row_', upstream['final_rows'], blood['final_rows'])
    passed = sum(1 for ok in comparisons.values() if ok)
    artifact = {
        'date': '2027-01-01',
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {
            'interrupt_latency_seconds': upstream['interrupt_latency_seconds'],
            'endpoint_events': upstream['endpoint_events'],
            'tool_payload_count': len(up_tool_payloads),
            'payloads': up_payloads,
            'before_lines': upstream['before_lines'],
            'after_lines': upstream['after_lines'],
            'final_lines': upstream['final_lines'],
        },
        'blood': {
            'interrupt_latency_seconds': blood['interrupt_latency_seconds'],
            'endpoint_events': blood['endpoint_events'],
            'tool_payload_count': len(blood_tool_payloads),
            'payloads': blood_payloads,
            'before_lines': blood['before_lines'],
            'after_lines': blood['after_lines'],
            'final_lines': blood['final_lines'],
        },
        'comparisons': comparisons,
        'row_reports': row_reports,
        'passed': passed == len(comparisons),
        'passed_count': passed,
        'comparison_count': len(comparisons),
        'purpose': 'Prove cancellation during two same-message parallel fetch calls against exact upstream revision ' + UPSTREAM_SHA + ': both in-flight HTTP clients close early, both cards settle as warning-style interrupted tools, no assistant cancellation banner duplicates the tool outcomes, no continuation with tool results reaches the provider, and canonical terminal cells plus SGR match.',
        'method': 'Paired real tmux sessions at 100x30 sharing one deterministic loopback OpenAI-compatible SSE and heartbeat HTTP fixture. The provider emits two parallel-marked fetch calls in one assistant message. The harness arms upstream two-Escape cancellation, cancels while both requests are in flight, polls until both interrupted warnings are visible, compares canonical cell+SGR rows before/after/final with only wall-clock digits normalized, decodes the single tool-bearing provider payload after machine-path normalization, and requires both heartbeat endpoints to observe early client close rather than body completion.',
        'scope_limitations': ['Covers two parallel-marked fetch calls in yolo-equivalent preapproved configuration at 100x30. Permission-mediated cancellation, mixed parallel/nonparallel batches, saturated batches, partial successful sibling results, cancellation before dispatch, non-fetch network tools, bash/process-group details already covered elsewhere, hidden sessions, duplicate terminal-event architecture, narrow sizes/themes, restart persistence, and pixel parity remain open.'],
    }
    pathlib.Path('docs/ux/tui-parallel-cancel-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'passed_count': passed, 'comparison_count': len(comparisons), 'upstream_latency': upstream['interrupt_latency_seconds'], 'blood_latency': blood['interrupt_latency_seconds'], 'upstream_events': upstream['endpoint_events'], 'blood_events': blood['endpoint_events']}, indent=2, sort_keys=True))
    if not artifact['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
