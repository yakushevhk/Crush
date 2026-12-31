#!/usr/bin/env python3
"""Compare restart/--continue replay of a denied bash tool outcome with exact upstream."""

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

from cell_sgr_compare import compare_sgr_lines

UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"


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
    if payload.get("tools") and "replaycall_1" not in tool_results:
        return [
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "replaycall_1", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": "cat one.txt", "description": "Read fixture", "timeout": 120000})}}]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        ]
    return [
        {"choices": [{"delta": {"role": "assistant", "content": "replay-complete"}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
    ]


def normalize_value(value, project, data, port):
    text = json.dumps(value, sort_keys=True, separators=(",", ":"))
    text = text.replace(str(project), "<PROJECT>").replace(str(data), "<DATA>").replace(str(port), "<PORT>")
    return json.loads(text)


def transcript_cell_sgr_compare(out_dir, stem):
    upstream_raw = (out_dir / f"upstream-{stem}.sgr.txt").read_text(errors="replace").splitlines()
    blood_raw = (out_dir / f"blood-{stem}.sgr.txt").read_text(errors="replace").splitlines()
    upstream_plain = (out_dir / f"upstream-{stem}.sgr.plain.txt").read_text(errors="replace").splitlines()
    blood_plain = (out_dir / f"blood-{stem}.sgr.plain.txt").read_text(errors="replace").splitlines()
    try:
        up_start = next(index for index, line in enumerate(upstream_plain) if "│ go" in line)
        bl_start = next(index for index, line in enumerate(blood_plain) if "│ go" in line)
        up_end = max(index for index, line in enumerate(upstream_plain) if "◇ synthetic-model via local in" in line) + 1
        bl_end = max(index for index, line in enumerate(blood_plain) if "◇ synthetic-model via local in" in line) + 1
    except (StopIteration, ValueError):
        return {"rows": 999, "cells": 999, "details": [{"error": "transcript rows missing"}]}
    if up_end - up_start != bl_end - bl_start:
        return {"rows": 999, "cells": 999, "details": [{"error": "transcript row count mismatch", "upstream_rows": up_end - up_start, "blood_rows": bl_end - bl_start}]}
    return compare_sgr_lines(upstream_raw[up_start:up_end], blood_raw[bl_start:bl_end], canonical=True, normalize_placeholders=True)


def run_side(side, binary, root, out_dir):
    project = root / side / "project"
    data = root / side / "data"
    project.mkdir(parents=True)
    data.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    (project / "one.txt").write_text("one\n")
    state = {"requests": 0, "errors": [], "payloads": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_POST(self):
            try:
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                payload = json.loads(raw.decode())
                state["requests"] += 1
                state["payloads"].append(payload)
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
        session = f"crush-denyreplay-{side}-{name}-{os.getpid()}"
        cont = " --continue" if continued else ""
        if side == "upstream":
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'{cont}"
        else:
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}'{cont} --normal interactive"
        tmux("new-session", "-d", "-s", session, "-x", "110", "-y", "30", shell + "; sleep 3600")
        return session

    try:
        first = launch("first", False)
        try:
            time.sleep(2)
            tmux("send-keys", "-t", first, "go")
            tmux("send-keys", "-t", first, "Enter")
            deadline = time.time() + 5
            screen = ""
            while time.time() < deadline:
                time.sleep(0.1)
                screen = capture(first, out_dir / f"{side}-first-prompt.sgr.txt")
                if "Permission Required" in screen:
                    break
            first_prompt_visible = "Permission Required" in screen
            time.sleep(0.5)
            tmux("send-keys", "-t", first, "d")
            deadline = time.time() + 6
            denied_screen = ""
            while time.time() < deadline:
                time.sleep(0.2)
                denied_screen = capture(first, out_dir / f"{side}-first-denied.sgr.txt")
                if "Permission denied." in denied_screen:
                    break
            time.sleep(0.5)
            denied_screen = capture(first, out_dir / f"{side}-first-denied.sgr.txt")
        finally:
            subprocess.run(["tmux", "kill-session", "-t", first], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        second = launch("second", True)
        try:
            time.sleep(2)
            restored_screen = capture(second, out_dir / f"{side}-restored.sgr.txt")
            tmux("send-keys", "-t", second, "after")
            tmux("send-keys", "-t", second, "Enter")
            deadline = time.time() + 7
            followup_screen = ""
            while time.time() < deadline:
                time.sleep(0.2)
                followup_screen = capture(second, out_dir / f"{side}-followup.sgr.txt")
                if "replay-complete" in followup_screen:
                    break
            time.sleep(0.4)
            followup_screen = capture(second, out_dir / f"{side}-followup.sgr.txt")
        finally:
            subprocess.run(["tmux", "kill-session", "-t", second], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        followup_payloads = []
        for payload in state["payloads"]:
            if payload.get("tools") and any(message.get("role") == "user" and message.get("content") == "after" for message in payload.get("messages", [])):
                followup_payloads.append(normalize_value(payload, project, data, server.server_port))
        denied_messages = []
        if followup_payloads:
            denied_messages = [message for message in followup_payloads[-1].get("messages", []) if message.get("role") == "tool" and message.get("tool_call_id") == "replaycall_1"]
        return {
            "first_prompt_visible": first_prompt_visible,
            "denied_visible": "Permission denied." in denied_screen,
            "restored_denied_visible": "Permission denied." in restored_screen,
            "followup_completed": "replay-complete" in followup_screen,
            "followup_payloads": followup_payloads,
            "denied_messages": denied_messages,
            "provider_requests": state["requests"],
            "errors": state["errors"],
        }
    finally:
        server.shutdown(); server.server_close(); thread.join(3)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-perm2").resolve()
    out_dir = pathlib.Path(sys.argv[3] if len(sys.argv) > 3 else "docs/ux/permission-denied-replay").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    root = pathlib.Path("/tmp/crush-permission-denied-replay-fixture")
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    try:
        up = run_side("upstream", upstream, root, out_dir)
        bl = run_side("blood", blood, root, out_dir)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    restored_card = transcript_cell_sgr_compare(out_dir, "restored")
    followup_card = transcript_cell_sgr_compare(out_dir, "followup")
    comparisons = {
        "first_prompt_exact": up["first_prompt_visible"] and bl["first_prompt_visible"],
        "initial_denied_visible_exact": up["denied_visible"] and bl["denied_visible"],
        "restored_denied_visible_exact": up["restored_denied_visible"] and bl["restored_denied_visible"],
        "restored_transcript_canonical_cell_sgr_exact": restored_card["rows"] == 0 and restored_card["cells"] == 0,
        "followup_transcript_canonical_cell_sgr_exact": followup_card["rows"] == 0 and followup_card["cells"] == 0,
        "followup_completed_exact": up["followup_completed"] and bl["followup_completed"],
        "followup_payload_count_exact": len(up["followup_payloads"]) == len(bl["followup_payloads"]) == 1,
        "followup_wire_exact": up["followup_payloads"] == bl["followup_payloads"],
        "denied_tool_result_present_exact": len(up["denied_messages"]) == len(bl["denied_messages"]) == 1,
        "denied_tool_result_content_exact": up["denied_messages"] == bl["denied_messages"],
        "no_server_errors": not up["errors"] and not bl["errors"],
    }
    report = {
        "date": "2026-12-30",
        "purpose": "Prove restart/--continue replay of an interactively denied bash outcome against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Deny cat one.txt in fullscreen, kill the process, relaunch with --continue, send a follow-up prompt, compare the complete normalized followup provider wire exactly after normalizing only project/data/port values, and compare the restored/followup transcript rows as canonical cell+SGR with only elapsed/time digits and random ready placeholders normalized.",
        "restored_transcript_canonical": restored_card,
        "followup_transcript_canonical": followup_card,
        "upstream": up,
        "blood": bl,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-permission-denied-replay-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [k for k, v in comparisons.items() if not v], "comparisons": comparisons}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
