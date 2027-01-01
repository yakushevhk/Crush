#!/usr/bin/env python3
"""Paired physical wire/timing proof for same-message parallel fetch execution."""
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


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class ParallelFetchHandler(bp.BenchHandler):
    fetch_events = []
    fetch_lock = threading.Lock()
    chat_lock = threading.Lock()

    def do_GET(self):
        if not (self.path.startswith("/slow-one") or self.path.startswith("/slow-two")):
            self.send_response(404)
            self.send_header("content-length", "0")
            self.end_headers()
            return
        started = time.monotonic()
        time.sleep(0.9)
        body = (b"parallel one\n" if self.path.startswith("/slow-one") else b"parallel two\n")
        self.send_response(200)
        self.send_header("content-type", "text/plain; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        ended = time.monotonic()
        with type(self).fetch_lock:
            type(self).fetch_events.append({"path": self.path.split("?", 1)[0], "started": started, "ended": ended})

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        with type(self).chat_lock:
            type(self).chat_payloads.append(payload)
        tool_count = sum(1 for message in payload.get("messages", []) if message.get("role") == "tool")
        if tool_count == 0:
            port = self.server.server_port
            one = json.dumps({"url": f"http://127.0.0.1:{port}/slow-one", "format": "text"}, separators=(",", ":"))
            two = json.dumps({"url": f"http://127.0.0.1:{port}/slow-two", "format": "text"}, separators=(",", ":"))
            self.send_headers()
            self.write(base.sse_chunk({"role": "assistant"}))
            self.write(base.sse_chunk({"tool_calls": [{"id": "parallel_call_one", "type": "function", "index": 0, "function": {"name": "fetch", "arguments": ""}}]}))
            self.write(base.sse_chunk({"tool_calls": [{"index": 0, "function": {"arguments": one}}]}))
            self.write(base.sse_chunk({"tool_calls": [{"id": "parallel_call_two", "type": "function", "index": 1, "function": {"name": "fetch", "arguments": ""}}]}))
            self.write(base.sse_chunk({"tool_calls": [{"index": 1, "function": {"arguments": two}}]}))
            self.write(base.sse_chunk({}, "tool_calls"))
            self.write("data: [DONE]\n\n")
            return
        body = self.finish_payload("parallel done").encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_side(binary, side_root, port):
    import os
    side_root.mkdir(parents=True)
    project = bp.make_project(side_root, port)
    data = side_root / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    command = [binary, "--cwd", str(project), "--data-dir", str(data), "--yolo", "run", "-q", "x"]
    before = len(ParallelFetchHandler.chat_payloads)
    started = time.monotonic()
    proc = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    elapsed = time.monotonic() - started
    with ParallelFetchHandler.chat_lock:
        payloads = [payload for payload in ParallelFetchHandler.chat_payloads[before:] if payload.get("tools")]
    return proc, payloads, project, data, elapsed


def events_since(index):
    with ParallelFetchHandler.fetch_lock:
        return list(ParallelFetchHandler.fetch_events[index:])


def overlap_seconds(events):
    if len(events) < 2:
        return 0.0
    return max(0.0, min(event["ended"] for event in events) - max(event["started"] for event in events))


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: coder_parallel_fetch_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-parallel-fetch-wire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), ParallelFetchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    results = {}
    try:
        ParallelFetchHandler.chat_payloads = []
        ParallelFetchHandler.fetch_events = []
        up_proc, up_payloads, up_project, up_data, up_elapsed = run_side(upstream_bin, root / "up", server.server_port)
        up_events = events_since(0)
        blood_event_index = len(ParallelFetchHandler.fetch_events)
        blood_payload_index = len(ParallelFetchHandler.chat_payloads)
        blood_proc, blood_payloads, blood_project, blood_data, blood_elapsed = run_side(blood_bin, root / "bl", server.server_port)
        blood_events = events_since(blood_event_index)
        up_norm = [filewire.normalize_json(payload, up_project, up_data) for payload in up_payloads]
        blood_norm = [filewire.normalize_json(payload, blood_project, blood_data) for payload in blood_payloads]
        up_tools = [m for payload in up_norm[1:] for m in payload.get("messages", []) if m.get("role") == "tool"]
        blood_tools = [m for payload in blood_norm[1:] for m in payload.get("messages", []) if m.get("role") == "tool"]
        up_overlap = overlap_seconds(up_events)
        blood_overlap = overlap_seconds(blood_events)
        up_start_spread = max((event["started"] for event in up_events), default=0.0) - min((event["started"] for event in up_events), default=0.0) if up_events else 999.0
        blood_start_spread = max((event["started"] for event in blood_events), default=0.0) - min((event["started"] for event in blood_events), default=0.0) if blood_events else 999.0
        result = {
            "returncodes_equal_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
            "payload_count_exact": len(up_payloads) == 2 and len(blood_payloads) == 2,
            "all_requests_exact": up_norm == blood_norm,
            "tool_message_order_exact": [m.get("tool_call_id") for m in up_tools] == ["parallel_call_one", "parallel_call_two"] and [m.get("tool_call_id") for m in blood_tools] == ["parallel_call_one", "parallel_call_two"],
            "upstream_two_fetches": len(up_events) == 2,
            "blood_two_fetches": len(blood_events) == 2,
            "upstream_parallel_overlap": up_overlap > 0.35,
            "blood_parallel_overlap": blood_overlap > 0.35,
            "upstream_start_spread_under_half_second": up_start_spread < 0.5,
            "blood_start_spread_under_half_second": blood_start_spread < 0.5,
            "upstream_stdout": up_proc.stdout[-1000:],
            "blood_stdout": blood_proc.stdout[-1000:],
            "upstream_stderr": up_proc.stderr[-1000:],
            "blood_stderr": blood_proc.stderr[-1000:],
            "upstream_events": up_events,
            "blood_events": blood_events,
            "upstream_overlap_seconds": up_overlap,
            "blood_overlap_seconds": blood_overlap,
            "upstream_start_spread_seconds": up_start_spread,
            "blood_start_spread_seconds": blood_start_spread,
            "upstream_process_seconds": up_elapsed,
            "blood_process_seconds": blood_elapsed,
            "upstream_tool_messages": up_tools,
            "blood_tool_messages": blood_tools,
            "upstream_second_request": up_norm[1] if len(up_norm) > 1 else {},
            "blood_second_request": blood_norm[1] if len(blood_norm) > 1 else {},
        }
        result["passed"] = all(value for value in result.values() if isinstance(value, bool))
        results["same_message_two_fetch_calls"] = result
    finally:
        server.shutdown()
        server.server_close()

    structural = {f"{name}.{key}": value for name, result in results.items() for key, value in result.items() if isinstance(value, bool)}
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": upstream_bin,
        "upstream_sha256": sha256(upstream_bin),
        "blood_binary": blood_bin,
        "blood_sha256": sha256(blood_bin),
        "cases": results,
        "structural": structural,
        "scope": "physical paired loopback wire/timing proof at exact upstream SHA. The deterministic mock provider emits two fetch tool calls in one assistant message. Both endpoints sleep 0.9s; overlap and start spread physically distinguish true concurrent execution from sequential execution. Complete decoded provider requests are compared after normalizing only machine-specific project/data paths. Both sides use --yolo so permission prompting is outside this execution-order measurement.",
        "known_gaps": [
            "only two parallel-marked fetch calls in yolo mode are measured; five-worker saturation, mixed parallel/nonparallel encounter order, permission-mediated parallel prompts, cancellation mid-batch, provider-executed calls, invalid/repaired calls, hooks, subagent/MCP parallel tools, stop-turn batch completion, and TUI ordering remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-parallel-fetch-wire-proof-2027-01-01.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "overlap": {"upstream": results["same_message_two_fetch_calls"]["upstream_overlap_seconds"], "blood": results["same_message_two_fetch_calls"]["blood_overlap_seconds"]}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
