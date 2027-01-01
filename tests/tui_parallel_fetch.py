#!/usr/bin/env python3
"""Paired physical proof for visible same-message parallel fetch cards."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_file_tool_wire as filewire
import tui_agent_subprocess as base
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import parse_cells

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def terminal_rows(raw, rows):
    lines = raw.splitlines()
    return [parse_cells(lines[row]) if row < len(lines) else [] for row in rows]


def normalize_digits(cells):
    text = ''.join(ch for ch, _ in cells)
    # Only wall-clock/timer digits are inherently nondeterministic. Ports are
    # identical because both sides share one fixture server, so they remain exact.
    if 'Running ' not in text and 'took=' not in text and ' via ' not in text:
        return cells
    return [('0' if ch.isdigit() else ch, style) for ch, style in cells]


def plain_lines(raw):
    lines = raw.splitlines()
    out = []
    for line in lines:
        out.append(''.join(ch for ch, _ in parse_cells(line)).rstrip())
    return out


class ParallelTuiHandler(BaseHTTPRequestHandler):
    payloads = []
    errors = []
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.startswith('/slow-one'):
            delay = 0.8
            body = b'parallel one\n'
        elif self.path.startswith('/slow-two'):
            delay = 0.35
            body = b'parallel two\n'
        else:
            self.send_response(404); self.send_header('content-length','0'); self.end_headers(); return
        time.sleep(delay)
        self.send_response(200)
        self.send_header('content-type', 'text/plain; charset=utf-8')
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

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
                one = json.dumps({'url':f'http://127.0.0.1:{port}/slow-one','format':'text'}, separators=(',',':'))
                two = json.dumps({'url':f'http://127.0.0.1:{port}/slow-two','format':'text'}, separators=(',',':'))
                for chunk in [
                    base.sse_chunk({'role':'assistant'}),
                    base.sse_chunk({'tool_calls':[{'id':'parallel_call_one','type':'function','index':0,'function':{'name':'fetch','arguments':''}}]}),
                    base.sse_chunk({'tool_calls':[{'index':0,'function':{'arguments':one}}]}),
                    base.sse_chunk({'tool_calls':[{'id':'parallel_call_two','type':'function','index':1,'function':{'name':'fetch','arguments':''}}]}),
                    base.sse_chunk({'tool_calls':[{'index':1,'function':{'arguments':two}}]}),
                    base.sse_chunk({}, 'tool_calls'),
                    'data: [DONE]\n\n',
                ]:
                    self.wfile.write(chunk.encode())
                    self.wfile.flush()
                return
            self.wfile.write(base.sse_chunk({'role':'assistant'}).encode())
            self.wfile.write(base.sse_chunk({'content':'parallel done'}).encode())
            self.wfile.write(base.sse_chunk({}, 'stop').encode())
            self.wfile.write(base.sse_chunk({}, usage={'prompt_tokens': 4, 'completion_tokens': 5, 'total_tokens': 9}).encode())
            self.wfile.write(b'data: [DONE]\n\n')
        except Exception as exc:
            type(self).errors.append(repr(exc))


def run_side(binary, side, project, root, out_dir):
    data = root / f'data-{side}'
    data.mkdir()
    session, _ = bp.launch(binary, side, project, data, 100, 30, 'parallelfetch' + side, global_data=root / f'global-{side}')
    with ParallelTuiHandler.lock:
        start_count = len(ParallelTuiHandler.payloads)
    try:
        if not bp.wait_text(session, 'NORMAL', timeout=8)[0]:
            raise RuntimeError(side + ' did not reach landing')
        bp.send(session, 'x')
        time.sleep(0.08)
        bp.send(session, 'Enter')
        time.sleep(0.3)
        running_raw = capture_sgr(session, out_dir / f'{side}-running.sgr.txt')
        time.sleep(0.36)
        mid_raw = capture_sgr(session, out_dir / f'{side}-mid.sgr.txt')
        if not bp.wait_text(session, 'parallel done', timeout=5)[0]:
            raise RuntimeError(side + ' final text missing')
        time.sleep(0.25)
        final_raw = capture_sgr(session, out_dir / f'{side}-final.sgr.txt')
        with ParallelTuiHandler.lock:
            payloads = [p for p in ParallelTuiHandler.payloads[start_count:] if p.get('tools')]
        rows = list(range(3, 22))
        return {
            'running_rows': terminal_rows(running_raw, rows),
            'mid_rows': terminal_rows(mid_raw, rows),
            'final_rows': terminal_rows(final_raw, rows),
            'running_plain': running_raw,
            'mid_plain': mid_raw,
            'final_plain': final_raw,
            'running_lines': plain_lines(running_raw),
            'mid_lines': plain_lines(mid_raw),
            'final_lines': plain_lines(final_raw),
            'payloads': payloads,
        }
    finally:
        subprocess.run(['tmux','kill-session','-t',session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def compare_exact_rows(comparisons, reports, prefix, up_rows, blood_rows):
    for index, (up, blood) in enumerate(zip(up_rows, blood_rows)):
        cmp = compare_rows(normalize_digits(up), normalize_digits(blood))
        reports[prefix + str(index)] = cmp
        comparisons[prefix + str(index) + '_canonical_cell_sgr_exact'] = cmp['cells'] == 0


def count_running(lines):
    return sum(1 for line in lines if line.strip().startswith('Running '))


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: tui_parallel_fetch.py UPSTREAM_BIN BLOOD_BIN')
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix='parallel-fetch-tui-proof-'))
    out_dir = pathlib.Path('docs/ux/parallel-fetch')
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    server = ThreadingHTTPServer(('127.0.0.1', 0), ParallelTuiHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = bp.make_project(root, server.server_port)
        config = json.loads((project / 'crush.json').read_text())
        config['permissions']['allowed_tools'] = ['fetch']
        (project / 'crush.json').write_text(json.dumps(config))
        ParallelTuiHandler.payloads = []
        ParallelTuiHandler.errors = []
        upstream = run_side(upstream_bin, 'upstream', project, root, out_dir)
        blood = run_side(blood_bin, 'blood', project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_payloads = [filewire.normalize_json(p, root / 'project', root / 'data-upstream') for p in upstream['payloads']]
    blood_payloads = [filewire.normalize_json(p, root / 'project', root / 'data-blood') for p in blood['payloads']]
    comparisons = {
        'server_errors_empty': not ParallelTuiHandler.errors,
        'two_tool_payloads_each': len(upstream['payloads']) == 2 and len(blood['payloads']) == 2,
        'payloads_exact': up_payloads == blood_payloads and len(up_payloads) == 2,
        'running_single_timer_upstream': count_running(upstream['running_lines']) == 1,
        'running_single_timer_blood': count_running(blood['running_lines']) == 1,
        'mid_single_timer_upstream': count_running(upstream['mid_lines']) == 1,
        'mid_single_timer_blood': count_running(blood['mid_lines']) == 1,
        'mid_fast_result_upstream': 'parallel two' in upstream['mid_plain'],
        'mid_fast_result_blood': 'parallel two' in blood['mid_plain'],
        'mid_slow_result_absent_upstream': 'parallel one' not in upstream['mid_plain'],
        'mid_slow_result_absent_blood': 'parallel one' not in blood['mid_plain'],
        'final_results_upstream': 'parallel one' in upstream['final_plain'] and 'parallel two' in upstream['final_plain'],
        'final_results_blood': 'parallel one' in blood['final_plain'] and 'parallel two' in blood['final_plain'],
        'no_trailing_blank_code_row_upstream': '\n2' not in upstream['final_plain'],
        'no_trailing_blank_code_row_blood': '\n2' not in blood['final_plain'],
    }
    reports = {}
    compare_exact_rows(comparisons, reports, 'running_row', upstream['running_rows'], blood['running_rows'])
    compare_exact_rows(comparisons, reports, 'mid_row', upstream['mid_rows'], blood['mid_rows'])
    compare_exact_rows(comparisons, reports, 'final_row', upstream['final_rows'], blood['final_rows'])
    artifact = {
        'date': '2027-01-01',
        'purpose': 'Prove fullscreen rendering and provider ordering for two same-message parallel fetch calls, including out-of-order completion, against exact upstream revision ' + UPSTREAM_SHA + '.',
        'method': 'Paired real tmux sessions at 100x30 with one deterministic loopback OpenAI-compatible provider/server. The first endpoint sleeps 0.8s and the second 0.35s, so the second result completes while the first is still running. Captures cover both-running, fast-completed/slow-running, and final states. Canonical terminal cells plus SGR are compared on rows 3-21 with digits normalized only on Running/took/turn-metadata timer rows as documented dynamic wall-clock noise; the compared text/order, spacing, colors, and card structure remain exact.',
        'scope_limitations': ['Covers two permission-preapproved fetch calls at 100x30. Saturation at five workers, mixed parallel/nonparallel calls, permission-mediated parallel prompts, live output, bash/nested/MCP tools, cancellation, hidden sessions, resize/themes, and pixel parity remain open.'],
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream': {k:v for k,v in upstream.items() if k not in ('running_rows','mid_rows','final_rows','payloads')},
        'blood': {k:v for k,v in blood.items() if k not in ('running_rows','mid_rows','final_rows','payloads')},
        'upstream_payloads': up_payloads,
        'blood_payloads': blood_payloads,
        'row_canonical': reports,
        'comparisons': comparisons,
        'passed': all(comparisons.values()),
    }
    path = pathlib.Path('docs/ux/tui-parallel-fetch-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k,v in comparisons.items() if not v]}))
    return 0 if artifact['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
