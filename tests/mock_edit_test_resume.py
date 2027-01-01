#!/usr/bin/env python3
"""Synthetic clean-repo edit/test/resume scenario for the Blood Crush binary.

No real provider, repository content, credential, or user data is used. The
scenario starts a local OpenAI-compatible mock, drives view/edit/bash through a
clean synthetic Python project, then resumes the persisted session and verifies
that the provider receives the prior transcript. It emits raw JSON measurements.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

class MockProvider:
    def __init__(self):
        self.requests = []
        self.agent_requests = 0
        self.errors = []
        self.ready = threading.Event()
        self.done = threading.Event()
        self.expect_continue = os.environ.get("CRUSH_SQL_CONTINUE_RUN") == "1"

    def serve(self):
        outer = self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                try:
                    length = int(self.headers.get("content-length", "0"))
                    body = json.loads(self.rfile.read(length))
                    outer.requests.append({"time": time.time(), "path": self.path, "body": body})
                    is_agent_turn = bool(body.get("tools"))
                    if not is_agent_turn:
                        # Upstream first asks the small-model title generator before
                        # starting the coder agent. Blood does not yet have that
                        # request; answer it generically without consuming the
                        # scripted edit/test/resume sequence.
                        count = 0
                        msg = {"role": "assistant", "content": "synthetic-title"}
                    else:
                        outer.agent_requests += 1
                        count = outer.agent_requests
                        if count == 1:
                            msg = tool_message("call_view", "view", {"file_path": "app.py"})
                        elif count == 2:
                            assert body["messages"][-1]["role"] == "tool"
                            assert "return a - b" in content_text(body["messages"][-1].get("content"))
                            msg = tool_message("call_edit", "edit", {
                                "file_path": "app.py",
                                "old_string": "def add(a, b):\n    return a - b\n",
                                "new_string": "def add(a, b):\n    return a + b\n",
                            })
                        elif count == 3:
                            msg = tool_message("call_test", "bash", {
                                "description": "run synthetic unit tests",
                                "command": "python3 -m unittest -v",
                            })
                        elif count == 4:
                            text = json.dumps(body)
                            assert "Ran 1 test" in text and "OK" in text, text
                            msg = {"role": "assistant", "content": "edit-test-complete"}
                        elif count == 5:
                            roles = [m["role"] for m in body["messages"]]
                            assert roles[0] == "system", roles
                            assert "fix the synthetic add function" in json.dumps(body)
                            assert "edit-test-complete" in json.dumps(body)
                            msg = {"role": "assistant", "content": "resume-complete"}
                        elif count == 6 and outer.expect_continue:
                            assert "resume-complete" in json.dumps(body)
                            msg = {"role": "assistant", "content": "continue-complete"}
                        else:
                            raise AssertionError(f"unexpected agent request {count}")
                    if body.get("stream"):
                        raw = sse_response_body(msg, body["model"], len(outer.requests))
                        content_type = "text/event-stream"
                    else:
                        response = {
                            "id": f"chatcmpl-{count}", "object": "chat.completion", "created": 1,
                            "model": body["model"],
                            "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
                            "usage": {"prompt_tokens": 10 + count, "completion_tokens": 2, "total_tokens": 12 + count},
                        }
                        raw = json.dumps(response).encode()
                        content_type = "application/json"
                    self.send_response(200)
                    self.send_header("content-type", content_type)
                    self.send_header("content-length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    if is_agent_turn and count == (6 if outer.expect_continue else 5):
                        outer.done.set()
                except Exception as exc:
                    outer.errors.append(repr(exc))
                    raw = json.dumps({"error": {"message": repr(exc)}}).encode()
                    self.send_response(500)
                    self.send_header("content-length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    outer.done.set()
            def log_message(self, *args):
                pass
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        self.ready.set()
        while not self.done.is_set():
            self.server.handle_request()
        self.server.server_close()

def content_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif isinstance(item.get("content"), str):
                    parts.append(item["content"])
                else:
                    parts.append(json.dumps(item, sort_keys=True))
        return "\n".join(parts)
    return "" if content is None else json.dumps(content, sort_keys=True)

def sse_chunk(model, count, delta, finish_reason=None, usage=None):
    chunk = {
        "id": f"chatcmpl-{count}", "object": "chat.completion.chunk", "created": 1, "model": model,
        "choices": ([] if usage is not None else [{"index": 0, "delta": delta, "finish_reason": finish_reason}]),
    }
    if usage is not None:
        chunk["usage"] = usage
    return "data: " + json.dumps(chunk, separators=(",", ":")) + "\n\n"

def sse_response_body(msg, model, count):
    parts = [sse_chunk(model, count, {"role": "assistant"})]
    finish = "stop"
    if msg.get("tool_calls"):
        finish = "tool_calls"
        call = msg["tool_calls"][0]
        first = {"id": call["id"], "type": "function", "index": 0, "function": {"name": call["function"]["name"], "arguments": ""}}
        parts.append(sse_chunk(model, count, {"tool_calls": [first]}))
        arguments = call["function"]["arguments"]
        # Deliberately split tool input across small partial SSE frames. This is
        # part of the adversarial wire coverage rather than a cosmetic mock detail.
        step = 7
        for at in range(0, len(arguments), step):
            piece = {"index": 0, "function": {"arguments": arguments[at:at + step]}}
            parts.append(sse_chunk(model, count, {"tool_calls": [piece]}))
    elif msg.get("content") is not None:
        parts.append(sse_chunk(model, count, {"content": msg["content"]}))
    parts.append(sse_chunk(model, count, {}, finish))
    usage = {"prompt_tokens": 10 + count, "completion_tokens": 2, "total_tokens": 12 + count}
    parts.append(sse_chunk(model, count, {}, usage=usage))
    parts.append("data: [DONE]\n\n")
    return "".join(parts).encode()

def tool_message(call_id, name, arguments):
    return {
        "role": "assistant", "content": None,
        "tool_calls": [{"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}],
    }

def write_project(root):
    (root / "app.py").write_text("def add(a, b):\n    return a - b\n")
    (root / "test_app.py").write_text(
        "import unittest\nfrom app import add\n\n"
        "class AddTest(unittest.TestCase):\n"
        "    def test_add(self):\n"
        "        self.assertEqual(add(2, 3), 5)\n\n"
        "if __name__ == '__main__':\n"
        "    unittest.main()\n"
    )

def run_command(binary, project, data, config, args):
    env = os.environ.copy()
    env["CRUSH_DATA_DIR"] = str(data)
    env["CRUSH_CONFIG_DIR"] = str(config)
    started = time.perf_counter()
    proc = subprocess.run(
        ["/usr/bin/time", "-v", binary, "--cwd", str(project), "--data-dir", str(data)] + args,
        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env, timeout=90,
    )
    time_fields = {}
    for line in proc.stderr.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            if key.strip() in {"User time (seconds)", "System time (seconds)", "Maximum resident set size (kbytes)", "Elapsed (wall clock) time (h:mm:ss or m:ss)", "Percent of CPU this job got"}:
                time_fields[key.strip()] = value.strip()
    return {
        "argv": proc.args, "returncode": proc.returncode,
        "stdout": proc.stdout, "stderr": proc.stderr,
        "wall_ms": round((time.perf_counter() - started) * 1000, 3),
        "time": time_fields,
    }

def run(binary, project, data, config, args):
    return run_command(binary, project, data, config, ["run", "--yolo"] + args)

def discover_session_id(binary, project, data, config):
    direct = data / "sessions"
    if direct.exists():
        sessions = list(direct.iterdir())
        if len(sessions) == 1:
            return sessions[0].name, None
    listed = run_command(binary, project, data, config, ["session", "list", "--json"])
    if listed["returncode"] != 0:
        return "", listed
    try:
        rows = json.loads(listed["stdout"])
    except Exception:
        return "", listed
    if len(rows) != 1:
        return "", listed
    return rows[0].get("id") or rows[0].get("uuid") or "", listed

def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood").resolve()
    if not binary.exists():
        raise SystemExit(f"binary missing: {binary}")
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="crush-synthetic-"))
    try:
        project, data, config = tmp / "project", tmp / "data", tmp / "config"
        project.mkdir(); data.mkdir(); config.mkdir()
        write_project(project)
        provider = MockProvider()
        thread = threading.Thread(target=provider.serve, daemon=True)
        thread.start(); provider.ready.wait(5)
        (project / "crush.json").write_text(json.dumps({
            "providers": {"local": {
                "type": "openai-compat", "base_url": f"http://127.0.0.1:{provider.port}/v1",
                "api_key": "synthetic", "models": [{"id": "synthetic-model", "name": "Synthetic Model"}],
            }},
            "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        }))
        first = run(str(binary), project, data, config, ["fix the synthetic add function"])
        if os.environ.get("CRUSH_SQL_ONLY_RESUME") == "1":
            jsonl_sessions = data / "sessions"
            if jsonl_sessions.exists():
                jsonl_sessions.rename(data / "sessions-jsonl-moved-away")
        session_id, session_listing = discover_session_id(str(binary), project, data, config)
        second = run(str(binary), project, data, config, ["--session", session_id, "confirm the prior fix"]) if session_id else None
        if os.environ.get("CRUSH_SQL_CONTINUE_RUN") == "1":
            jsonl_sessions = data / "sessions"
            if jsonl_sessions.exists():
                moved = data / "sessions-jsonl-moved-before-continue"
                if moved.exists():
                    shutil.rmtree(moved)
                jsonl_sessions.rename(moved)
        third = run(str(binary), project, data, config, ["--continue", "confirm continuation"]) if os.environ.get("CRUSH_SQL_CONTINUE_RUN") == "1" else None
        thread.join(10)
        checks = {
            "first_exit_zero": first["returncode"] == 0,
            "first_final_answer": "edit-test-complete" in first["stdout"],
            "source_corrected": "return a + b" in (project / "app.py").read_text(),
            "one_session_created": bool(session_id),
            "resume_exit_zero": bool(second and second["returncode"] == 0),
            "resume_final_answer": bool(second and "resume-complete" in second["stdout"]),
            "mock_saw_five_agent_requests": provider.agent_requests == (6 if provider.expect_continue else 5),
            "continue_exit_zero": (third is None or third["returncode"] == 0),
            "continue_final_answer": (third is None or "continue-complete" in third["stdout"]),
            "mock_errors_empty": not provider.errors,
        }
        report = {
            "scenario": "synthetic_edit_test_resume",
            "binary": str(binary), "checks": checks,
            "passed": all(checks.values()),
            "raw": {
                "first": first, "second": second, "third": third,
                "provider_request_count": len(provider.requests),
                "provider_agent_request_count": provider.agent_requests,
                "provider_requests": provider.requests,
                "provider_message_roles": [[m.get("role") for m in q["body"].get("messages", [])] for q in provider.requests],
                "provider_request_summaries": [{"stream": q["body"].get("stream"), "model": q["body"].get("model"), "message_count": len(q["body"].get("messages", [])), "last_messages": q["body"].get("messages", [])[-3:]} for q in provider.requests],
                "provider_errors": provider.errors,
                "session_id": session_id,
                "session_listing": session_listing,
            },
        }
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["passed"] else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

if __name__ == "__main__":
    raise SystemExit(main())
