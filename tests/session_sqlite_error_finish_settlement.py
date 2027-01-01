#!/usr/bin/env python3
"""Paired physical proof for provider-error finish settlement of streamed SQL rows."""
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_agent_subprocess as base
from session_sqlite_live_lifecycle import normalized_rows, raw_rows


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class ErrorFinishHandler(BaseHTTPRequestHandler):
    errors = []
    chat_payloads = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
            type(self).chat_payloads.append(payload)
            if not payload.get("tools"):
                body = "".join([
                    base.sse_chunk({"role": "assistant"}),
                    base.sse_chunk({"content": "title"}),
                    base.sse_chunk({}, "stop"),
                    "data: [DONE]\n\n",
                ]).encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("cache-control", "no-cache")
            self.end_headers()
            self.wfile.write(base.sse_chunk({"role": "assistant"}).encode())
            self.wfile.flush()
            self.wfile.write(base.sse_chunk({"content": "he"}).encode())
            self.wfile.flush()
            first = {"id": "errorfinish_0", "type": "function", "index": 0, "function": {"name": "view", "arguments": ""}}
            self.wfile.write(base.sse_chunk({"tool_calls": [first]}).encode())
            self.wfile.flush()
            piece = {"index": 0, "function": {"arguments": "{\"file_path\":\"a.t"}}
            self.wfile.write(base.sse_chunk({"tool_calls": [piece]}).encode())
            self.wfile.flush()
            time.sleep(0.65)
            self.wfile.write(base.sse_chunk({}, "insufficient_system_resource", usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}).encode())
            self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except Exception as exc:
            type(self).errors.append(repr(exc))


def launch_side(binary, side_root, port):
    side_root.mkdir(parents=True)
    project = bp.make_project(side_root, port)
    (project / "a.txt").write_text("alpha\nbeta\ngamma\n")
    data = side_root / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    command = [binary, "--cwd", str(project), "--data-dir", str(data), "--yolo", "run", "-q", "errorsql"]
    proc = subprocess.Popen(command, cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL)
    return proc, project, data


def unfinished_input_state(rows):
    for role, parts, *_rest in rows:
        if role != "assistant":
            continue
        parsed = json.loads(parts)
        if any(part.get("type") == "finish" for part in parsed):
            continue
        for part in parsed:
            data = part.get("data", {})
            if part.get("type") == "tool_call" and data.get("id") == "errorfinish_0" and data.get("input") == "" and data.get("finished") is False:
                return True
    return False


def error_settled_state(rows):
    saw_error_finish = False
    saw_finished_call = False
    saw_abandoned_result = False
    for role, parts, *_rest in rows:
        parsed = json.loads(parts)
        if role == "assistant":
            for part in parsed:
                data = part.get("data", {})
                if part.get("type") == "finish" and data.get("reason") == "error":
                    saw_error_finish = True
                if part.get("type") == "tool_call" and data.get("id") == "errorfinish_0" and data.get("finished") is True:
                    saw_finished_call = True
        elif role == "tool":
            for part in parsed:
                data = part.get("data", {})
                if part.get("type") == "tool_result" and data.get("tool_call_id") == "errorfinish_0" and data.get("is_error") is True and "never run" in data.get("content", ""):
                    saw_abandoned_result = True
    return saw_error_finish and saw_finished_call and saw_abandoned_result


def observe(binary, root, port):
    proc, project, data = launch_side(binary, root, port)
    db = data / "crush.db"
    # Poll while the deterministic server holds the terminal error chunk back.
    deadline = time.monotonic() + 2.0
    unfinished_rows = []
    unfinished_ok = False
    while time.monotonic() < deadline:
        try:
            unfinished_rows = raw_rows(db)
            if unfinished_input_state(unfinished_rows):
                unfinished_ok = True
                break
        except Exception:
            pass
        time.sleep(0.03)
    stdout, stderr = proc.communicate(timeout=12)
    final_rows = raw_rows(db)
    final_normalized = normalized_rows(db, project)
    return {
        "proc": proc,
        "stdout": stdout,
        "stderr": stderr,
        "unfinished_rows": unfinished_rows,
        "unfinished_ok": unfinished_ok,
        "final_rows": final_rows,
        "final_normalized": final_normalized,
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_error_finish_settlement.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-error-finish-sql-proof-"))
    ErrorFinishHandler.errors = []
    ErrorFinishHandler.chat_payloads = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), ErrorFinishHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    upstream = observe(upstream_bin, root / "upstream", server.server_port)
    blood = observe(blood_bin, root / "blood", server.server_port)
    server.shutdown()
    server.server_close()
    thread.join(3)

    comparisons = []
    def check(name, ok, detail=None):
        comparisons.append({"name": name, "pass": bool(ok), "detail": detail})

    for side, item in (("upstream", upstream), ("blood", blood)):
        check(f"{side} unfinished streamed input state persisted before error finish", item["unfinished_ok"])
        check(f"{side} final SQL has provider-error settlement", error_settled_state(item["final_rows"]))
        check(f"{side} stderr empty", not item["stderr"], item["stderr"][-500:])
    check("upstream and blood exit statuses match", upstream["proc"].returncode == blood["proc"].returncode, {"upstream": upstream["proc"].returncode, "blood": blood["proc"].returncode})
    check("upstream and blood stdout match", upstream["stdout"] == blood["stdout"], {"upstream": upstream["stdout"], "blood": blood["stdout"]})
    check("upstream and blood final normalized SQL rows exactly match", upstream["final_normalized"] == blood["final_normalized"], {"upstream": upstream["final_normalized"], "blood": blood["final_normalized"]})
    check("mock server errors empty", not ErrorFinishHandler.errors, ErrorFinishHandler.errors)

    artifact = {
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "comparisons": comparisons,
        "passed": sum(1 for item in comparisons if item["pass"]),
        "total": len(comparisons),
        "upstream": {key: upstream[key] for key in ("unfinished_rows", "final_normalized", "stdout")},
        "blood": {key: blood[key] for key in ("unfinished_rows", "final_normalized", "stdout")},
    }
    out = pathlib.Path("docs/ux/session-sqlite-error-finish-settlement-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    failed = [item for item in comparisons if not item["pass"]]
    print(json.dumps({"passed": not failed, "failed": failed, "artifact": str(out)}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
