#!/usr/bin/env python3
"""Paired fullscreen proof for upstream bash session grant-key narrowing."""
import hashlib
import json
import os
import pathlib
import re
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
    ("simple_program_widens", ["cat one.txt", "cat two.txt"], True),
    ("path_command_stays_exact", ["/bin/cat one.txt", "/bin/cat two.txt"], False),
    ("wrapper_program_widens", ["timeout 5 cat one.txt", "timeout 5 cat two.txt"], True),
    ("runner_stays_exact", ["python3 --version", "python3 -V"], False),
    ("composition_exact_reuses", ["cat one.txt && pwd", "cat one.txt && pwd"], True),
    ("dangerous_stays_exact", ["curl -sS http://127.0.0.1:{port}/one", "curl -sS http://127.0.0.1:{port}/two"], False),
]


def response_chunks(count, commands, port):
    chunks = [base.sse_chunk({"role": "assistant"})]
    if count >= 1 and count <= len(commands):
        command = commands[count - 1].replace("{port}", str(port))
        args = json.dumps({"description": "grant key probe", "command": command})
        chunks.append(base.sse_chunk({"tool_calls": [{"id": f"grantcall_{count}", "type": "function", "index": 0, "function": {"name": "bash", "arguments": args}}]}))
        finish = "tool_calls"
    else:
        chunks.append(base.sse_chunk({"content": "grant-probe-complete"}))
        finish = "stop"
    chunks.append(base.sse_chunk({}, finish))
    chunks.append(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
    chunks.append("data: [DONE]\n\n")
    return "".join(chunks).encode()


def run_case(side, binary, case_name, commands, fixture_root, out_dir):
    state = {"agent": 0, "requests": 0, "errors": [], "payloads": []}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            try:
                payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
                state["requests"] += 1
                state["payloads"].append(payload)
                count = 0
                if payload.get("tools"):
                    state["agent"] += 1
                    count = state["agent"]
                body = response_chunks(count, commands, self.server.server_port)
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as exc:
                state["errors"].append(repr(exc))
                body = json.dumps({"error": {"message": repr(exc)}}).encode()
                self.send_response(500)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = fixture_root / case_name / side
    project = root / "project"
    data = root / "data"
    project.mkdir(parents=True)
    data.mkdir(parents=True)
    (project / "one.txt").write_text("one\n")
    (project / "two.txt").write_text("two\n")
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }))
    session = f"crush-grants-{side}-{case_name}-{os.getpid()}"
    try:
        if side == "upstream":
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        tmux("new-session", "-d", "-s", session, "-x", "110", "-y", "30", shell + "; sleep 3600")
        time.sleep(2.0)
        screen = capture(session, out_dir / f"{side}-{case_name}-boot.sgr.txt")
        tmux("send-keys", "-t", session, "go")
        tmux("send-keys", "-t", session, "Enter")
        deadline = time.time() + 5
        while time.time() < deadline:
            time.sleep(0.1)
            screen = capture(session, out_dir / f"{side}-{case_name}-poll.sgr.txt")
            if "Permission Required" in screen:
                break
        time.sleep(1.0)
        prompt_screen = screen
        tmux("send-keys", "-t", session, "Right")
        time.sleep(0.35)
        tmux("send-keys", "-t", session, "Enter")
        time.sleep(0.2)
        deadline = time.time() + 7
        target_agent_requests = len(commands) + 1
        while time.time() < deadline and state["agent"] < target_agent_requests:
            time.sleep(0.1)
        time.sleep(0.6)
        capture_path = out_dir / f"{side}-{case_name}.sgr.txt"
        screen = capture(session, capture_path)
        autoapproved = state["agent"] >= target_agent_requests
        def normalize_text(value):
            text = json.dumps(value, sort_keys=True, separators=(",", ":"))
            text = text.replace(str(project), "<PROJECT>").replace(str(data), "<DATA>").replace(str(server.server_port), "<PORT>")
            return json.loads(text)
        tool_results = []
        for payload in state["payloads"]:
            tools_in_payload = [message for message in payload.get("messages", []) if message.get("role") == "tool"]
            if tools_in_payload:
                tool_results.append(normalize_text(tools_in_payload[-1]))
        plain_prompt = re.sub(r"\x1b(?:\[[0-9;:?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))", "", prompt_screen)
        labels = re.findall(r"Allow(?: [A-Za-z0-9_.-]+)? for Session", plain_prompt)
        return {
            "autoapproved": autoapproved,
            "permission_visible": "Permission Required" in screen,
            "agent_requests": state["agent"],
            "provider_requests": state["requests"],
            "errors": state["errors"],
            "tool_results": tool_results,
            "session_button_labels": labels,
            "capture": str(capture_path),
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-perm2").resolve()
    out_dir = pathlib.Path(sys.argv[3] if len(sys.argv) > 3 else "docs/ux/permission-grants").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    fixture_root = pathlib.Path("/tmp/crush-permission-grants-fixture")
    shutil.rmtree(fixture_root, ignore_errors=True)
    fixture_root.mkdir(parents=True)
    cases = {}
    try:
        for case_name, commands, expected_auto in CASES:
            up = run_case("upstream", upstream, case_name, commands, fixture_root, out_dir)
            bl = run_case("blood", blood, case_name, commands, fixture_root, out_dir)
            cases[case_name] = {
                "commands": commands,
                "expected_second_autoapproved": expected_auto,
                "upstream": up,
                "blood": bl,
                "classification_exact": up["autoapproved"] == bl["autoapproved"] == expected_auto,
                "first_execution_exact": up["tool_results"] == bl["tool_results"],
                "session_button_label_exact": up["session_button_labels"] == bl["session_button_labels"],
                "passed": up["autoapproved"] == bl["autoapproved"] == expected_auto and up["tool_results"] == bl["tool_results"] and up["session_button_labels"] == bl["session_button_labels"] and not up["errors"] and not bl["errors"],
            }
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
    structural = {f"{name}.{key}": value for name, result in cases.items() for key, value in result.items() if isinstance(value, bool) and key != "expected_second_autoapproved"}
    passed = all(structural.values())
    report = {
        "suite": "tui_permission_grants",
        "passed": passed,
        "upstream_binary": str(upstream),
        "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_binary": str(blood),
        "blood_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": cases,
        "structural": structural,
        "scope": "paired fullscreen normal-mode proof for bash session grant-key narrowing. The user moves to the session option and confirms it, matching the proven upstream key path. Tool-result payloads and the session-button label are compared exactly after normalizing only machine-specific project/data/port values. A second provider-selected bash call then proves whether the grant widened to the bare program or stayed exact. Scope covers simple bare programs, path-qualified commands, transparent wrappers, code runners, exact composition reuse, and dangerous commands; persistent cross-session storage, parallel permission queues, mouse, rich labels, cancellation, runtime shell blocking, and full shell grammar remain open.",
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-permission-grants-proof-2026-12-30.json"
    out.write_text(json.dumps(report, indent=2, sort_keys=True))
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in cases.items()}}))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
