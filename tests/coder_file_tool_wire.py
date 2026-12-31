#!/usr/bin/env python3
"""Paired physical wire proof for successful local file tool continuations."""
import hashlib
import json
import re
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


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class FileToolHandler(bp.BenchHandler):
    tool_name = "view"
    tool_args = {}
    tool_chain = []

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        type(self).chat_payloads.append(payload)
        messages = payload.get("messages", [])
        tool_count = sum(1 for message in messages if message.get("role") == "tool")
        chain = type(self).tool_chain or [(type(self).tool_name, type(self).tool_args)]
        if tool_count < len(chain):
            tool_name, tool_args = chain[tool_count]
            self.send_headers()
            self.write(base.sse_chunk({"role": "assistant"}))
            encoded = json.dumps(tool_args, separators=(",", ":")).replace("{port}", str(self.server.server_port))
            self.write(base.sse_chunk({"tool_calls": [{"id": f"filecall_{tool_count}", "type": "function", "index": 0, "function": {"name": tool_name, "arguments": ""}}]}))
            self.write(base.sse_chunk({"tool_calls": [{"index": 0, "function": {"arguments": encoded}}]}))
            self.write(base.sse_chunk({}, "tool_calls"))
            self.write("data: [DONE]\n\n")
            return
        body = self.finish_payload("done").encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def normalize_json(value, project, data):
    text = json.dumps(value, sort_keys=True, separators=(",", ":"))
    text = text.replace(str(project), "<PROJECT>").replace(str(data), "<DATA>")
    text = re.sub(r"\[REDACTED:([a-z-]+)#[0-9a-f]{6}\]", r"[REDACTED:\1#ID]", text)
    return json.loads(text)


def run_side(binary, side_root, port, tool, args, yolo, permissions=None):
    base = side_root
    base.mkdir(parents=True)
    project = bp.make_project(base, port)
    if permissions:
        cfg_path = project / "crush.json"
        cfg = json.loads(cfg_path.read_text())
        cfg.setdefault("permissions", {}).update(permissions)
        cfg_path.write_text(json.dumps(cfg))
    (project / "a.txt").write_text("alpha\nbeta\ngamma\n")
    data = base / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    command = [binary, "--cwd", str(project), "--data-dir", str(data)]
    if yolo:
        command.append("--yolo")
    command += ["run", "-q", "x"]
    before = len(FileToolHandler.chat_payloads)
    proc = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    payloads = [payload for payload in FileToolHandler.chat_payloads[before:] if payload.get("tools")]
    return proc, payloads, project, data


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: coder_file_tool_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-filetool-wire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), FileToolHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    cases = [
        {"name": "view", "tool": "view", "args": {"file_path": "a.txt"}, "yolo": False, "expect_file": None},
        {"name": "ls", "tool": "ls", "args": {"path": "."}, "yolo": False, "expect_file": None},
        {"name": "glob", "tool": "glob", "args": {"pattern": "*.txt"}, "yolo": False, "expect_file": None},
        {"name": "grep", "tool": "grep", "args": {"pattern": "beta"}, "yolo": False, "expect_file": None},
        {"name": "write", "tool": "write", "args": {"file_path": "new.txt", "content": "new-content\n"}, "yolo": True, "expect_file": ("new.txt", "new-content\n")},
        {"name": "edit", "tool": "edit", "args": {"file_path": "a.txt", "old_string": "beta", "new_string": "BETA"}, "yolo": True, "expect_file": ("a.txt", "alpha\nBETA\ngamma\n"), "chain": [("view", {"file_path": "a.txt"}), ("edit", {"file_path": "a.txt", "old_string": "beta", "new_string": "BETA"})]},
    ]
    results = {}
    try:
        for case in cases:
            FileToolHandler.chat_payloads = []
            FileToolHandler.tool_name = case["tool"]
            FileToolHandler.tool_args = case["args"]
            FileToolHandler.tool_chain = case.get("chain", [])
            case_root = root / case["name"]
            up_proc, up_payloads, up_project, up_data = run_side(upstream_bin, case_root / "up", server.server_port, case["tool"], case["args"], case["yolo"])
            blood_proc, blood_payloads, blood_project, blood_data = run_side(blood_bin, case_root / "bl", server.server_port, case["tool"], case["args"], case["yolo"])
            result = {
                "returncodes_equal_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
                "two_agent_payloads_each": len(up_payloads) == len(case.get("chain", [("unused", {})])) + 1 and len(blood_payloads) == len(up_payloads),
                "first_requests_exact": False,
                "second_requests_exact": False,
                "tool_result_exact": False,
                "expected_file_exact": True,
            }
            if result["two_agent_payloads_each"]:
                up_first = normalize_json(up_payloads[0], up_project, up_data)
                blood_first = normalize_json(blood_payloads[0], blood_project, blood_data)
                up_second = normalize_json(up_payloads[1], up_project, up_data)
                blood_second = normalize_json(blood_payloads[1], blood_project, blood_data)
                result["first_requests_exact"] = up_first == blood_first
                result["second_requests_exact"] = up_second == blood_second
                result["all_requests_exact"] = [normalize_json(payload, up_project, up_data) for payload in up_payloads] == [normalize_json(payload, blood_project, blood_data) for payload in blood_payloads]
                up_tool = next((m for m in up_second.get("messages", []) if m.get("role") == "tool"), {})
                blood_tool = next((m for m in blood_second.get("messages", []) if m.get("role") == "tool"), {})
                result["tool_result_exact"] = up_tool == blood_tool
                result["upstream_tool_result"] = up_tool
                result["blood_tool_result"] = blood_tool
                result["upstream_second_request"] = up_second
                result["blood_second_request"] = blood_second
            if case["expect_file"]:
                rel, expected = case["expect_file"]
                result["expected_file_exact"] = (up_project / rel).read_text() == expected and (blood_project / rel).read_text() == expected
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
        "scope": "physical paired loopback proof at exact upstream SHA. Each case runs upstream and Blood in separate fresh synthetic projects with equal-shape paths, emits exactly one successful file-tool call from the deterministic mock provider, and compares complete decoded first and second chat-completion requests after normalizing only machine-specific project/data paths. Write/edit use --yolo so mutation permission UI is outside this wire-shape measurement.",
        "known_gaps": [
            "only one successful call per tool is measured; errors, missing files, offsets/limits, ignore/depth matrix, multiline/diff metadata, parallel calls, streaming cards, permission-mediated execution, restored sessions, images/binary/redaction/LSP diagnostics remain open",
            "ls depth/item defaults are measured in the benchmark non-git fixture; configured overrides, git-worktree variants, and full upstream ignore semantics remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-file-tool-wire-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in results.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
