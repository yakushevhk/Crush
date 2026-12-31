#!/usr/bin/env python3
"""Paired upstream/Blood queued-prompt terminal cell+SGR capture harness."""
import difflib
from cell_sgr_compare import compare_sgr_lines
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
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base
from visual_parity import tmux, capture


def run_side(side, binary, project, root, out_dir, width, height):
    state = {"requests": 0, "agent": 0, "first_started": 0.0}
    class Handler(base.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            state["requests"] += 1
            length = int(self.headers.get("content-length", "0"))
            payload = json.loads(self.rfile.read(length))
            if payload.get("tools"):
                state["agent"] += 1
                count = state["agent"]
            else:
                count = 0
            if count == 1:
                state["first_started"] = time.time()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                self.wfile.write(base.sse_chunk({"role": "assistant"}).encode())
                self.wfile.flush()
                time.sleep(2.8)
                rest = (
                    base.sse_chunk({"content": "first-done"})
                    + base.sse_chunk({}, "stop")
                    + base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9})
                    + "data: [DONE]\n\n"
                ).encode()
                try:
                    self.wfile.write(rest)
                except BrokenPipeError:
                    pass
                return
            chunks = [base.sse_chunk({"role": "assistant"})]
            chunks.append(base.sse_chunk({"content": "second-done" if count == 2 else "synthetic-title"}))
            chunks.append(base.sse_chunk({}, "stop"))
            chunks.append(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
            chunks.append("data: [DONE]\n\n")
            body = "".join(chunks).encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    session = f"crush-queue-{side}-{os.getpid()}"
    try:
        data = root / side / "data"
        shutil.rmtree(data, ignore_errors=True)
        data.mkdir(parents=True)
        (project / "crush.json").write_text(json.dumps({
            "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
            "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        }))
        if side == "upstream":
            command = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            command = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        tmux("new-session", "-d", "-s", session, "-x", width, "-y", height, command + "; printf '\\n[exit]\\n'; sleep 3600")
        time.sleep(1.5)
        tmux("send-keys", "-t", session, "hello")
        tmux("send-keys", "-t", session, "Enter")
        time.sleep(0.55)
        tmux("send-keys", "-t", session, "second")
        tmux("send-keys", "-t", session, "Enter")
        time.sleep(0.2)
        tmux("send-keys", "-t", session, "third   with whitespace")
        tmux("send-keys", "-t", session, "Enter")
        time.sleep(0.6)
        queue_path = out_dir / f"{side}-queue-{width}x{height}.sgr.txt"
        queue = capture(session, queue_path)
        tmux("send-keys", "-t", session, "C-t")
        time.sleep(0.3)
        expanded_path = out_dir / f"{side}-queue-expanded-{width}x{height}.sgr.txt"
        expanded = capture(session, expanded_path)
        tmux("send-keys", "-t", session, "C-t")
        time.sleep(0.15)
        tmux("send-keys", "-t", session, "Escape")
        time.sleep(0.55)
        cleared_path = out_dir / f"{side}-queue-cleared-{width}x{height}.sgr.txt"
        cleared = capture(session, cleared_path)
        deadline = time.time() + 5
        while time.time() < deadline and state["first_started"] == 0.0:
            time.sleep(0.05)
        time.sleep(2.0)
        final_path = out_dir / f"{side}-queue-final-{width}x{height}.sgr.txt"
        final = capture(session, final_path)
        return {"queue": queue, "expanded": expanded, "cleared": cleared, "final": final, "state": dict(state)}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)


def queue_pill_lines(text):
    lines = text.splitlines()
    for index, line in enumerate(lines):
        plain = re.sub(r"\x1b\[[0-9;]*m", "", line)
        if "╭" in plain[:20] and index + 2 < len(lines):
            return lines[index:index + 3]
    return []


def normalize_dynamic_placeholders(text):
    for value in ("Working!", "Working...", "Brrrrr...", "Prrrrrrrr...", "Processing...", "Thinking..."):
        text = text.replace("> " + value, "> <working>")
    for value in ("Ready!", "Ready...", "Ready?", "Ready for instructions"):
        text = text.replace("> " + value, "> <ready>")
    return text


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-dev").resolve()
    out_dir = pathlib.Path(sys.argv[3] if len(sys.argv) > 3 else "docs/visual-queue-parity").resolve()
    width = int(os.environ.get("PARITY_WIDTH", "120"))
    height = int(os.environ.get("PARITY_HEIGHT", "30"))
    out_dir.mkdir(parents=True, exist_ok=True)
    root = pathlib.Path("/tmp/crush-visual-queue-fixture")
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    try:
        project = root / "project"
        project.mkdir(parents=True)
        (project / "AGENTS.md").write_text("# Synthetic fixture\n\nDeterministic queue visual parity fixture.\n")
        upstream_run = run_side("upstream", upstream, project, root, out_dir, width, height)
        blood_run = run_side("blood", blood, project, root, out_dir, width, height)
        rows = {}
        pass_all = True
        for phase in ("queue", "expanded", "cleared", "final"):
            up = normalize_dynamic_placeholders(upstream_run[phase])
            blood_text = normalize_dynamic_placeholders(blood_run[phase])
            raw = compare_sgr_lines(up.splitlines(), blood_text.splitlines(), canonical=False)
            canonical = compare_sgr_lines(up.splitlines(), blood_text.splitlines(), canonical=True, normalize_placeholders=True)
            rows[phase] = {"raw": raw, "canonical": canonical}
            if canonical["rows"] != 0 or canonical["cells"] != 0:
                pass_all = False
            diff = list(difflib.unified_diff(up.splitlines(), blood_text.splitlines(), fromfile="upstream", tofile="blood", lineterm=""))
            (out_dir / f"queue-{phase}-diff-{width}x{height}.txt").write_text("\n".join(diff) + ("\n" if diff else ""))
        up_pill = queue_pill_lines(upstream_run["queue"])
        blood_pill = queue_pill_lines(blood_run["queue"])
        pill_compare = compare_sgr_lines(up_pill, blood_pill, canonical=True, normalize_placeholders=True) if up_pill and blood_pill else {"rows": 1, "cells": 1, "details": [{"error": "queue pill not found"}]}
        behavior = (
            upstream_run["state"]["agent"] == blood_run["state"]["agent"] == 1
            and "second-done" not in upstream_run["final"] and "second-done" not in blood_run["final"]
        )
        report = {
            "suite": "visual_queue_parity_cell_sgr",
            "width": width,
            "height": height,
            "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
            "blood_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
            "upstream_state": upstream_run["state"],
            "blood_state": blood_run["state"],
            "phases": rows,
            "queue_pill_canonical": pill_compare,
            "behavior_queue_cleared_before_second_agent_request": behavior,
            "scoped_queue_pill_passed": behavior and pill_compare["rows"] == 0 and pill_compare["cells"] == 0 and rows["final"]["canonical"]["rows"] == 0 and rows["final"]["canonical"]["cells"] == 0,
            "passed": pass_all and behavior,
            "scope": "paired deterministic queued-prompt workflow capture; scoped_queue_pill_passed means the queue pill region and final frame match and the first Escape clears the queued prompt before a second agent request. Canonical comparison normalizes only process-random placeholders, clock digits, final elapsed digits, and the deterministic working-timer's wall-clock-dependent glyph/duration phase; exact xxh3/Go-PCG glyph and xterm-256 gradient schedules are separately validated by the streaming proof",
        }
        (out_dir / f"visual-queue-parity-{width}x{height}.json").write_text(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
