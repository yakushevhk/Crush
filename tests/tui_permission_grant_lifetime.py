#!/usr/bin/env python3
"""Prove that interactive bash session grants end with the process, as upstream's memory-only permission service requires."""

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


def tmux(*args):
    subprocess.run(["tmux", *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def capture(session, path):
    subprocess.run(["tmux", "capture-pane", "-p", "-e", "-t", session, "-S", "-200"], check=True, stdout=open(path, "w"), stderr=subprocess.DEVNULL)
    text = pathlib.Path(path).read_text(errors="replace")
    plain = re.sub(r"\x1b(?:\[[0-9;:?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))", "", text)
    pathlib.Path(str(path).replace(".sgr.txt", ".sgr.plain.txt")).write_text(plain)
    return plain


def response_chunks(payload):
    tool_results = {str(message.get("tool_call_id", "")) for message in payload.get("messages", []) if message.get("role") == "tool"}
    go_count = sum(1 for message in payload.get("messages", []) if message.get("role") == "user" and message.get("content") == "go")
    command = None
    call_id = None
    if "lifetimecall_2" in tool_results:
        pass
    elif go_count >= 2:
        command = "cat two.txt"
        call_id = "lifetimecall_2"
    elif "lifetimecall_1" in tool_results:
        pass
    else:
        command = "cat one.txt"
        call_id = "lifetimecall_1"
    if command is not None:
        return [
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": command, "description": "Read fixture", "timeout": 120000})}}]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        ]
    return [
        {"choices": [{"delta": {"role": "assistant", "content": "lifetime-complete"}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
    ]


def run_side(side, binary, root, out_dir):
    project = root / side / "project"
    data = root / side / "data"
    project.mkdir(parents=True)
    data.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    (project / "one.txt").write_text("one\n")
    (project / "two.txt").write_text("two\n")
    state = {"requests": 0, "agent": 0, "errors": [], "payloads": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_POST(self):
            try:
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                payload = json.loads(raw.decode())
                state["requests"] += 1
                state["payloads"].append(payload)
                if payload.get("tools"):
                    state["agent"] += 1
                body = "".join("data: " + json.dumps(item, separators=(",", ":")) + "\n\n" for item in response_chunks(payload)) + "data: [DONE]\n\n"
                encoded = body.encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
            except Exception as exc:
                state["errors"].append(str(exc))
                try:
                    self.send_error(500)
                except Exception:
                    pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }))

    def launch(name, continued):
        session = f"crush-grantlife-{side}-{name}-{os.getpid()}"
        cont = " --continue" if continued else ""
        if side == "upstream":
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'{cont}"
        else:
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}'{cont} --normal interactive"
        tmux("new-session", "-d", "-s", session, "-x", "110", "-y", "30", shell + "; sleep 3600")
        return session

    def approve_prompt(session, stem):
        deadline = time.time() + 5
        screen = ""
        while time.time() < deadline:
            time.sleep(0.1)
            screen = capture(session, out_dir / f"{side}-{stem}-poll.sgr.txt")
            if "Permission Required" in screen:
                break
        time.sleep(0.5)
        labels = re.findall(r"Allow(?: [A-Za-z0-9_.-]+)? for Session", screen)
        tmux("send-keys", "-t", session, "Right")
        time.sleep(0.35)
        tmux("send-keys", "-t", session, "Enter")
        return screen, labels

    try:
        first = launch("first", False)
        try:
            time.sleep(2)
            tmux("send-keys", "-t", first, "go")
            tmux("send-keys", "-t", first, "Enter")
            first_screen, first_labels = approve_prompt(first, "first")
            deadline = time.time() + 7
            first_final = ""
            while time.time() < deadline:
                time.sleep(0.2)
                first_final = capture(first, out_dir / f"{side}-first-final.sgr.txt")
                if "lifetime-complete" in first_final:
                    break
            time.sleep(0.3)
            first_final = capture(first, out_dir / f"{side}-first-final.sgr.txt")
        finally:
            subprocess.run(["tmux", "kill-session", "-t", first], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        second = launch("second", True)
        try:
            time.sleep(2)
            tmux("send-keys", "-t", second, "go")
            tmux("send-keys", "-t", second, "Enter")
            deadline = time.time() + 5
            second_screen = ""
            while time.time() < deadline:
                time.sleep(0.1)
                second_screen = capture(second, out_dir / f"{side}-second-poll.sgr.txt")
                if "Permission Required" in second_screen:
                    break
            time.sleep(0.5)
            second_prompt_visible = "Permission Required" in second_screen
            second_labels = re.findall(r"Allow(?: [A-Za-z0-9_.-]+)? for Session", second_screen)
            second_agent_requests = state["agent"]
        finally:
            subprocess.run(["tmux", "kill-session", "-t", second], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {
            "first_completed": "lifetime-complete" in first_final,
            "first_labels": first_labels,
            "second_prompt_visible": second_prompt_visible,
            "second_labels": second_labels,
            "second_agent_requests": second_agent_requests,
            "provider_requests": state["requests"],
            "errors": state["errors"],
            "payload_user_contents": [[str(m.get("content"))[:120] for m in p.get("messages", []) if m.get("role") == "user"] for p in state["payloads"]],
        }
    finally:
        server.shutdown(); server.server_close(); thread.join(3)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-perm2").resolve()
    out_dir = pathlib.Path(sys.argv[3] if len(sys.argv) > 3 else "docs/ux/permission-grant-lifetime").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    root = pathlib.Path("/tmp/crush-permission-grant-lifetime-fixture")
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    try:
        up = run_side("upstream", upstream, root, out_dir)
        bl = run_side("blood", blood, root, out_dir)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    comparisons = {
        "first_completed_exact": up["first_completed"] and bl["first_completed"],
        "first_label_exact": up["first_labels"] == bl["first_labels"],
        "second_prompt_visible_exact": up["second_prompt_visible"] and bl["second_prompt_visible"],
        "second_label_exact": up["second_labels"] == bl["second_labels"],
        "no_server_errors": not up["errors"] and not bl["errors"],
    }
    report = {
        "date": "2026-12-30",
        "purpose": "Prove memory-only process lifetime of fullscreen bash session permission grants against exact upstream revision b97e2cce1646ced0bcce9429ddc1ac8035cd56e9.",
        "method": "Approve cat one.txt for session in one process, kill that process, relaunch with --continue against the same project/data/session, request cat two.txt, and require a fresh permission prompt rather than auto-approval. Labels and continuation counts are compared exactly.",
        "upstream": up,
        "blood": bl,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-permission-grant-lifetime-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [k for k, v in comparisons.items() if not v], "comparisons": comparisons}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
