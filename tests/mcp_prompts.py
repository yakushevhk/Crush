#!/usr/bin/env python3
"""Synthetic end-to-end MCP prompt projection test.

Uses only loopback provider traffic and a local newline-delimited JSON-RPC
stdio child. No external service or real credential is used.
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

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from mock_edit_test_resume import sse_response_body, tool_message

MCP_SERVER = r'''#!/usr/bin/env python3
import json, sys
for line in sys.stdin:
    try:
        req = json.loads(line)
    except Exception:
        continue
    method = req.get("method")
    rid = req.get("id")
    if method == "server/discover":
        # Exercise the documented auto-probe restart path for legacy servers.
        sys.exit(1)
    if method == "initialize":
        result = {"protocolVersion": "2025-11-25", "capabilities": {"prompts": {}}, "serverInfo": {"name": "prompt-mock", "version": "1"}}
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        result = {"tools": []}
    elif method == "prompts/list":
        result = {"prompts": [{"name": "review", "title": "Review", "description": "review synthetic code", "arguments": [{"name": "path", "required": True}]}]}
    elif method == "prompts/get":
        path = (req.get("params") or {}).get("arguments", {}).get("path", "missing")
        result = {"description": "synthetic review", "messages": [{"role": "user", "content": {"type": "text", "text": "prompt-output:" + path}}]}
    else:
        if rid is not None:
            print(json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}}), flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}), flush=True)
'''

class Provider:
    def __init__(self):
        self.agent_requests = 0
        self.requests = []
        self.errors = []
        self.done = threading.Event()
        self.ready = threading.Event()
    def serve(self):
        outer = self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                try:
                    body = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
                    outer.requests.append(body)
                    if not body.get("tools"):
                        msg = {"role": "assistant", "content": "synthetic-title"}
                        count = 0
                    else:
                        outer.agent_requests += 1
                        count = outer.agent_requests
                        if count == 1:
                            msg = tool_message("list_prompts", "list_mcp_prompts", {"mcp_name": "promptsrv"})
                        elif count == 2:
                            msg = tool_message("get_prompt", "get_mcp_prompt", {"mcp_name": "promptsrv", "prompt_name": "review", "arguments": {"path": "src/app.py"}})
                        elif count == 3:
                            text = json.dumps(body)
                            assert "Review (review)" in text, text
                            assert "prompt-output:src/app.py" in text, text
                            msg = {"role": "assistant", "content": "mcp-prompts-complete"}
                        else:
                            raise AssertionError("unexpected agent request")
                    raw = sse_response_body(msg, body["model"], count)
                    self.send_response(200)
                    self.send_header("content-type", "text/event-stream")
                    self.send_header("content-length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    if count == 3:
                        outer.done.set()
                except Exception as exc:
                    outer.errors.append(repr(exc)); outer.done.set()
                    try:
                        raw = json.dumps({"error": {"message": repr(exc)}}).encode()
                        self.send_response(500); self.send_header("content-length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
                    except Exception:
                        pass
            def log_message(self, *args): pass
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        self.ready.set()
        while not self.done.is_set():
            self.server.handle_request()
        self.server.server_close()

def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="crush-mcp-prompts-"))
    try:
        project, data = tmp / "project", tmp / "data"
        project.mkdir(); data.mkdir()
        (project / "mcp_server.py").write_text(MCP_SERVER)
        provider = Provider()
        thread = threading.Thread(target=provider.serve, daemon=True)
        thread.start(); provider.ready.wait(5)
        (project / "crush.json").write_text(json.dumps({
            "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{provider.port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
            "models": {"large": {"provider": "local", "model": "synthetic-model"}},
            "mcp": {"promptsrv": {"type": "stdio", "command": "python3", "args": ["mcp_server.py"], "timeout": 5}},
        }))
        env = os.environ.copy(); env["CRUSH_DATA_DIR"] = str(data)
        started = time.perf_counter()
        proc = subprocess.run([str(binary), "--cwd", str(project), "--data-dir", str(data), "run", "--yolo", "exercise synthetic MCP prompts"], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=45)
        thread.join(8)
        checks = {
            "exit_zero": proc.returncode == 0,
            "final_answer": "mcp-prompts-complete" in proc.stdout,
            "three_agent_requests": provider.agent_requests == 3,
            "no_provider_errors": not provider.errors,
        }
        report = {"passed": all(checks.values()), "checks": checks, "run": {"returncode": proc.returncode, "stdout": proc.stdout[-1000:], "stderr": proc.stderr[-1000:], "wall_ms": round((time.perf_counter() - started) * 1000, 3)}, "provider_errors": provider.errors, "agent_requests": provider.agent_requests}
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["passed"] else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

if __name__ == "__main__":
    raise SystemExit(main())
