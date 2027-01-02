#!/usr/bin/env python3
"""Loopback proof that provider SSE text reaches stdout incrementally."""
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


def openai_sse(delta, usage=None, finish=None):
    chunk = {"id": "chatcmpl-live", "object": "chat.completion.chunk", "created": 1, "model": "synthetic-model", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if usage is not None:
        chunk["usage"] = usage
    return "data: " + json.dumps(chunk, separators=(",", ":")) + "\n\n"


def event_lines(events):
    return "".join("data: " + json.dumps(event, separators=(",", ":")) + "\n\n" for event in events)


def body_for_path(path):
    if path.endswith("/chat/completions"):
        return (
            openai_sse({"role": "assistant"})
            + openai_sse({"content": "hel"})
            + openai_sse({"content": "lo"})
            + openai_sse({}, finish="stop")
            + openai_sse({}, usage={"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6})
            + "data: [DONE]\n\n"
        )
    if path.endswith("/responses"):
        return event_lines([
            {"type": "response.created", "response": {"id": "resp_live", "model": "synthetic-model", "created_at": 1}},
            {"type": "response.output_text.delta", "delta": "hel"},
            {"type": "response.output_text.delta", "delta": "lo"},
            {"type": "response.completed", "response": {"id": "resp_live", "model": "synthetic-model", "created_at": 1, "usage": {"input_tokens": 4, "output_tokens": 2, "total_tokens": 6}}},
        ])
    return event_lines([
        {"type": "message_start", "message": {"id": "msg_live", "model": "synthetic-model", "usage": {"input_tokens": 4, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hel"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "lo"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
        {"type": "message_stop"},
    ])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    request_count = 0
    model_first_write_at = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        type(self).request_count += 1
        count = type(self).request_count
        length = int(self.headers.get("content-length", "0"))
        request_body = json.loads(self.rfile.read(length) or b"{}")
        # Title generation is asynchronous and can be the first or second request.
        # The delayed stream must therefore be keyed to the actual tool-bearing
        # coding-model request, not to arrival order.
        is_model_request = bool(request_body.get("tools"))
        body = body_for_path(self.path)
        split = body.index('"lo"') + 1
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        first = body[:split].encode()
        rest = body[split:].encode()
        self.wfile.write((format(len(first), "x") + "\r\n").encode() + first + b"\r\n")
        self.wfile.flush()
        if is_model_request:
            type(self).model_first_write_at = time.monotonic()
        time.sleep(0.65 if is_model_request else 0.0)
        self.wfile.write((format(len(rest), "x") + "\r\n").encode() + rest + b"\r\n0\r\n\r\n")
        self.wfile.flush()


def run_case(binary, provider_type):
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-stream-e2e-"))
    Handler.request_count = 0
    Handler.model_first_write_at = None
    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    project = root / "project"; data = root / "data"; project.mkdir(); data.mkdir()
    config = {
        "providers": {"local": {"type": provider_type, "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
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
    first_after_flush = None if first_at is None or Handler.model_first_write_at is None else (start + first_at) - Handler.model_first_write_at
    result = {
        "passed": proc.returncode == 0 and first_after_flush is not None and 0 <= first_after_flush < 0.35 and end_at > 0.55 and stdout == "hello\n" and not stderr,
        "first_stdout_seconds": first_at,
        "first_stdout_after_first_chunk_seconds": first_after_flush,
        "exit_seconds": end_at,
        "stdout": stdout,
        "stderr": stderr,
        "returncode": proc.returncode,
        "provider_requests": Handler.request_count,
    }
    shutil.rmtree(root, ignore_errors=True)
    return result


def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    cases = {}
    for name, provider_type in [("openai_compatible", "openai-compat"), ("openai_responses", "openai"), ("anthropic_messages", "anthropic")]:
        cases[name] = run_case(binary, provider_type)
    result = {"suite": "streaming_incremental", "passed": all(case["passed"] for case in cases.values()), "cases": cases}
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
