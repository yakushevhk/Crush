#!/usr/bin/env python3
"""Paired fullscreen proof for upstream shell auto-approval classification."""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base
from visual_parity import tmux, capture

CASES = [
    ("safe_ls", "ls -la", True, None),
    ("safe_chain", "ls && pwd", True, None),
    ("safe_timeout_ls", "timeout 5 ls", True, None),
    ("safe_config_go_build", "go build", True, {"safe_commands": ["go build"]}),
    ("safe_config_composes", "ls && go build", True, {"safe_commands": ["go build"]}),
    ("prompt_config_safe_extra_arg", "go build extra", False, {"safe_commands": ["go build"]}),
    ("prompt_config_blocked_ls", "ls", False, {"blocked_commands": ["ls"]}),
    ("prompt_unblocked_curl_not_safe", "curl example.com", False, {"allowed_commands": ["curl"]}),
    ("prompt_cat", "cat fixture.txt", False, None),
    ("prompt_unsafe_chain", "ls && curl example.com", False, None),
    ("prompt_wrapped_git", "timeout 5 git diff", False, None),
]


def response_chunks(payload, count, command):
    chunks = [base.sse_chunk({"role": "assistant"})]
    if count == 1:
        args = json.dumps({"description": "shell classification probe", "command": command})
        chunks.append(base.sse_chunk({"tool_calls": [{"id": "call_shell", "type": "function", "index": 0, "function": {"name": "bash", "arguments": args}}]}))
        finish = "tool_calls"
    else:
        chunks.append(base.sse_chunk({"content": "shell-probe-complete"}))
        finish = "stop"
    chunks.append(base.sse_chunk({}, finish))
    chunks.append(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
    chunks.append("data: [DONE]\n\n")
    return "".join(chunks).encode()


def run_case(side, binary, case_name, command, permissions, fixture_root, out_dir):
    state = {"agent": 0, "requests": 0, "errors": []}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            try:
                payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
                state["requests"] += 1
                count = 0
                if payload.get("tools"):
                    state["agent"] += 1
                    count = state["agent"]
                body = response_chunks(payload, count, command)
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as exc:
                state["errors"].append(repr(exc))
                try:
                    body = json.dumps({"error": {"message": repr(exc)}}).encode()
                    self.send_response(500)
                    self.send_header("content-length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except Exception:
                    pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = fixture_root / case_name / side
    project = root / "project"
    data = root / "data"
    project.mkdir(parents=True)
    data.mkdir(parents=True)
    (project / "fixture.txt").write_text("fixture\n")
    config = {
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }
    if permissions:
        config["permissions"] = permissions
    (project / "crush.json").write_text(json.dumps(config))
    session = f"crush-shellsafe-{side}-{case_name}-{os.getpid()}"
    try:
        if side == "upstream":
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        tmux("new-session", "-d", "-s", session, "-x", "100", "-y", "28", shell + "; sleep 3600")
        time.sleep(1.8)
        tmux("send-keys", "-t", session, "go")
        tmux("send-keys", "-t", session, "Enter")
        deadline = time.time() + 4.0
        while time.time() < deadline and state["agent"] < 2:
            time.sleep(0.05)
        time.sleep(0.5)
        capture_path = out_dir / f"{side}-{case_name}.sgr.txt"
        screen = capture(session, capture_path)
        autoapproved = state["agent"] >= 2
        permission_visible = "Permission Required" in screen
        return {
            "autoapproved": autoapproved,
            "permission_visible": permission_visible,
            "agent_requests": state["agent"],
            "provider_requests": state["requests"],
            "errors": state["errors"],
            "capture": str(capture_path),
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-shellsafe").resolve()
    out_dir = pathlib.Path(sys.argv[3] if len(sys.argv) > 3 else "docs/ux/shell-safe-matrix").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    fixture_root = pathlib.Path("/tmp/crush-shellsafe-fixture")
    shutil.rmtree(fixture_root, ignore_errors=True)
    fixture_root.mkdir(parents=True)
    cases = {}
    try:
        for case_name, command, expected_auto, permissions in CASES:
            up = run_case("upstream", upstream, case_name, command, permissions, fixture_root, out_dir)
            bl = run_case("blood", blood, case_name, command, permissions, fixture_root, out_dir)
            cases[case_name] = {
                "command": command,
                "permissions": permissions,
                "expected_autoapproved": expected_auto,
                "upstream": up,
                "blood": bl,
                "classification_exact": up["autoapproved"] == bl["autoapproved"] == expected_auto,
                "prompt_visibility_exact": up["permission_visible"] == bl["permission_visible"] == (not expected_auto),
                "passed": up["autoapproved"] == bl["autoapproved"] == expected_auto and up["permission_visible"] == bl["permission_visible"] == (not expected_auto) and not up["errors"] and not bl["errors"],
            }
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
    structural = {f"{name}.{key}": value for name, result in cases.items() for key, value in result.items() if isinstance(value, bool) and key != "expected_autoapproved"}
    passed = all(structural.values())
    report = {
        "suite": "tui_shell_safe_matrix",
        "passed": passed,
        "upstream_binary": str(upstream),
        "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_binary": str(blood),
        "blood_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": cases,
        "structural": structural,
        "scope": "paired fullscreen normal-mode physical classification proof. The same mock provider emits one bash tool call per case. Auto-approval is observed by the continuation agent request arriving without an answer; permission requirement is observed by absence of that continuation plus the Permission Required dialog. Unit coverage additionally mirrors upstream safe_test.go allowed/denied examples, while grant-key behavior, sysadmin, hooks, cancellation, persistent approvals, untrusted-git rejection, and full shell grammar remain open.",
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-shell-safe-matrix-proof-2026-12-30.json"
    out.write_text(json.dumps(report, indent=2, sort_keys=True))
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in cases.items()}}))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
