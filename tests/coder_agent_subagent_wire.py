#!/usr/bin/env python3
"""Paired physical wire proof for the synchronous task `agent` subagent."""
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


class AgentSubagentHandler(bp.BenchHandler):
    access = "read"
    payloads = []

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        type(self).payloads.append(payload)
        messages = payload.get("messages", [])
        system = str(messages[0].get("content", "")) if messages else ""
        is_subagent = system.startswith("You are a subagent for Crush.")
        has_tool_result = any(message.get("role") == "tool" for message in messages)
        if not payload.get("tools"):
            content = "synthetic-title"
        elif is_subagent and not has_tool_result:
            tool_name = "view" if type(self).access == "read" else "write"
            args = {"file_path": "a.txt"} if tool_name == "view" else {"file_path": "subagent-new.txt", "content": "written by subagent\n"}
            encoded = json.dumps(args, separators=(",", ":"))
            self.send_headers()
            self.write(base.sse_chunk({"role": "assistant"}))
            self.write(base.sse_chunk({"tool_calls": [{"id": "subtool_0", "type": "function", "index": 0, "function": {"name": tool_name, "arguments": ""}}]}))
            self.write(base.sse_chunk({"tool_calls": [{"index": 0, "function": {"arguments": encoded}}]}))
            self.write(base.sse_chunk({}, "tool_calls"))
            self.write("data: [DONE]\n\n")
            return
        elif is_subagent:
            content = "subagent-answer"
        elif has_tool_result:
            content = "outer-complete"
        else:
            args = {"prompt": "inspect the fixture and report one fact", "access": type(self).access}
            encoded = json.dumps(args, separators=(",", ":"))
            self.send_headers()
            self.write(base.sse_chunk({"role": "assistant"}))
            self.write(base.sse_chunk({"tool_calls": [{"id": "agentcall_0", "type": "function", "index": 0, "function": {"name": "agent", "arguments": ""}}]}))
            self.write(base.sse_chunk({"tool_calls": [{"index": 0, "function": {"arguments": encoded}}]}))
            self.write(base.sse_chunk({}, "tool_calls"))
            self.write("data: [DONE]\n\n")
            return
        body = self.finish_payload(content).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_side(binary, side_root, port):
    side_root.mkdir(parents=True)
    project = bp.make_project(side_root, port)
    cfg_path = project / "crush.json"
    cfg = json.loads(cfg_path.read_text())
    cfg["providers"]["local"]["models"] = [{"id": "synthetic-model"}, {"id": "large-model"}, {"id": "small-model"}]
    cfg["models"]["large"]["model"] = "large-model"
    cfg["models"]["small"] = {"provider": "local", "model": "small-model"}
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
    before = len(AgentSubagentHandler.payloads)
    proc = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    payloads = AgentSubagentHandler.payloads[before:]
    return proc, payloads, project, data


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
        raise SystemExit("usage: coder_agent_subagent_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-agent-wire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), AgentSubagentHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    cases = {}
    try:
        for access in ["read", "write"]:
            AgentSubagentHandler.access = access
            AgentSubagentHandler.payloads = []
            up_proc, up_payloads, up_project, up_data = run_side(upstream_bin, root / access / "up", server.server_port)
            blood_proc, blood_payloads, blood_project, blood_data = run_side(blood_bin, root / access / "bl", server.server_port)
            up_agent = [payload for payload in up_payloads if payload.get("tools")]
            blood_agent = [payload for payload in blood_payloads if payload.get("tools")]
            up_norm = [filewire.normalize_json(payload, up_project, up_data) for payload in up_agent]
            blood_norm = [filewire.normalize_json(payload, blood_project, blood_data) for payload in blood_agent]
            result = {
                "returncodes_equal_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
                "wire_shape_four_agent_requests": len(up_agent) == 4 and len(blood_agent) == 4,
                "kinds_exact": [kind(payload) for payload in up_agent] == ["outer-initial", "subagent-initial", "subagent-final", "outer-final"] and [kind(payload) for payload in blood_agent] == ["outer-initial", "subagent-initial", "subagent-final", "outer-final"],
                "all_agent_wires_exact": up_norm == blood_norm,
                "stdout_exact": up_proc.stdout == blood_proc.stdout,
                "stderr_empty": not up_proc.stderr and not blood_proc.stderr,
                "filesystem_exact": (up_project / "subagent-new.txt").exists() == (blood_project / "subagent-new.txt").exists() and (not (up_project / "subagent-new.txt").exists() or (up_project / "subagent-new.txt").read_text() == (blood_project / "subagent-new.txt").read_text() == "written by subagent\n"),
            }
            result["upstream_kinds"] = [kind(payload) for payload in up_agent]
            result["blood_kinds"] = [kind(payload) for payload in blood_agent]
            result["passed"] = all(value for key, value in result.items() if isinstance(value, bool))
            if not result["all_agent_wires_exact"]:
                result["upstream_wires"] = up_norm
                result["blood_wires"] = blood_norm
            cases[access] = result
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
    structural = {f"{name}.{key}": value for name, result in cases.items() for key, value in result.items() if isinstance(value, bool)}
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": upstream_bin,
        "upstream_sha256": sha256(upstream_bin),
        "blood_binary": blood_bin,
        "blood_sha256": sha256(blood_bin),
        "cases": cases,
        "structural": structural,
        "scope": "physical paired noninteractive loopback proof at exact upstream SHA. Each access case runs upstream and Blood in separate fresh synthetic projects, configures distinct large/small model IDs, makes the deterministic parent emit one synchronous agent call, makes the subagent execute one access-dependent file tool, and compares complete decoded parent/subagent/parent-continuation chat-completion requests after normalizing only machine-specific project/data paths.",
        "known_gaps": [
            "async dispatch/send/status/stop lifecycle, persistent child sessions/restart/cost rollup, step-limit/loop/refusal/truncation variants, interactive 60-second background handoff, parallel agent calls, model/reasoning overrides, plan-mode read-only narrowing, custom MCP/LSP catalog breadth, bash/LSP/MCP and multi-step subagent tool execution variants remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-agent-subagent-wire-proof-2026-12-31.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in cases.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
