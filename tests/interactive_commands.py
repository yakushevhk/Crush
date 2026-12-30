#!/usr/bin/env python3
"""Synthetic interactive slash-command evidence for the Blood binary."""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


def outer_agent_count(requests):
    return sum(1 for body in requests if body.get("tools"))


def main():
    binary = str(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve())
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-interactive-"))
    ready = threading.Event()
    done = threading.Event()
    requests = []
    errors = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
                requests.append(body)
                is_agent = bool(body.get("tools"))
                msg = {"role": "assistant", "content": "interactive-complete" if is_agent else "synthetic-title"}
                if body.get("stream"):
                    chunk = {"id": "chatcmpl-interactive", "object": "chat.completion.chunk", "created": 1, "model": body["model"], "choices": [{"index": 0, "delta": msg, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
                    raw = ("data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n").encode()
                    content_type = "text/event-stream"
                else:
                    response = {"id": "chatcmpl-interactive", "object": "chat.completion", "created": 1, "model": body["model"], "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
                    raw = json.dumps(response).encode()
                    content_type = "application/json"
                self.send_response(200)
                self.send_header("content-type", content_type)
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                if is_agent and outer_agent_count(requests) >= 2:
                    done.set()
            except Exception as exc:
                errors.append(repr(exc))
                done.set()
        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    def serve():
        ready.set()
        while not done.is_set():
            server.handle_request()
        server.server_close()
    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    ready.wait(5)
    try:
        project = root / "project"; project.mkdir()
        data = root / "data"; data.mkdir()
        config = {
            "providers": {
                "local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "other-model"}, {"id": "synthetic-model"}]},
                "alt": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "alt-model"}]},
            },
            "models": {"large": {"provider": "local", "model": "other-model"}},
        }
        (project / "crush.json").write_text(json.dumps(config))
        (project / "src").mkdir()
        (project / "src" / "deep_fuzzy_target.txt").write_text("synthetic")
        (project / "README.md").write_text("synthetic")
        input_text = "/files dfzt\n/models\n/model\n/model local/not-a-model\n/model alt/alt-model\n/session\nhello interactive\n/exit\n"
        proc = subprocess.run([binary, "--cwd", str(project), "--data-dir", str(data), "interactive", "--yolo"], input=input_text, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
        session_ids = [path.name for path in (data / "sessions").iterdir() if path.is_dir()]
        if len(session_ids) != 1:
            raise AssertionError("expected exactly one interactive session, got " + repr(session_ids))
        session_id = session_ids[0]
        prefix = session_id[:8]
        switch_input = f"/sessions\n/session {prefix}\n/session\nsecond interactive\n/exit\n"
        proc2 = subprocess.run([binary, "--cwd", str(project), "--data-dir", str(data), "interactive", "--yolo"], input=switch_input, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
        thread.join(8)
        agent_requests = [body for body in requests if body.get("tools")]
        second_messages = agent_requests[1].get("messages", []) if len(agent_requests) > 1 else []
        second_wire = json.dumps(second_messages)
        passed = (
            proc.returncode == 0 and proc2.returncode == 0 and len(agent_requests) == 2
            and agent_requests[0].get("model") == "alt-model"
            and "src/deep_fuzzy_target.txt" in proc.stdout and "files matching 'dfzt'" in proc.stdout
            and "active model: configured default" in proc.stdout and "unknown configured model: local/not-a-model" in proc.stderr and "active model: alt/alt-model" in proc.stdout and "alt/alt-model" in proc.stdout and "local/synthetic-model" in proc.stdout
            and "active session: latest" in proc.stdout and "interactive-complete" in proc.stdout
            and session_id in proc2.stdout and f"active session: {session_id}" in proc2.stdout
            and "hello interactive" in second_wire and "second interactive" in second_wire
            and not errors
        )
        result = {
            "suite": "interactive_commands",
            "passed": passed,
            "returncode": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "switch_returncode": proc2.returncode,
            "switch_stdout": proc2.stdout,
            "switch_stderr": proc2.stderr,
            "session_id": session_id,
            "session_prefix": prefix,
            "second_wire_contains_first_turn": "hello interactive" in second_wire,
            "second_wire_contains_second_turn": "second interactive" in second_wire,
            "agent_models": [body.get("model") for body in agent_requests],
            "errors": errors,
        }
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)

if __name__ == "__main__":
    raise SystemExit(main())
