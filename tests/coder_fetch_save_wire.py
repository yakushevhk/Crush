#!/usr/bin/env python3
"""Paired physical wire/filesystem proof for fetch(file_path) downloads."""
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import coder_file_tool_wire as filewire
import benchmark_parity as bp

BIN_BODY = bytes((i * 37 + 11) % 256 for i in range(70000))


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class FetchSaveHandler(filewire.FileToolHandler):
    def do_GET(self):
        if self.path.startswith("/bin"):
            body = BIN_BODY
            self.send_response(200)
            self.send_header("content-type", "application/octet-stream")
        elif self.path.startswith("/redir"):
            self.send_response(302)
            self.send_header("location", "/bin")
            self.send_header("content-length", "0")
            self.end_headers()
            return
        elif self.path.startswith("/status"):
            body = b"nope"
            self.send_response(500)
            self.send_header("content-type", "text/plain")
        elif self.path.startswith("/slowhead"):
            time.sleep(2)
            body = b"slow"
            self.send_response(200)
            self.send_header("content-type", "application/octet-stream")
        else:
            body = b"missing"
            self.send_response(404)
            self.send_header("content-type", "text/plain")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_side(binary, side_root, port, preexisting=False):
    import os
    base = side_root
    base.mkdir(parents=True)
    project = bp.make_project(base, port)
    if preexisting:
        (project / "out.bin").write_bytes(b"old")
    data = base / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    command = [binary, "--cwd", str(project), "--data-dir", str(data), "--yolo", "run", "-q", "x"]
    before = len(FetchSaveHandler.chat_payloads)
    proc = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    payloads = [payload for payload in FetchSaveHandler.chat_payloads[before:] if payload.get("tools")]
    return proc, payloads, project, data


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: coder_fetch_save_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-fetch-save-wire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), FetchSaveHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def url(path):
        return f"http://127.0.0.1:{server.server_port}{path}"

    cases = [
        {"name": "binary_save", "args": {"url": url("/bin"), "file_path": "out.bin"}, "expect_file": BIN_BODY, "target": "out.bin"},
        {"name": "redirect_save", "args": {"url": url("/redir"), "file_path": "out.bin"}, "expect_file": BIN_BODY, "target": "out.bin"},
        {"name": "nested_save", "args": {"url": url("/bin"), "file_path": "nested/out.bin"}, "expect_file": BIN_BODY, "target": "nested/out.bin"},
        {"name": "overwrite_save", "args": {"url": url("/bin"), "file_path": "out.bin"}, "expect_file": BIN_BODY, "target": "out.bin", "preexisting": True},
        {"name": "status_500", "args": {"url": url("/status"), "file_path": "out.bin"}, "expect_file": None, "target": "out.bin"},
        {"name": "timeout_one", "args": {"url": url("/slowhead"), "file_path": "out.bin", "timeout": 1}, "expect_file": None, "target": "out.bin"},
        {"name": "malformed_port", "args": {"url": "http://127.0.0.1:bad/x", "file_path": "out.bin"}, "expect_file": None, "target": "out.bin"},
    ]
    results = {}
    try:
        for case in cases:
            FetchSaveHandler.chat_payloads = []
            FetchSaveHandler.tool_chain = [("fetch", case["args"])]
            case_root = root / case["name"]
            up_proc, up_payloads, up_project, up_data = run_side(upstream_bin, case_root / "up", server.server_port, bool(case.get("preexisting")))
            blood_proc, blood_payloads, blood_project, blood_data = run_side(blood_bin, case_root / "bl", server.server_port, bool(case.get("preexisting")))
            up_norm = [filewire.normalize_json(payload, up_project, up_data) for payload in up_payloads]
            blood_norm = [filewire.normalize_json(payload, blood_project, blood_data) for payload in blood_payloads]
            up_tool = next((m for payload in up_norm[1:] for m in payload.get("messages", []) if m.get("role") == "tool"), {})
            blood_tool = next((m for payload in blood_norm[1:] for m in payload.get("messages", []) if m.get("role") == "tool"), {})
            up_file = up_project / case["target"]
            blood_file = blood_project / case["target"]
            if case["expect_file"] is None:
                files_exact = not up_file.exists() and not blood_file.exists()
            else:
                files_exact = up_file.read_bytes() == case["expect_file"] and blood_file.read_bytes() == case["expect_file"]
            result = {
                "returncodes_equal_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
                "payload_count_exact": len(up_payloads) == 2 and len(blood_payloads) == 2,
                "all_requests_exact": up_norm == blood_norm,
                "tool_results_exact": up_tool == blood_tool,
                "filesystem_exact": files_exact,
                "upstream_tool_result": up_tool,
                "blood_tool_result": blood_tool,
                "upstream_stderr": up_proc.stderr[-1000:],
                "blood_stderr": blood_proc.stderr[-1000:],
            }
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
        "scope": "physical paired loopback proof at exact upstream SHA. Each case emits one fetch call with file_path in --yolo noninteractive mode and compares complete decoded request sequences plus resulting filesystem state after normalizing only machine-specific project/data paths.",
        "known_gaps": [
            "measured binary/redirect/status/timeout/malformed cases only; true streaming writes, partial-file behavior after mid-body errors, symlink replacement races, smart/absolute path breadth, permission UI, proxy/TLS, and larger downloads remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-fetch-save-wire-proof-2026-12-31.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in results.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
