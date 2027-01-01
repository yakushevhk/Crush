#!/usr/bin/env python3
"""Paired wire proof for an unrepairable invalid call in a parallel batch."""
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_file_tool_wire as filewire
import tui_agent_subprocess as base

UPSTREAM_SHA = 'b97e2cce1646ced0bcce9429ddc1ac8035cd56e9'


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class ParallelInvalidHandler(bp.BenchHandler):
    fetch_events = []
    fetch_lock = threading.Lock()
    chat_lock = threading.Lock()

    def do_GET(self):
        if not (self.path.startswith('/valid-one') or self.path.startswith('/repair-two')):
            self.send_response(404)
            self.send_header('content-length', '0')
            self.end_headers()
            return
        started = time.monotonic()
        time.sleep(0.9)
        body = (b'valid one\n' if self.path.startswith('/valid-one') else b'ordinary two\n')
        self.send_response(200)
        self.send_header('content-type', 'text/plain; charset=utf-8')
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        ended = time.monotonic()
        with type(self).fetch_lock:
            type(self).fetch_events.append({'path': self.path.split('?',1)[0], 'started': started, 'ended': ended})

    def do_POST(self):
        length = int(self.headers.get('content-length','0'))
        payload = json.loads(self.rfile.read(length))
        with type(self).chat_lock:
            type(self).chat_payloads.append(payload)
        tool_count = sum(1 for message in payload.get('messages',[]) if message.get('role') == 'tool')
        if payload.get('tools') and tool_count == 0:
            port = self.server.server_port
            valid = json.dumps({'url':f'http://127.0.0.1:{port}/valid-one','format':'text'}, separators=(',',':'))
            self.send_headers()
            self.write(base.sse_chunk({'role':'assistant'}))
            self.write(base.sse_chunk({'tool_calls':[{'id':'invalid_call_one','type':'function','index':0,'function':{'name':'fetch','arguments':''}}]}))
            # Deliberately truncated JSON. jsonrepair can close the object but
            # cannot invent the required url, so the invalid result must keep
            # the original parse-validation failure as upstream does.
            self.write(base.sse_chunk({'tool_calls':[{'index':0,'function':{'arguments':'{"format":'}}]}))
            self.write(base.sse_chunk({'tool_calls':[{'id':'valid_call_two','type':'function','index':1,'function':{'name':'fetch','arguments':''}}]}))
            self.write(base.sse_chunk({'tool_calls':[{'index':1,'function':{'arguments':valid}}]}))
            self.write(base.sse_chunk({}, 'tool_calls'))
            self.write('data: [DONE]\n\n')
            return
        body = self.finish_payload('parallel invalid done').encode()
        self.send_response(200)
        self.send_header('content-type', 'text/event-stream')
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_side(binary, side_root, port):
    import os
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
    before = len(ParallelInvalidHandler.chat_payloads)
    started = time.monotonic()
    proc = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    elapsed = time.monotonic() - started
    with ParallelInvalidHandler.chat_lock:
        payloads = [payload for payload in ParallelInvalidHandler.chat_payloads[before:] if payload.get('tools')]
    return proc, payloads, project, data, elapsed


def events_since(index):
    with ParallelInvalidHandler.fetch_lock:
        return list(ParallelInvalidHandler.fetch_events[index:])


def overlap_seconds(events):
    if len(events) < 2:
        return 0.0
    return max(0.0, min(event['ended'] for event in events) - max(event['started'] for event in events))


def assistant_tool_calls(payloads):
    for payload in payloads[1:]:
        for message in payload.get('messages',[]):
            if message.get('role') == 'assistant' and message.get('tool_calls'):
                return message['tool_calls']
    return []


