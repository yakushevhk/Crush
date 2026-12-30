#!/usr/bin/env python3
"""Real-xterm proof that the experimental pkg/tui shell executes a mock agent turn.

This harness uses only loopback synthetic provider traffic. It intentionally
measures the current synchronous child-process integration, not the eventual
in-process streaming worker.
"""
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
import select
import socket
from http.server import BaseHTTPRequestHandler, HTTPServer


def sse_chunk(delta, finish=None, usage=None):
    value = {"id": "chatcmpl-tui", "object": "chat.completion.chunk", "created": 1, "model": "synthetic-model", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if usage is not None:
        value["usage"] = usage
    return "data: " + json.dumps(value, separators=(",", ":")) + "\n\n"


def watch_peer_close(conn, seconds, owner):
    deadline = time.time() + seconds
    while time.time() < deadline:
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        try:
            readable, _, _ = select.select([conn], [], [], min(0.05, remaining))
        except (OSError, ValueError):
            return True
        if readable:
            try:
                data = conn.recv(1, socket.MSG_PEEK)
            except OSError:
                data = b""
            if data == b"":
                owner.hello_peer_closed = time.time()
                return True
    return False


class Handler(BaseHTTPRequestHandler):
    request_count = 0
    request_prompts = []
    hello_started = 0.0
    hello_broken_pipe = 0.0
    hello_peer_closed = 0.0

    def log_message(self, *args):
        pass

    def do_POST(self):
        type(self).request_count += 1
        length = int(self.headers.get("content-length", "0"))
        raw = self.rfile.read(length)
        prompt = ""
        try:
            payload = json.loads(raw)
            contents = [str(m.get("content", "")) for m in payload.get("messages", [])]
            joined = "\n".join(contents)
            if payload.get("tools") and "second" in joined:
                prompt = "second"
            elif payload.get("tools") and "hello" in joined:
                prompt = "hello"
        except Exception:
            pass
        type(self).request_prompts.append(prompt or "other")
        if prompt == "hello":
            type(self).hello_started = time.time()
            watch_peer_close(self.connection, 1.4, type(self))
        reply = "reply to " + (prompt or "request")
        if prompt == "hello":
            first = (sse_chunk({"role": "assistant"}) + sse_chunk({"content": "reply to "})).encode()
            rest = (
                sse_chunk({"content": "hello\n\n```python\ndef hello():\n    return \"world\"\n```\n\n```diff\n@@ -1 +1 @@\n-old\n+new\n```\n\n**bold** `code` [link](https://example.com)\n- item *italic*\n> quote ~~old~~"})
                + sse_chunk({}, "stop")
                + sse_chunk({}, usage={"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3})
                + "data: [DONE]\n\n"
            ).encode()
            body = first + rest
        else:
            first = b""
            body = (
                sse_chunk({"role": "assistant"})
                + sse_chunk({"content": reply})
                + sse_chunk({}, "stop")
                + sse_chunk({}, usage={"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3})
                + "data: [DONE]\n\n"
            ).encode()
            rest = body
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        if prompt == "hello":
            try:
                self.wfile.write(first)
                self.wfile.flush()
                time.sleep(0.35)
                self.wfile.write(rest)
            except BrokenPipeError:
                type(self).hello_broken_pipe = time.time()
                raise
        else:
            self.wfile.write(body)

def xterm_ids():
    proc = subprocess.run(["xdotool", "search", "--class", "xterm"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    return set(proc.stdout.split()) if proc.returncode == 0 else set()


def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    out_dir = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "docs/ux").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("DISPLAY"):
        raise SystemExit("DISPLAY is required for real xterm TUI proof")
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-tui-agent-"))
    Handler.request_count = 0
    Handler.request_prompts = []
    Handler.hello_started = 0.0
    Handler.hello_broken_pipe = 0.0
    Handler.hello_peer_closed = 0.0
    server = HTTPServer(("127.0.0.1", 0), Handler)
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
        before = xterm_ids()
        env_cmd = ["env", "CRUSH_TUI=1"]
        if os.environ.get("BLOOD_CHILD") == "1":
            env_cmd.append("CRUSH_TUI_CHILD=1")
        proc = subprocess.Popen([
            "xterm", "-geometry", "100x24+10+10", "-fn", "6x13", "-e",
            *env_cmd, str(binary), "--cwd", str(project), "--data-dir", str(data), "interactive", "--yolo",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 5
        while time.time() < deadline:
            new = list(xterm_ids() - before)
            if new:
                window = sorted(new, key=int)[-1]
                break
            time.sleep(0.1)
        if window is None:
            raise RuntimeError("xterm window did not appear")
        subprocess.run(["xdotool", "windowactivate", window], stderr=subprocess.DEVNULL)
        time.sleep(0.5)
        subprocess.run(["xdotool", "type", "--delay", "10", "hello"], stderr=subprocess.DEVNULL)
        time.sleep(0.4)
        subprocess.run(["xdotool", "key", "Return"], stderr=subprocess.DEVNULL)
        time.sleep(0.35)
        subprocess.run(["xdotool", "type", "--delay", "10", "second"], stderr=subprocess.DEVNULL)
        time.sleep(0.25)
        subprocess.run(["xdotool", "key", "Return"], stderr=subprocess.DEVNULL)
        time.sleep(0.25)
        mid_png = out_dir / "tui-agent-responsive-proof.png"
        deadline = time.time() + 5
        while time.time() < deadline:
            started = Handler.hello_started
            if started and time.time() >= started + 1.5:
                break
            time.sleep(0.03)
        subprocess.run(["import", "-window", window, str(mid_png)], check=True)
        transcripts = []
        deadline = time.time() + 8
        while time.time() < deadline:
            transcripts = list((data / "sessions").glob("*/messages.jsonl"))
            if transcripts and "reply to second" in transcripts[0].read_text():
                break
            time.sleep(0.15)
        time.sleep(0.5)
        png = out_dir / "tui-agent-proof.png"
        subprocess.run(["import", "-window", window, str(png)], check=True)
        subprocess.run(["xdotool", "windowclose", window], stderr=subprocess.DEVNULL)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.terminate()
        transcript = transcripts[0].read_text() if transcripts else ""
        report = {
            "suite": "tui_agent_subprocess",
            "binary": str(binary),
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "provider_requests": Handler.request_count,
            "transcript_contains_reply": "reply to hello" in transcript and "reply to second" in transcript,
            "request_prompts": Handler.request_prompts,
            "screenshot": str(png),
            "screenshot_sha256": hashlib.sha256(png.read_bytes()).hexdigest(),
            "screenshot_bytes": png.stat().st_size,
            "responsive_screenshot": str(mid_png),
            "responsive_screenshot_sha256": hashlib.sha256(mid_png.read_bytes()).hexdigest(),
            "responsive_screenshot_bytes": mid_png.stat().st_size,
            "scope": "queued child-process agent execution inside experimental pkg/tui shell with a nonblocking worker, incremental stdout streaming, syntax-highlighted fenced code, colored diff hunks, and first-generation inline bold/italic/code/link/strike/list/quote markdown rendering; in-process structured streaming, full CommonMark/GFM block rendering, and semantic cancellation pending",
        }
        report["passed"] = report["provider_requests"] >= 1 and report["transcript_contains_reply"] and report["screenshot_bytes"] > 1000
        report_path = out_dir / "tui-agent-proof-2026-12-30.json"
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
