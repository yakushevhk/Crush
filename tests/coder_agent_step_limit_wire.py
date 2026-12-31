#!/usr/bin/env python3
"""Paired physical wire proof for synchronous task-subagent step-limit wrap-up."""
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


class StepLimitHandler(bp.BenchHandler):
    payloads = []
    max_steps = 1
    wrapup_mode = "success"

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
            content = ("wrapup-report" if type(self).wrapup_mode == "success" else "") if is_subagent else "synthetic-title"
        elif is_subagent:
            tool_results = sum(1 for message in messages if message.get("role") == "tool")
            if tool_results < type(self).max_steps:
                encoded = json.dumps({"file_path": "a.txt"}, separators=(",", ":"))
                call_id = f"subtool_{tool_results}"
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": "working checkpoint"}))
                self.write(base.sse_chunk({"tool_calls": [{"id": call_id, "type": "function", "index": 0, "function": {"name": "view", "arguments": ""}}]}))
                self.write(base.sse_chunk({"tool_calls": [{"index": 0, "function": {"arguments": encoded}}]}))
                self.write(base.sse_chunk({}, "tool_calls"))
                self.write("data: [DONE]\n\n")
                return
            content = "subagent-unexpected-continuation"
        elif is_outer and has_tool_result:
            content = "outer-complete"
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
        if type(self).wrapup_mode == "error" and is_subagent and not payload.get("tools"):
            body = b'{"error":{"message":"synthetic wrapup failure"}}'
            self.send_response(500)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = self.finish_payload(content).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_side(binary, side_root, port, max_steps):
    side_root.mkdir(parents=True)
    project = bp.make_project(side_root, port)
    cfg_path = project / "crush.json"
    cfg = json.loads(cfg_path.read_text())
    cfg["providers"]["local"]["models"] = [{"id": "synthetic-model"}, {"id": "large-model"}, {"id": "small-model"}]
    cfg["models"]["large"]["model"] = "large-model"
    cfg["models"]["small"] = {"provider": "local", "model": "small-model"}
    cfg["options"] = {"max_subagent_steps": max_steps}
    cfg_path.write_text(json.dumps(cfg))
    (project / "a.txt").write_text("fixture alpha\nfixture beta\n")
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
    before = len(StepLimitHandler.payloads)
    proc = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    return proc, StepLimitHandler.payloads[before:], project, data


def kind(payload):
    messages = payload.get("messages", [])
    system = str(messages[0].get("content", "")) if messages else ""
    if not payload.get("tools"):
        return "wrapup" if system.startswith("You are a subagent for Crush.") else "title"
    if system.startswith("You are a subagent for Crush."):
        return "subagent-final" if any(message.get("role") == "tool" for message in messages) else "subagent-initial"
    if any(message.get("role") == "tool" for message in messages):
        return "outer-final"
    return "outer-initial"


def main():
    if len(sys.argv) < 3:
        raise SystemExit("usage: coder_agent_step_limit_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-agent-stepwire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), StepLimitHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    cases = {}
    try:
        for max_steps, wrapup_mode in [(1, "success"), (2, "success"), (1, "empty")]:
            StepLimitHandler.max_steps = max_steps
            StepLimitHandler.wrapup_mode = wrapup_mode
            StepLimitHandler.payloads = []
            up_proc, up_payloads, up_project, up_data = run_side(upstream_bin, root / f"{max_steps}-{wrapup_mode}" / "up", server.server_port, max_steps)
            blood_proc, blood_payloads, blood_project, blood_data = run_side(blood_bin, root / f"{max_steps}-{wrapup_mode}" / "bl", server.server_port, max_steps)
            up_agent = [payload for payload in up_payloads if payload.get("tools") or (payload.get("messages") and str(payload["messages"][0].get("content", "")).startswith("You are a subagent for Crush."))]
            blood_agent = [payload for payload in blood_payloads if payload.get("tools") or (payload.get("messages") and str(payload["messages"][0].get("content", "")).startswith("You are a subagent for Crush."))]
            up_norm = [filewire.normalize_json(payload, up_project, up_data) for payload in up_agent]
            blood_norm = [filewire.normalize_json(payload, blood_project, blood_data) for payload in blood_agent]
            expected_len = max_steps + 3
            expected_kinds = ["outer-initial"] + ["subagent-initial"] + ["subagent-final"] * (max_steps - 1) + ["wrapup", "outer-final"]
            structural = {
                "returncodes_equal_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
                "wire_shape_exact": len(up_agent) == expected_len and len(blood_agent) == expected_len,
                "kinds_exact": [kind(payload) for payload in up_agent] == expected_kinds and [kind(payload) for payload in blood_agent] == expected_kinds,
                "all_agent_wires_exact": up_norm == blood_norm,
                "stdout_exact": up_proc.stdout == blood_proc.stdout,
                "stderr_empty": not up_proc.stderr and not blood_proc.stderr,
            }
            result = dict(structural)
            result["passed"] = all(structural.values())
            result["upstream_kinds"] = [kind(payload) for payload in up_agent]
            result["blood_kinds"] = [kind(payload) for payload in blood_agent]
            result["request_counts"] = {"upstream": len(up_agent), "blood": len(blood_agent), "expected": expected_len}
            if not result["all_agent_wires_exact"]:
                result["upstream_wires"] = up_norm
                result["blood_wires"] = blood_norm
            cases[f"{max_steps}-{wrapup_mode}"] = result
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
        "scope": "physical paired noninteractive loopback proof at exact upstream SHA. Both sides use options.max_subagent_steps=1 and =2 plus an empty-wrapup variant; the child exhausts its configured step budget with repeated view calls, receives upstream's hidden tool-free wrap-up prompt without tools/tool_choice, and returns the exact step-limit error/report to the parent. Complete decoded payloads are compared after only machine-specific project/data-path normalization.",
        "known_gaps": [
            "loop/refusal/truncation/cut-short/halted classifications, zero/negative/default-350 config normalization, provider-error/refusal/truncation wrapup failure variants, interactive continuation labels/backgrounding, cost/session rollup, and broader tool executions remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-agent-step-limit-wire-proof-2026-12-31.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in cases.items()}, "kinds": {name: result["blood_kinds"] for name, result in cases.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
