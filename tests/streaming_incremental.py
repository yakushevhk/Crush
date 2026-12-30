#!/usr/bin/env python3
"""Loopback proof that OpenAI-compatible SSE text reaches stdout incrementally."""
import json
import os
import pathlib
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


def sse(delta, usage=None, finish=None):
    chunk = {"id": "chatcmpl-live", "object": "chat.completion.chunk", "created": 1, "model": "synthetic-model", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if usage is not None:
        chunk["usage"] = usage
    return "data: " + json.dumps(chunk, separators=(",", ":")) + "\n\n"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    request_count = 0

    def log_message(self, *args):
        pass

    def do_POST(self):
        type(self).request_count += 1
        count = type(self).request_count
        length = int(self.headers.get("content-length", "0"))
        self.rfile.read(length)
        body = (
            sse({"role": "assistant"})
            + sse({"content": "hel"})
            + sse({"content": "lo"})
            + sse({}, finish="stop")
            + sse({}, usage={"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6})
            + "data: [DONE]\n\n"
        )
        split = body.index('lo') + 1
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        first = body[:split].encode()
        rest = body[split:].encode()
        self.wfile.write((format(len(first), "x") + "\r\n").encode() + first + b"\r\n")
        self.wfile.flush()
        time.sleep(0.65 if count > 1 else 0.0)
        self.wfile.write((format(len(rest), "x") + "\r\n").encode() + rest + b"\r\n0\r\n\r\n")
        self.wfile.flush()


def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-stream-e2e-"))
    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    project = root / "project"; data = root / "data"; project.mkdir(); data.mkdir()
    config = {
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }
    (project / "crush.json").write_text(json.dumps(config))
    env = os.environ.copy(); env["XDG_DATA_HOME"] = str(data); env["XDG_CONFIG_HOME"] = str(data / "config"); env["XDG_CACHE_HOME"] = str(data / "cache")
    start = time.monotonic()
    proc = subprocess.Popen([str(binary), "run", "--cwd", str(project), "--data-dir", str(data), "stream hello"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    first_at = None; collected = bytearray()
    deadline = start + 5
    while time.monotonic() < deadline:
        if proc.stdout is not None:
            ready, _, _ = select.select([proc.stdout], [], [], 0.05)
            if ready:
                piece = os.read(proc.stdout.fileno(), 4096)
                if piece:
                    if first_at is None:
                        first_at = time.monotonic() - start
                    collected.extend(piece)
        if proc.poll() is not None:
            break
    try:
        proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        proc.kill(); proc.wait()
    stderr = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
    end_at = time.monotonic() - start
    server.shutdown(); server.server_close(); thread.join(3)
    stdout = collected.decode(errors="replace")
    result = {
        "suite": "streaming_incremental",
        "passed": proc.returncode == 0 and first_at is not None and first_at < 0.45 and end_at > 0.55 and stdout == "hello\n" and not stderr,
        "first_stdout_seconds": first_at,
        "exit_seconds": end_at,
        "stdout": stdout,
        "stderr": stderr,
        "returncode": proc.returncode, "provider_requests": Handler.request_count,
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    shutil.rmtree(root, ignore_errors=True)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
