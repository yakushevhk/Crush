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
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer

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
        result = {"protocolVersion": "2025-11-25", "capabilities": {"prompts": {}, "resources": {}}, "serverInfo": {"name": "prompt-mock", "version": "1"}}
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        result = {"tools": []}
    elif method == "resources/list":
        result = {"resources": [{"uri": "synthetic://resource", "name": "Synthetic Resource", "title": "Synthetic Resource", "description": "loopback resource", "mimeType": "text/plain"}]}
    elif method == "resources/read":
        result = {"contents": [{"uri": "synthetic://resource", "mimeType": "text/plain", "text": "resource-output:synthetic"}]}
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
                            msg = tool_message("list_resources", "list_mcp_resources", {"mcp_name": "promptsrv"})
                        elif count == 2:
                            assert "Synthetic Resource (synthetic://resource)" in json.dumps(body), json.dumps(body)
                            msg = tool_message("read_resource", "read_mcp_resource", {"mcp_name": "promptsrv", "uri": "synthetic://resource"})
                        elif count == 3:
                            assert "resource-output:synthetic" in json.dumps(body), json.dumps(body)
                            msg = tool_message("list_prompts", "list_mcp_prompts", {"mcp_name": "promptsrv"})
                        elif count == 4:
                            assert "Review (review)" in json.dumps(body), json.dumps(body)
                            msg = tool_message("get_prompt", "get_mcp_prompt", {"mcp_name": "promptsrv", "prompt_name": "review", "arguments": {"path": "src/app.py"}})
                        elif count == 5:
                            text = json.dumps(body)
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
                    if count == 5:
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


class McpHttpServer:
    def __init__(self):
        self.requests = []
        self.errors = []
        self.done = threading.Event()
        self.ready = threading.Event()
    def serve(self):
        outer = self
        class Handler(BaseHTTPRequestHandler):
            def _send(self, status, payload=None, session=False):
                raw = b"" if payload is None else json.dumps(payload).encode()
                self.send_response(status)
                if payload is not None:
                    self.send_header("content-type", "application/json")
                if session:
                    self.send_header("Mcp-Session-Id", "synthetic-session")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                if raw:
                    self.wfile.write(raw)
            def do_POST(self):
                try:
                    body = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
                    outer.requests.append({"headers": dict(self.headers), "body": body})
                    method = body.get("method")
                    rid = body.get("id")
                    if method == "server/discover":
                        self._send(404, {"error": "legacy probe unsupported"})
                    elif method == "initialize":
                        self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2025-11-25", "capabilities": {"prompts": {}, "resources": {}}, "serverInfo": {"name": "prompt-http-mock", "version": "1"}}}, session=True)
                    elif method == "notifications/initialized":
                        self._send(202)
                    elif method == "resources/list":
                        self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"resources": [{"uri": "synthetic://resource", "name": "Synthetic Resource", "title": "Synthetic Resource", "description": "loopback resource", "mimeType": "text/plain"}]}})
                    elif method == "resources/read":
                        self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"contents": [{"uri": "synthetic://resource", "mimeType": "text/plain", "text": "resource-output:synthetic"}]}})
                    elif method == "prompts/list":
                        self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"prompts": [{"name": "review", "title": "Review", "description": "review synthetic code", "arguments": [{"name": "path", "required": True}]}]}})
                    elif method == "prompts/get":
                        path = (body.get("params") or {}).get("arguments", {}).get("path", "missing")
                        self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"description": "synthetic review", "messages": [{"role": "user", "content": {"type": "text", "text": "prompt-output:" + path}}]}})
                    elif method == "tools/list":
                        self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"tools": []}})
                    else:
                        self._send(200, {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}})
                except Exception as exc:
                    outer.errors.append(repr(exc))
                    try: self._send(500, {"error": repr(exc)})
                    except Exception: pass
            def do_DELETE(self):
                self.send_response(200); self.send_header("content-length", "0"); self.end_headers()
            def log_message(self, *args): pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        self.ready.set()
        while True:
            self.server.handle_request()

def run_transport(binary, transport, tmp):
    project, data = tmp / ("project-" + transport), tmp / ("data-" + transport)
    project.mkdir(); data.mkdir()
    provider = Provider()
    provider_thread = threading.Thread(target=provider.serve, daemon=True)
    provider_thread.start(); provider.ready.wait(5)
    if transport == "stdio":
        (project / "mcp_server.py").write_text(MCP_SERVER)
        mcp_config = {"type": "stdio", "command": "python3", "args": ["mcp_server.py"], "timeout": 5}
        mcp_server = None; mcp_thread = None
    else:
        mcp_server = McpHttpServer()
        mcp_thread = threading.Thread(target=mcp_server.serve, daemon=True)
        mcp_thread.start(); mcp_server.ready.wait(5)
        mcp_config = {"type": "http", "url": f"http://127.0.0.1:{mcp_server.port}/mcp", "timeout": 5}
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{provider.port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        "mcp": {"promptsrv": mcp_config},
    }))
    env = os.environ.copy(); env["CRUSH_DATA_DIR"] = str(data)
    started = time.perf_counter()
    proc = subprocess.run([str(binary), "--cwd", str(project), "--data-dir", str(data), "run", "--yolo", "exercise synthetic MCP prompts"], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=45)
    provider_thread.join(8)
    checks = {
        "exit_zero": proc.returncode == 0,
        "final_answer": "mcp-prompts-complete" in proc.stdout,
        "five_agent_requests": provider.agent_requests == 5,
        "no_provider_errors": not provider.errors,
    }
    if transport == "http":
        checks["http_resource_prompt_requests"] = sum(1 for q in mcp_server.requests if q["body"].get("method") in ("resources/list", "resources/read", "prompts/list", "prompts/get")) == 4
        checks["no_mcp_errors"] = not mcp_server.errors
    return {"passed": all(checks.values()), "checks": checks, "run": {"returncode": proc.returncode, "stdout": proc.stdout[-1000:], "stderr": proc.stderr[-1000:], "wall_ms": round((time.perf_counter() - started) * 1000, 3)}, "provider_errors": provider.errors, "agent_requests": provider.agent_requests, "mcp_methods": [q["body"].get("method") for q in (mcp_server.requests if transport == "http" else [])], "mcp_errors": (mcp_server.errors if transport == "http" else [])}

def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="crush-mcp-prompts-"))
    try:
        results = {transport: run_transport(binary, transport, tmp) for transport in ("stdio", "http")}
        report = {"passed": all(result["passed"] for result in results.values()), "transports": results}
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["passed"] else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

if __name__ == "__main__":
    raise SystemExit(main())
