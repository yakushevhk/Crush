#!/usr/bin/env python3
"""Paired physical proof for Fantasy required-parameter validation across built-in tools."""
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


class RequiredHandler(bp.BenchHandler):
    payloads = []
    tool_name = "view"
    tool_args = {}

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        type(self).payloads.append(payload)
        messages = payload.get("messages", [])
        has_tool_result = any(message.get("role") == "tool" for message in messages)
        if not payload.get("tools"):
            content = "synthetic-title"
        elif has_tool_result:
            content = "outer-complete"
        else:
            encoded = json.dumps(type(self).tool_args, separators=(",", ":"))
            self.send_headers()
            self.write(base.sse_chunk({"role": "assistant"}))
            self.write(base.sse_chunk({"tool_calls": [{"id": "call_0", "type": "function", "index": 0, "function": {"name": type(self).tool_name, "arguments": ""}}]}))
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
    before = len(RequiredHandler.payloads)
    proc = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    return proc, RequiredHandler.payloads[before:], project, data


def main():
    if len(sys.argv) < 3:
        raise SystemExit("usage: coder_required_validation_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-required-validation-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), RequiredHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    casespecs = [
        ("agent", {}),
        ("agentic_fetch", {}),
        ("bash", {}),
        ("bash_command_only", {"description": "x"}),
        ("edit", {}),
        ("fetch", {}),
        ("glob", {}),
        ("grep", {}),
        ("job_kill", {}),
        ("sourcegraph", {}),
        ("todos", {}),
        ("view", {}),
        ("write_content_only", {"file_path": "x"}),
    ]
    cases = {}
    try:
        for label, args in casespecs:
            name = label.split("_command_only")[0].split("_content_only")[0]
            RequiredHandler.tool_name = name
            RequiredHandler.tool_args = args
            RequiredHandler.payloads = []
            up_proc, up_payloads, up_project, up_data = run_side(upstream_bin, root / label / "up", server.server_port)
            blood_proc, blood_payloads, blood_project, blood_data = run_side(blood_bin, root / label / "bl", server.server_port)
            up_agent = [payload for payload in up_payloads if payload.get("tools")]
            blood_agent = [payload for payload in blood_payloads if payload.get("tools")]
            up_norm = [filewire.normalize_json(payload, up_project, up_data) for payload in up_agent]
            blood_norm = [filewire.normalize_json(payload, blood_project, blood_data) for payload in blood_agent]
            structural = {
                "returncodes_equal_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
                "wire_shape_two_agent_requests": len(up_agent) == 2 and len(blood_agent) == 2,
                "all_agent_wires_exact": up_norm == blood_norm,
                "stdout_exact": up_proc.stdout == blood_proc.stdout,
                "stderr_empty": not up_proc.stderr and not blood_proc.stderr,
            }
            result = dict(structural)
            result["passed"] = all(structural.values())
            result["tool"] = name
            result["args"] = args
            if not result["all_agent_wires_exact"]:
                result["upstream_wires"] = up_norm
                result["blood_wires"] = blood_norm
            cases[label] = result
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
        "scope": "physical paired noninteractive loopback proof at exact upstream SHA. Each case emits one built-in tool call omitting a schema-required key, then compares complete decoded continuation wires after only project/data-path normalization. This validates Fantasy's required-key presence gate before hook execution/tool dispatch; type validation is deliberately outside scope because upstream performs only presence validation.",
        "known_gaps": [
            "interactive-only question/terminal and async-agent schemas, malformed JSON input, null/type confusion, unknown-tool wording/order, and MCP/custom dynamic schema validation remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-required-validation-wire-proof-2026-12-31.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in cases.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
