#!/usr/bin/env python3
"""Paired physical proof for multiple tool calls in one assistant response."""
import hashlib
import json
import pathlib
import shutil
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import coder_file_tool_wire as filewire
import tui_agent_subprocess as base


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class ParallelHandler(filewire.FileToolHandler):
    parallel_calls = []

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        filewire.FileToolHandler.chat_payloads.append(payload)
        messages = payload.get("messages", [])
        tool_count = sum(1 for message in messages if message.get("role") == "tool")
        calls = type(self).parallel_calls
        if tool_count == 0 and calls:
            self.send_headers()
            self.write(base.sse_chunk({"role": "assistant"}))
            starts = []
            for index, (name, _args) in enumerate(calls):
                starts.append({"id": f"parallel_{index}", "type": "function", "index": index, "function": {"name": name, "arguments": ""}})
            self.write(base.sse_chunk({"tool_calls": starts}))
            chunks = []
            for index, (_name, args) in enumerate(calls):
                chunks.append({"index": index, "function": {"arguments": json.dumps(args, separators=(",", ":"))}})
            self.write(base.sse_chunk({"tool_calls": chunks}))
            self.write(base.sse_chunk({}, "tool_calls"))
            self.write("data: [DONE]\n\n")
            return
        body = self.finish_payload("done").encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: coder_parallel_tool_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-parallel-wire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), ParallelHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cases = [
        {
            "name": "view_glob_parallel",
            "yolo": False,
            "calls": [("view", {"file_path": "a.txt"}), ("glob", {"pattern": "*.txt"})],
            "expect_sequential_sleep": False,
        },
        {
            "name": "two_sleep_bash_parallel_shape",
            "yolo": True,
            "calls": [
                ("bash", {"command": "sleep 1; printf one", "description": "first measured sleep"}),
                ("bash", {"command": "sleep 1; printf two", "description": "second measured sleep"}),
            ],
            "expect_sequential_sleep": True,
        },
    ]
    results = {}
    try:
        for case in cases:
            ParallelHandler.parallel_calls = case["calls"]
            case_root = root / case["name"]
            sides = {}
            for binary, side in ((upstream_bin, "up"), (blood_bin, "bl")):
                filewire.FileToolHandler.chat_payloads = []
                started = time.perf_counter()
                proc, payloads, project, data = filewire.run_side(binary, case_root / side, server.server_port, "", {}, case["yolo"])
                elapsed = time.perf_counter() - started
                normalized = [filewire.normalize_json(payload, project, data) for payload in payloads]
                sides[side] = {"proc": proc, "payloads": normalized, "elapsed": elapsed}
            up, blood = sides["up"], sides["bl"]
            result = {
                "returncodes_equal_zero": up["proc"].returncode == 0 and blood["proc"].returncode == 0,
                "payload_count_exact": len(up["payloads"]) == 2 and len(blood["payloads"]) == 2,
                "all_requests_exact": up["payloads"] == blood["payloads"],
                "tool_result_count_exact": True,
                "sleep_behavior_matches_upstream_sequential": True,
                "upstream_elapsed_seconds": round(up["elapsed"], 6),
                "blood_elapsed_seconds": round(blood["elapsed"], 6),
            }
            if result["payload_count_exact"]:
                up_tools = [m for m in up["payloads"][1].get("messages", []) if m.get("role") == "tool"]
                blood_tools = [m for m in blood["payloads"][1].get("messages", []) if m.get("role") == "tool"]
                result["tool_result_count_exact"] = len(up_tools) == len(case["calls"]) and len(blood_tools) == len(case["calls"])
                result["upstream_tool_results"] = up_tools
                result["blood_tool_results"] = blood_tools
            if case["expect_sequential_sleep"]:
                result["sleep_behavior_matches_upstream_sequential"] = up["elapsed"] >= 1.8 and blood["elapsed"] >= 1.8
            result["upstream_requests"] = up["payloads"]
            result["blood_requests"] = blood["payloads"]
            result["passed"] = all(value for key, value in result.items() if isinstance(value, bool))
            results[case["name"]] = result
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)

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
        "scope": "physical paired loopback proof at exact upstream SHA for two tool calls carried in one assistant response. Compares complete decoded request sequences after normalizing only machine-specific project/data paths and separately measures whether two one-second bash calls execute sequentially like upstream at this revision.",
        "known_gaps": [
            "only independent successful calls are measured; interdependent ordering, shared-file races, cancellation mid-batch, one failing plus one succeeding, permission prompts, streaming cards, true concurrency timing under varied workloads, restored sessions, and MCP/custom parallel behavior remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-parallel-tool-wire-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in results.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
