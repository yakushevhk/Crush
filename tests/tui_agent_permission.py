#!/usr/bin/env python3
"""Real-xterm proof that fullscreen permission prompts can be answered."""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base
from mock_edit_test_resume import sse_response_body, tool_message
from tui_agent_cancel import capture_window


class PermissionHandler(BaseHTTPRequestHandler):
    request_count = 0
    errors = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            length = int(self.headers.get("content-length", "0"))
            payload = json.loads(self.rfile.read(length))
            if not payload.get("tools"):
                msg = {"role": "assistant", "content": "synthetic-title"}
                count = 0
            else:
                type(self).request_count += 1
                count = type(self).request_count
                if count == 1:
                    msg = tool_message("bash1", "bash", {"description": "synthetic fullscreen permission probe", "command": "printf permission-hit"})
                elif count == 2:
                    transcript = json.dumps(payload)
                    assert "permission-hit" in transcript, transcript
                    msg = tool_message("bash2", "bash", {"description": "synthetic fullscreen permission probe", "command": "printf permission-hit"})
                elif count == 3:
                    transcript = json.dumps(payload)
                    assert transcript.count("permission-hit") >= 2, transcript
                    msg = {"role": "assistant", "content": "permission-workflow-complete"}
                else:
                    raise AssertionError("unexpected agent request")
            raw = sse_response_body(msg, payload["model"], count)
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except Exception as exc:
            type(self).errors.append(repr(exc))
            try:
                raw = json.dumps({"error": {"message": repr(exc)}}).encode()
                self.send_response(500)
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except Exception:
                pass


def type_text(text):
    subprocess.run(["xdotool", "type", "--delay", "10", text], stderr=subprocess.DEVNULL)
    time.sleep(0.2)
    subprocess.run(["xdotool", "key", "Return"], stderr=subprocess.DEVNULL)


def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    out_dir = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "docs/ux").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("DISPLAY"):
        raise SystemExit("DISPLAY is required for real xterm TUI proof")
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-tui-permission-"))
    PermissionHandler.request_count = 0
    PermissionHandler.errors = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), PermissionHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    window = None
    try:
        project = root / "project"
        data = root / "data"
        project.mkdir(); data.mkdir()
        (project / "crush.json").write_text(json.dumps({
            "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
            "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        }))
        before = base.xterm_ids()
        env_cmd = ["env", "CRUSH_TUI=1"]
        if os.environ.get("BLOOD_CHILD") == "1":
            env_cmd.append("CRUSH_TUI_CHILD=1")
        proc = subprocess.Popen([
            "xterm", "-geometry", "100x24+10+10", "-fn", "6x13", "-e",
            *env_cmd, str(binary), "--cwd", str(project), "--data-dir", str(data), "interactive", "--normal",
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
        type_text("run permission probe")
        deadline = time.time() + 5
        while time.time() < deadline and PermissionHandler.request_count < 1:
            time.sleep(0.05)
        time.sleep(0.8)
        prompt_png = out_dir / "tui-agent-permission-prompt-proof.png"
        if not capture_window(window, prompt_png):
            raise RuntimeError("permission prompt screenshot capture failed")
        type_text("s")
        transcripts = []
        deadline = time.time() + 10
        while time.time() < deadline:
            transcripts = list((data / "sessions").glob("*/messages.jsonl"))
            if transcripts and "permission-workflow-complete" in transcripts[0].read_text():
                break
            time.sleep(0.15)
        time.sleep(0.5)
        final_png = out_dir / "tui-agent-permission-proof.png"
        if not capture_window(window, final_png):
            raise RuntimeError("permission final screenshot capture failed")
        subprocess.run(["xdotool", "windowclose", window], stderr=subprocess.DEVNULL)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.terminate()
        transcript = transcripts[0].read_text() if transcripts else ""
        report = {
            "suite": "tui_agent_permission",
            "binary": str(binary),
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "agent_requests": PermissionHandler.request_count,
            "provider_errors": PermissionHandler.errors,
            "transcript_contains_completed_reply": "permission-workflow-complete" in transcript,
            "prompt_screenshot": str(prompt_png),
            "prompt_screenshot_sha256": hashlib.sha256(prompt_png.read_bytes()).hexdigest(),
            "screenshot": str(final_png),
            "screenshot_sha256": hashlib.sha256(final_png.read_bytes()).hexdigest(),
            "screenshot_bytes": final_png.stat().st_size,
            "scope": "fullscreen normal-mode permission prompt bridged through the child process stdin pipe; one exact session grant answer permits the repeated synthetic command; rich upstream dialogs, once/deny fullscreen matrix, broad analyzer rules, and in-process semantic permissions pending",
        }
        report["passed"] = report["agent_requests"] == 3 and report["transcript_contains_completed_reply"] and not report["provider_errors"] and report["screenshot_bytes"] > 1000
        report_path = out_dir / "tui-agent-permission-proof-2026-12-30.json"
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["passed"] else 1
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        if window:
            subprocess.run(["xdotool", "windowclose", window], stderr=subprocess.DEVNULL)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
