#!/usr/bin/env python3
"""Paired physical wire proof for subagent provider refusal/truncation stops."""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_agent_subprocess as base
import coder_file_tool_wire as filewire


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class StopHandler(bp.BenchHandler):
    payloads = []
    finish_reason = "stop"
    partial_text = ""
    mode = "finish"

    def finish_payload_reason(self, content, reason):
        chunks = [base.sse_chunk({"role": "assistant"})]
        if content:
            chunks.append(base.sse_chunk({"content": content}))
        chunks.append(base.sse_chunk({}, reason))
        chunks.append(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
        chunks.append("data: [DONE]\n\n")
        return "".join(chunks)

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        type(self).payloads.append(payload)
        messages = payload.get("messages", [])
        system = str(messages[0].get("content", "")) if messages else ""
        is_subagent = system.startswith("You are a subagent for Crush.")
        is_outer = bool(payload.get("tools")) and not is_subagent
        has_tool_result = any(message.get("role") == "tool" for message in messages)
        if not payload.get("tools"):
            body = self.finish_payload("synthetic-title").encode()
        elif is_subagent:
            if type(self).mode == "halt":
                encoded = json.dumps({"file_path": "a.txt"}, separators=(",", ":"))
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": type(self).partial_text}))
                self.write(base.sse_chunk({"tool_calls": [{"id": "subtool_0", "type": "function", "index": 0, "function": {"name": "view", "arguments": ""}}]}))
                self.write(base.sse_chunk({"tool_calls": [{"index": 0, "function": {"arguments": encoded}}]}))
                self.write(base.sse_chunk({}, "tool_calls"))
                self.write("data: [DONE]\n\n")
                return
            body = self.finish_payload_reason(type(self).partial_text, type(self).finish_reason).encode()
        elif is_outer and has_tool_result:
            body = self.finish_payload("outer-complete").encode()
        else:
            args = {"prompt": "inspect the fixture and report one fact", "access": "read"}
            encoded = json.dumps(args, separators=(",", ":"))
            self.send_headers()
            self.write(base.sse_chunk({"role": "assistant"}))
            self.write(base.sse_chunk({"tool_calls": [{"id": "agentcall_0", "type": "function", "index": 0, "function": {"name": "agent", "arguments": ""}}]}))
            self.write(base.sse_chunk({"tool_calls": [{"index": 0, "function": {"arguments": encoded}}]}))
            self.write(base.sse_chunk({}, "tool_calls"))
            self.write("data: [DONE]\n\n")
            return
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_side(binary, side_root, port, halt_hook=False):
    side_root.mkdir(parents=True)
    project = bp.make_project(side_root, port)
    (project / "a.txt").write_text("fixture alpha\n")
    if halt_hook:
        cfg_path = project / "crush.json"
        cfg = json.loads(cfg_path.read_text())
        cfg["hooks"] = {"PreToolUse": [{"matcher": "^view$", "command": "printf '%s' '{\"halt\":true,\"reason\":\"halt now\"}'"}]}
        cfg_path.write_text(json.dumps(cfg))
    data = side_root / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    command = [binary, "--cwd", str(project), "--data-dir", str(data), "run", "-q", "x"]
    before = len(StopHandler.payloads)
    proc = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    return proc, StopHandler.payloads[before:], project, data


def kind(payload):
    messages = payload.get("messages", [])
    system = str(messages[0].get("content", "")) if messages else ""
    if not payload.get("tools"):
        return "title"
    if system.startswith("You are a subagent for Crush."):
        return "subagent-final" if any(message.get("role") == "tool" for message in messages) else "subagent-initial"
    if any(message.get("role") == "tool" for message in messages):
        return "outer-final"
    return "outer-initial"


def main():
    if len(sys.argv) < 3:
        raise SystemExit("usage: coder_agent_stop_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-agent-stopwire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), StopHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    cases = {}
    try:
        for name, reason, text, mode in [("refused", "content_filter", "unsafe partial", "finish"), ("truncated", "length", "partial answer", "finish"), ("halted", "stop", "trying now", "halt")]:
            StopHandler.finish_reason = reason
            StopHandler.partial_text = text
            StopHandler.mode = mode
            StopHandler.payloads = []
            up_proc, up_payloads, up_project, up_data = run_side(upstream_bin, root / name / "up", server.server_port, mode == "halt")
            blood_proc, blood_payloads, blood_project, blood_data = run_side(blood_bin, root / name / "bl", server.server_port, mode == "halt")
            up_agent = [payload for payload in up_payloads if payload.get("tools")]
            blood_agent = [payload for payload in blood_payloads if payload.get("tools")]
            up_norm = [filewire.normalize_json(payload, up_project, up_data) for payload in up_agent]
            blood_norm = [filewire.normalize_json(payload, blood_project, blood_data) for payload in blood_agent]
            expected = ["outer-initial", "subagent-initial", "subagent-initial", "outer-final"] if name == "refused" else ["outer-initial", "subagent-initial", "outer-final"]
            structural = {
                "returncodes_equal_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
                "wire_shape_exact": len(up_agent) == len(expected) and len(blood_agent) == len(expected),
                "kinds_exact": [kind(payload) for payload in up_agent] == expected and [kind(payload) for payload in blood_agent] == expected,
                "all_agent_wires_exact": up_norm == blood_norm,
                "stdout_exact": up_proc.stdout == blood_proc.stdout,
                "stderr_empty": not up_proc.stderr and not blood_proc.stderr,
            }
            result = dict(structural)
            result["passed"] = all(structural.values())
            result["upstream_kinds"] = [kind(payload) for payload in up_agent]
            result["blood_kinds"] = [kind(payload) for payload in blood_agent]
            if not result["all_agent_wires_exact"]:
                result["upstream_wires"] = up_norm
                result["blood_wires"] = blood_norm
            cases[name] = result
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
    structural = {f"{name}.{key}": value for name, result in cases.items() for key, value in result.items() if isinstance(value, bool) and key != "passed"}
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": upstream_bin,
        "upstream_sha256": sha256(upstream_bin),
        "blood_binary": blood_bin,
        "blood_sha256": sha256(blood_bin),
        "cases": cases,
        "structural": structural,
        "scope": "physical paired noninteractive loopback proof at exact upstream SHA. The subagent ends by OpenAI finish_reason content_filter (including upstream's one retry) /length or by a PreToolUse halt after a view call, with partial assistant text; complete outer/subagent payloads are compared after only machine-specific project/data-path normalization, including exact refusal/truncation tool-result text and `Its last output before stopping` suffixes.",
        "known_gaps": [
            "cut-short physical variants, hook aggregation/exit-code breadth, finish reasons on partial tool-call responses, provider-specific refusal spellings, interactive continuation labels/backgrounding, cost/session rollup, and regular-agent refusal/truncation surfaces remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-agent-stop-wire-proof-2026-12-31.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in cases.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