def main():
    if len(sys.argv) != 3:
        raise SystemExit('usage: coder_parallel_invalid_wire.py UPSTREAM_BINARY BLOOD_BINARY')
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix='crush-parallel-invalid-wire-'))
    server = ThreadingHTTPServer(('127.0.0.1', 0), ParallelInvalidHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        ParallelInvalidHandler.chat_payloads = []
        ParallelInvalidHandler.fetch_events = []
        up_proc, up_payloads, up_project, up_data, up_elapsed = run_side(upstream_bin, root / 'up', server.server_port)
        up_events = events_since(0)
        blood_event_index = len(ParallelInvalidHandler.fetch_events)
        blood_proc, blood_payloads, blood_project, blood_data, blood_elapsed = run_side(blood_bin, root / 'bl', server.server_port)
        blood_events = events_since(blood_event_index)
    finally:
        server.shutdown(); server.server_close()
    up_norm = [filewire.normalize_json(payload, up_project, up_data) for payload in up_payloads]
    blood_norm = [filewire.normalize_json(payload, blood_project, blood_data) for payload in blood_payloads]
    up_calls = assistant_tool_calls(up_norm)
    blood_calls = assistant_tool_calls(blood_norm)
    up_tools = [m for payload in up_norm[1:] for m in payload.get('messages',[]) if m.get('role') == 'tool']
    blood_tools = [m for payload in blood_norm[1:] for m in payload.get('messages',[]) if m.get('role') == 'tool']
    up_overlap = overlap_seconds(up_events)
    blood_overlap = overlap_seconds(blood_events)
    up_start_spread = (max((e['started'] for e in up_events), default=0.0) - min((e['started'] for e in up_events), default=0.0)) if up_events else 999.0
    blood_start_spread = (max((e['started'] for e in blood_events), default=0.0) - min((e['started'] for e in blood_events), default=0.0)) if blood_events else 999.0
    comparisons = {
        'returncodes_equal_zero': up_proc.returncode == 0 and blood_proc.returncode == 0,
        'payload_count_exact': len(up_payloads) == 2 and len(blood_payloads) == 2,
        'all_requests_exact': up_norm == blood_norm,
        'upstream_invalid_name_retained': len(up_calls) == 2 and up_calls[0].get('function',{}).get('name') == 'fetch',
        'blood_invalid_name_retained': len(blood_calls) == 2 and blood_calls[0].get('function',{}).get('name') == 'fetch',
        'tool_message_order_exact': [m.get('tool_call_id') for m in up_tools] == ['invalid_call_one','valid_call_two'] and [m.get('tool_call_id') for m in blood_tools] == ['invalid_call_one','valid_call_two'],
        'upstream_one_fetch': len(up_events) == 1,
        'blood_one_fetch': len(blood_events) == 1,
        'upstream_valid_fetch_waited': len(up_events) == 1 and up_events[0]["ended"] - up_events[0]["started"] > 0.7,
        'blood_valid_fetch_waited': len(blood_events) == 1 and blood_events[0]["ended"] - blood_events[0]["started"] > 0.7,
        'upstream_only_valid_endpoint': all(e["path"] == "/valid-one" for e in up_events),
        'blood_only_valid_endpoint': all(e["path"] == "/valid-one" for e in blood_events),
        'stderr_empty': not up_proc.stderr and not blood_proc.stderr,
    }
    passed = sum(1 for value in comparisons.values() if value)
    artifact = {
        'date': '2027-01-01',
        'passed': passed == len(comparisons),
        'passed_count': passed,
        'comparison_count': len(comparisons),
        'upstream_sha256': sha256(upstream_bin),
        'blood_sha256': sha256(blood_bin),
        'comparisons': comparisons,
        'upstream': {
            'events': up_events,
            'overlap_seconds': up_overlap,
            'start_spread_seconds': up_start_spread,
            'process_seconds': up_elapsed,
            'assistant_tool_calls': up_calls,
            'tool_messages': up_tools,
            'payloads': up_norm,
            'stdout': up_proc.stdout[-1000:],
            'stderr': up_proc.stderr[-1000:],
        },
        'blood': {
            'events': blood_events,
            'overlap_seconds': blood_overlap,
            'start_spread_seconds': blood_start_spread,
            'process_seconds': blood_elapsed,
            'assistant_tool_calls': blood_calls,
            'tool_messages': blood_tools,
            'payloads': blood_norm,
            'stdout': blood_proc.stdout[-1000:],
            'stderr': blood_proc.stderr[-1000:],
        },
        'purpose': 'Prove against exact upstream revision ' + UPSTREAM_SHA + ' that an unrepairable malformed fetch call inside a same-message parallel batch keeps the original invalid validation error, does not execute, does not request its endpoint, and still preserves original tool-result ordering beside a valid concurrent fetch.',
        'method': 'Paired noninteractive loopback runs with one deterministic OpenAI-compatible SSE server. The valid endpoint sleeps 0.9 seconds. Complete decoded provider payloads are compared after only project/data-path normalization; both sides run with --yolo to keep permission UX outside this invalid-batch measurement.',
        'scope_limitations': ['Covers one malformed first call plus one valid fetch in a two-call batch. Timing concurrency of the invalid callback is not externally visible, case/markup/alias breadth, schema type errors, duplicate keys, huge arguments, provider-executed calls, hooks, permission-mediated prompts, MCP/custom/subagent tools, TUI rendering, cancellation interaction, saturated batches, and pixel parity remain open.'],
    }
    pathlib.Path('docs/ux/coder-parallel-invalid-wire-proof-2027-01-01.json').write_text(json.dumps(artifact, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'passed': artifact['passed'], 'passed_count': passed, 'comparison_count': len(comparisons), 'failed': sorted(k for k,v in comparisons.items() if not v), 'overlap': {'upstream': up_overlap, 'blood': blood_overlap}, 'upstream_events': up_events, 'blood_events': blood_events}, indent=2, sort_keys=True))
    if not artifact['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
