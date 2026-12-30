#!/usr/bin/env python3
"""Real-xterm proof that fullscreen cancellation stops an in-process bash tool subprocess."""
import hashlib
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base
from tui_agent_cancel import capture_window


class ToolCancelHandler(BaseHTTPRequestHandler):
    request_count = 0
    agent_count = 0
    command = ""

    def log_message(self, *args):
        pass

    def do_POST(self):
        type(self).request_count += 1
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        if payload.get("tools"):
            type(self).agent_count += 1
        chunks = [base.sse_chunk({"role": "assistant"})]
        if payload.get("tools") and type(self).agent_count == 1:
            args = json.dumps({"description": "cancel shell probe", "command": type(self).command})
            chunks.append(base.sse_chunk({"tool_calls": [{"id": "call_shell_cancel", "type": "function", "index": 0, "function": {"name": "bash", "arguments": args}}]}))
            finish = "tool_calls"
        else:
            chunks.append(base.sse_chunk({"content": "shell-workflow-complete"}))
            finish = "stop"
        chunks.append(base.sse_chunk({}, finish))
        chunks.append(base.sse_chunk({}, usage={"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}))
        chunks.append("data: [DONE]\n\n")
        body = "".join(chunks).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def sleep_pids(marker):
    proc = subprocess.run(["pgrep", "-f", marker], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    return [int(x) for x in proc.stdout.split() if x.strip().isdigit()] if proc.returncode == 0 else []


def pid_states(pids):
    rows = {}
    for pid in pids:
        try:
            stat = pathlib.Path(f"/proc/{pid}/stat").read_text()
            rows[pid] = stat[stat.rfind(")") + 2:].split()[0]
        except OSError:
            pass
    return rows


def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    out_dir = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "docs/ux").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("DISPLAY"):
        raise SystemExit("DISPLAY is required for real xterm TUI proof")
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-tui-tool-cancel-"))
    project = root / "project"
    data = root / "data"
    project.mkdir(); data.mkdir()
    started = root / "shell-started"
    finished = root / "shell-finished"
    marker = "sleep 8.771"
    ToolCancelHandler.request_count = 0
    ToolCancelHandler.agent_count = 0
    ToolCancelHandler.command = f"printf started > {shlex.quote(str(started))}; {marker}; printf finished > {shlex.quote(str(finished))}"
    server = ThreadingHTTPServer(("127.0.0.1", 0), ToolCancelHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    window = None
    leftovers = []
    try:
        (project / "crush.json").write_text(json.dumps({
            "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
            "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        }))
        before = base.xterm_ids()
        proc = subprocess.Popen([
            "xterm", "-geometry", "100x24+10+10", "-fn", "6x13", "-e",
            "env", "CRUSH_TUI=1", str(binary), "--cwd", str(project), "--data-dir", str(data), "interactive", "--yolo",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 5
        while time.time() < deadline:
            new = list(base.xterm_ids() - before)
            if new:
                window = sorted(new, key=int)[-1]
                break
            time.sleep(0.1)
        if window is None:
            raise RuntimeError("xterm window did not appear")
        subprocess.run(["xdotool", "windowactivate", window], stderr=subprocess.DEVNULL)
        time.sleep(0.5)
        subprocess.run(["xdotool", "type", "--delay", "10", "hello"], stderr=subprocess.DEVNULL)
        subprocess.run(["xdotool", "key", "Return"], stderr=subprocess.DEVNULL)
        deadline = time.time() + 5
        while time.time() < deadline and not started.exists():
            time.sleep(0.05)
        shell_started = started.exists()
        running_before_cancel = sleep_pids(marker)
        subprocess.run(["xdotool", "key", "Escape"], stderr=subprocess.DEVNULL)
        time.sleep(0.15)
        subprocess.run(["xdotool", "key", "Escape"], stderr=subprocess.DEVNULL)
        cancel_started = time.time()
        quiet_deadline = time.time() + 2.0
        while time.time() < quiet_deadline and sleep_pids(marker):
            time.sleep(0.05)
        process_gone_seconds = time.time() - cancel_started if not sleep_pids(marker) else None
        time.sleep(0.35)
        leftovers = sleep_pids(marker)
        observed_states = pid_states(running_before_cancel)
        zombie_pids = [pid for pid, state in observed_states.items() if state == "Z"]
        surviving_tracked_pids = sorted(observed_states)
        png = out_dir / "tui-agent-tool-cancel-proof.png"
        if not capture_window(window, png):
            raise RuntimeError("tool-cancel screenshot capture failed; window may have exited")
        subprocess.run(["xdotool", "windowclose", window], stderr=subprocess.DEVNULL)
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.terminate()
        transcripts = list((data / "sessions").glob("*/messages.jsonl"))
        transcript = transcripts[0].read_text() if transcripts else ""
        report = {
            "suite": "tui_agent_tool_cancel",
            "binary": str(binary),
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "shell_started": shell_started,
            "running_before_cancel": running_before_cancel,
            "leftover_processes_after_cancel": leftovers,
            "tracked_process_states_after_cancel": observed_states,
            "surviving_tracked_pids_after_cancel": surviving_tracked_pids,
            "unreaped_zombie_pids_after_cancel": zombie_pids,
            "process_gone_seconds_after_cancel": process_gone_seconds,
            "provider_requests": ToolCancelHandler.request_count,
            "agent_requests": ToolCancelHandler.agent_count,
            "shell_finished_file_exists": finished.exists(),
            "transcript_contains_completed_reply": "shell-workflow-complete" in transcript,
            "screenshot": str(png),
            "screenshot_sha256": hashlib.sha256(png.read_bytes()).hexdigest(),
            "screenshot_bytes": png.stat().st_size,
            "scope": "double-Escape cancellation while an in-process bash tool subprocess is running; PASS requires the tool process group to disappear promptly, no second agent step, no completed reply, and no surviving/unreaped tracked child process",
        }
        report["passed"] = (
            shell_started
            and bool(running_before_cancel)
            and not leftovers
            and not surviving_tracked_pids
            and not zombie_pids
            and process_gone_seconds is not None
            and ToolCancelHandler.agent_count == 1
            and not finished.exists()
            and not report["transcript_contains_completed_reply"]
            and report["screenshot_bytes"] > 1000
        )
        report_path = out_dir / "tui-agent-tool-cancel-proof-2026-12-30.json"
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["passed"] else 1
    finally:
        for pid in leftovers or sleep_pids(marker):
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        server.shutdown(); server.server_close(); thread.join(3)
        if window:
            subprocess.run(["xdotool", "windowclose", window], stderr=subprocess.DEVNULL)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
