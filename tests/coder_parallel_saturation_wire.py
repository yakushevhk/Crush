#!/usr/bin/env python3
"""Paired physical proof for upstream five-slot parallel dispatch saturation."""
import hashlib, json, os, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_file_tool_wire as filewire
import tui_agent_subprocess as base
from coder_parallel_fetch_wire import ParallelFetchHandler

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'
FETCH_DELAY = 0.6
MIXED_COMMAND = "python3 -c 'import time,pathlib;pathlib.Path(\"mixed-time.txt\").write_text(str(time.monotonic_ns()))'"


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class SaturationHandler(ParallelFetchHandler):
    def do_GET(self):
        if not self.path.startswith('/p'):
            self.send_response(404); self.send_header('content-length','0'); self.end_headers(); return
        started = time.monotonic()
        time.sleep(FETCH_DELAY)
        body = ('body ' + self.path.strip('/') + '\n').encode()
        self.send_response(200)
        self.send_header('content-type','text/plain; charset=utf-8')
        self.send_header('content-length',str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass
        ended = time.monotonic()
        with type(self).fetch_lock:
            type(self).fetch_events.append({'path': self.path.split('?',1)[0], 'started': started, 'ended': ended})

    def do_POST(self):
        length = int(self.headers.get('content-length','0'))
        payload = json.loads(self.rfile.read(length))
        with type(self).chat_lock:
            type(self).chat_payloads.append(payload)
        tool_count = sum(1 for message in payload.get('messages',[]) if message.get('role') == 'tool')
        if tool_count == 0:
            port = self.server.server_port
            calls = []
            for index in range(6):
                args = json.dumps({'url':f'http://127.0.0.1:{port}/p{index+1}','format':'text'}, separators=(',',':'))
                calls.extend([
                    base.sse_chunk({'tool_calls':[{'id':f'parallel_call_{index+1}','type':'function','index':index,'function':{'name':'fetch','arguments':''}}]}),
                    base.sse_chunk({'tool_calls':[{'index':index,'function':{'arguments':args}}]}),
                ])
            bash_args = json.dumps({'command':MIXED_COMMAND,'description':'Mark mixed dispatch'}, separators=(',',':'))
            calls.extend([
                base.sse_chunk({'tool_calls':[{'id':'mixed_bash','type':'function','index':6,'function':{'name':'bash','arguments':''}}]}),
                base.sse_chunk({'tool_calls':[{'index':6,'function':{'arguments':bash_args}}]}),
            ])
            self.send_headers()
            self.write(base.sse_chunk({'role':'assistant'}))
            for chunk in calls:
                self.write(chunk)
            self.write(base.sse_chunk({}, 'tool_calls'))
            self.write(base.sse_chunk({}, usage={'prompt_tokens': 4, 'completion_tokens': 5, 'total_tokens': 9}))
            self.write('data: [DONE]\n\n')
            return
        body = self.finish_payload('saturation done').encode()
        self.send_response(200)
        self.send_header('content-type','text/event-stream')
        self.send_header('content-length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_side(binary, side_root, port):
    side_root.mkdir(parents=True)
    project = bp.make_project(side_root, port)
    data = side_root / 'data'
    data.mkdir()
    env = os.environ.copy()
    env.update({
        'CRUSH_DISABLE_METRICS': '1',
        'CRUSH_DISABLE_PROVIDER_AUTO_UPDATE': '1',
        'HTTPS_PROXY': 'http://127.0.0.1:1',
        'NO_PROXY': '127.0.0.1,localhost',
    })
    command = [binary, '--cwd', str(project), '--data-dir', str(data), '--yolo', 'run', '-q', 'x']
    before_payloads = len(SaturationHandler.chat_payloads)
    before_events = len(SaturationHandler.fetch_events)
    started = time.monotonic()
    proc = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    elapsed = time.monotonic() - started
    with SaturationHandler.chat_lock:
        payloads = [p for p in SaturationHandler.chat_payloads[before_payloads:] if p.get('tools')]
    with SaturationHandler.fetch_lock:
        events = list(SaturationHandler.fetch_events[before_events:])
    marker = project / 'mixed-time.txt'
    bash_started = int(marker.read_text()) / 1e9 if marker.exists() else 0.0
    return proc, payloads, events, project, data, elapsed, bash_started


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: coder_parallel_saturation_wire.py UPSTREAM_BINARY BLOOD_BINARY')
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix='crush-parallel-saturation-'))
    server = ThreadingHTTPServer(('127.0.0.1',0), SaturationHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        SaturationHandler.chat_payloads = []
        SaturationHandler.fetch_events = []
        up_proc, up_payloads, up_events, up_project, up_data, up_elapsed, up_bash = run_side(upstream_bin, root/'up', server.server_port)
        blood_proc, blood_payloads, blood_events, blood_project, blood_data, blood_elapsed, blood_bash = run_side(blood_bin, root/'bl', server.server_port)
    finally:
        server.shutdown(); server.server_close(); thread.join(3); shutil.rmtree(root, ignore_errors=True)

    up_norm = [filewire.normalize_json(p, up_project, up_data) for p in up_payloads]
    blood_norm = [filewire.normalize_json(p, blood_project, blood_data) for p in blood_payloads]
    up_tools = [m for p in up_norm[1:] for m in p.get('messages',[]) if m.get('role') == 'tool']
    blood_tools = [m for p in blood_norm[1:] for m in p.get('messages',[]) if m.get('role') == 'tool']
    expected_order = [f'parallel_call_{i}' for i in range(1,7)] + ['mixed_bash']

    def stats(events, bash_started, elapsed):
        if len(events) != 6 or bash_started <= 0:
            return {'valid': False}
        ordered = sorted(events, key=lambda e:e['path'])
        first5 = ordered[:5]
        sixth = ordered[5]
        first_start = min(e['started'] for e in first5)
        first_end = min(e['ended'] for e in first5)
        return {
            'valid': True,
            'first5_spread': max(e['started'] for e in first5) - first_start,
            'sixth_delay': sixth['started'] - first_start,
            'bash_after_first_completion': bash_started - first_end,
            'overlap_first5': min(e['ended'] for e in first5) - max(e['started'] for e in first5),
            'elapsed': elapsed,
            'ordered_events': ordered,
            'bash_started': bash_started,
        }

    up_stats = stats(up_events, up_bash, up_elapsed)
    blood_stats = stats(blood_events, blood_bash, blood_elapsed)
    structural = {
        'returncodes_equal_zero': up_proc.returncode == 0 and blood_proc.returncode == 0,
        'payload_count_exact': len(up_payloads) == 2 and len(blood_payloads) == 2,
        'all_requests_exact': up_norm == blood_norm,
        'tool_message_order_exact': [m.get('tool_call_id') for m in up_tools] == expected_order and [m.get('tool_call_id') for m in blood_tools] == expected_order,
        'upstream_six_fetches_and_marker': len(up_events) == 6 and up_bash > 0,
        'blood_six_fetches_and_marker': len(blood_events) == 6 and blood_bash > 0,
        'upstream_first5_start_together': up_stats.get('first5_spread', 99) < 0.2,
        'blood_first5_start_together': blood_stats.get('first5_spread', 99) < 0.2,
        'upstream_first5_overlap': up_stats.get('overlap_first5', 0) > 0.25,
        'blood_first5_overlap': blood_stats.get('overlap_first5', 0) > 0.25,
        'upstream_sixth_backpressured': up_stats.get('sixth_delay', 0) > 0.35,
        'blood_sixth_backpressured': blood_stats.get('sixth_delay', 0) > 0.35,
        'upstream_bash_backpressured': up_stats.get('bash_after_first_completion', -1) > -0.08,
        'blood_bash_backpressured': blood_stats.get('bash_after_first_completion', -1) > -0.08,
    }
    structural['passed'] = all(structural.values())
    artifact = {
        'date': '2027-01-01',
        'upstream_revision': UPSTREAM_SHA,
        'purpose': 'Prove five-slot saturation/backpressure for six parallel fetch calls followed by a nonparallel bash call, including original provider wire/result order.',
        'method': 'Two noninteractive --yolo runs against one deterministic loopback server. Each of six fetch endpoints sleeps 0.6 seconds. The bash tool writes Python monotonic time, the same clock family used by the server, so dispatch backpressure can be compared across processes. Complete decoded provider payloads are compared after machine-specific path normalization.',
        'scope_limitations': ['Covers one six-fetch plus bash batch in --yolo mode. Permission-mediated backpressure, cancellation, hooks, provider-executed tools, MCP/subagent tools, TUI saturation rendering, process restart, and pixel parity remain open.'],
        'upstream_binary': upstream_bin,
        'blood_binary': blood_bin,
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'upstream_stats': up_stats,
        'blood_stats': blood_stats,
        'upstream_stdout': up_proc.stdout[-1000:],
        'blood_stdout': blood_proc.stdout[-1000:],
        'upstream_stderr': up_proc.stderr[-1000:],
        'blood_stderr': blood_proc.stderr[-1000:],
        'upstream_payloads': up_norm,
        'blood_payloads': blood_norm,
        'structural': structural,
        'passed': structural['passed'],
    }
    path = pathlib.Path('docs/ux/coder-parallel-saturation-wire-proof-2027-01-01.json')
    path.write_text(json.dumps(artifact, indent=2, sort_keys=True)+'\n')
    print(json.dumps({'passed': artifact['passed'], 'failed': [k for k,v in structural.items() if not v], 'upstream': {k:up_stats.get(k) for k in ['first5_spread','sixth_delay','bash_after_first_completion','overlap_first5','elapsed']}, 'blood': {k:blood_stats.get(k) for k in ['first5_spread','sixth_delay','bash_after_first_completion','overlap_first5','elapsed']}}))
    return 0 if artifact['passed'] else 1

if __name__ == '__main__':
    sys.exit(main())
