#!/usr/bin/env python3
"""Paired physical wire proof for multi-step bash/view execution inside a task subagent."""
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


class MultistepHandler(bp.BenchHandler):
    payloads = []
    include_description = True

    def emit_tool(self, call_id, name, args):
        encoded = json.dumps(args, separators=(",", ":"))
        self.send_headers()
        self.write(base.sse_chunk({"role": "assistant"}))
        self.write(base.sse_chunk({"tool_calls": [{"id": call_id, "type": "function", "index": 0, "function": {"name": name, "arguments": ""}}]}))
        self.write(base.sse_chunk({"tool_calls": [{"index": 0, "function": {"arguments": encoded}}]}))
        self.write(base.sse_chunk({}, "tool_calls"))
        self.write("data: [DONE]\n\n")

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        type(self).payloads.append(payload)
        messages = payload.get("messages", [])
        system = str(messages[0].get("content", "")) if messages else ""
        is_subagent = system.startswith("You are a subagent for Crush.")
        has_tool_result = any(message.get("role") == "tool" for message in messages)
        tool_results = sum(1 for message in messages if message.get("role") == "tool")
        if not payload.get("tools"):
            content = "synthetic-title"
        elif is_subagent and tool_results == 0:
            bash_args = {"command": "printf 'from-child\\n' > child.txt"}
            if type(self).include_description:
                bash_args = {"description": "Create child file", **bash_args}
            self.emit_tool("subbash_0", "bash", bash_args)
            return
        elif is_subagent and tool_results == 1:
            self.emit_tool("subview_1", "view", {"file_path": "child.txt"})
            return
        elif is_subagent:
            content = "subagent-answer"
        elif has_tool_result:
            content = "outer-complete"
        else:
            self.emit_tool("agentcall_0", "agent", {"prompt": "create then inspect a file and report", "access": "read"})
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
    before = len(MultistepHandler.payloads)
    proc = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    return proc, MultistepHandler.payloads[before:], project, data


def kind(payload):
    messages = payload.get("messages", [])
    system = str(messages[0].get("content", "")) if messages else ""
    if system.startswith("You are a subagent for Crush."):
        count = sum(1 for message in messages if message.get("role") == "tool")
        return f"subagent-{count}"
    if any(message.get("role") == "tool" for message in messages):
        return "outer-final"
    return "outer-initial"


def main():
    if len(sys.argv) < 3:
        raise SystemExit("usage: coder_agent_multistep_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-agent-multistep-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), MultistepHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cases = {}
    try:
        for name, include_description, expect_file in [("success", True, True), ("missing_description", False, False)]:
            MultistepHandler.include_description = include_description
            MultistepHandler.payloads = []
            up_proc, up_payloads, up_project, up_data = run_side(upstream_bin, root / name / "up", server.server_port)
            blood_proc, blood_payloads, blood_project, blood_data = run_side(blood_bin, root / name / "bl", server.server_port)
            up_agent = [payload for payload in up_payloads if payload.get("tools")]
            blood_agent = [payload for payload in blood_payloads if payload.get("tools")]
            up_norm = [filewire.normalize_json(payload, up_project, up_data) for payload in up_agent]
            blood_norm = [filewire.normalize_json(payload, blood_project, blood_data) for payload in blood_agent]
            expected = ["outer-initial", "subagent-0", "subagent-1", "subagent-2", "outer-final"]
            up_file = (up_project / "child.txt").read_bytes() if (up_project / "child.txt").exists() else b""
            blood_file = (blood_project / "child.txt").read_bytes() if (blood_project / "child.txt").exists() else b""
            expected_file = b"from-child\n" if expect_file else b""
            structural = {
                "returncodes_equal_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
                "wire_shape_five_agent_requests": len(up_agent) == 5 and len(blood_agent) == 5,
                "kinds_exact": [kind(payload) for payload in up_agent] == expected and [kind(payload) for payload in blood_agent] == expected,
                "all_agent_wires_exact": up_norm == blood_norm,
                "filesystem_exact": up_file == blood_file == expected_file,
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
        "scope": "physical paired noninteractive loopback proof at exact upstream SHA. In the success case the read-only task child runs one real bash command that creates child.txt, then a second-step view of that file, then returns its final answer; the missing-description case proves upstream fantasy required-parameter validation and the resulting absent file. Complete outer/subagent payloads and filesystem effects are compared after only machine-specific project/data-path normalization.",
        "known_gaps": [
            "parallel/multiple same-step tools, empty-description/type validation, bash errors/timeouts/background jobs, write-access multi-step editing chains, interactive permission surfaces, persistent child sessions/cost rollup, and async lifecycle remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-agent-multistep-wire-proof-2026-12-31.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in cases.items()}, "kinds": {name: result["blood_kinds"] for name, result in cases.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
