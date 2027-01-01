#!/usr/bin/env python3
"""Paired physical proof for Anthropic retry reset of streamed SQL state."""
import hashlib
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_anthropic_tool_wire as cw
from session_sqlite_live_lifecycle import normalize_timing_metadata, normalized_rows, raw_rows


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def reset_partial_stream():
    return b"".join([
        cw.message_start(),
        cw.event({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        cw.event({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "he"}}),
        cw.event({"type": "content_block_stop", "index": 0}),
        cw.event({"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "resetcall_0", "name": "view", "input": {}}}),
        cw.event({"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{\"file_path\":\"a.t"}}),
    ])


def retry_text_stream():
    return b"".join([
        cw.message_start(),
        cw.event({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        cw.event({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hello"}}),
        cw.event({"type": "content_block_stop", "index": 0}),
        cw.event({"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}}),
        cw.event({"type": "message_stop"}),
    ])


class ResetHandler(BaseHTTPRequestHandler):
    payloads = []
    errors = []
    tool_requests = 0
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
            with type(self).lock:
                type(self).payloads.append(payload)
                if payload.get("tools"):
                    type(self).tool_requests += 1
                    index = type(self).tool_requests
                else:
                    index = 0
            if index == 1:
                # Deliberately hold the incomplete first stream open long enough
                # for the test to observe partial text/input state in crush.db,
                # then close without message_delta/message_stop. Both clients
                # must reset that streamed state before the retry backoff.
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("cache-control", "no-cache")
                self.end_headers()
                self.wfile.write(reset_partial_stream())
                self.wfile.flush()
                time.sleep(0.9)
                return
            raw = retry_text_stream()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except Exception as exc:
            type(self).errors.append(repr(exc))
            try:
                self.send_response(500)
                self.end_headers()
            except Exception:
                pass


def make_project(root, port):
    project = bp.make_project(root, port)
    cfg = json.loads((project / "crush.json").read_text())
    cfg["providers"]["local"]["type"] = "anthropic"
    cfg["providers"]["local"]["base_url"] = f"http://127.0.0.1:{port}"
    (project / "crush.json").write_text(json.dumps(cfg))
    (project / "a.txt").write_text("alpha\nbeta\ngamma\n")
    return project


def launch_side(binary, side_root, port):
    side_root.mkdir(parents=True)
    project = make_project(side_root, port)
    data = side_root / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    command = [binary, "--cwd", str(project), "--data-dir", str(data), "--yolo", "run", "-q", "x"]
    proc = subprocess.Popen(command, cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL)
    return proc, project, data


def assistant_parts(rows):
    return [json.loads(parts) for role, parts, *_rest in rows if role == "assistant"]


def partial_streamed_state(rows):
    for parsed in assistant_parts(rows):
        if any(part.get("type") == "finish" for part in parsed):
            continue
        text = "".join(part.get("data", {}).get("text", "") for part in parsed if part.get("type") == "text")
        tool = next((part.get("data", {}) for part in parsed if part.get("type") == "tool_call" and part.get("data", {}).get("id") == "resetcall_0"), None)
        if text == "he" and tool and tool.get("name") == "view" and tool.get("input") == "" and tool.get("finished") is False:
            return True
    return False


def reset_empty_state(rows):
    return any(parsed == [] for parsed in assistant_parts(rows))


def wait_for(db, predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    last = []
    while time.monotonic() < deadline:
        try:
            last = raw_rows(db)
            if predicate(last):
                return last, True
        except sqlite3.Error:
            pass
        time.sleep(0.03)
    return last, False


def observe(binary, root, port):
    with ResetHandler.lock:
        ResetHandler.tool_requests = 0
    proc, project, data = launch_side(binary, root, port)
    db = data / "crush.db"
    partial_rows, partial_ok = wait_for(db, partial_streamed_state, timeout=1.8)
    reset_rows, reset_ok = wait_for(db, reset_empty_state, timeout=4.0)
    with ResetHandler.lock:
        requests_at_reset = ResetHandler.tool_requests
    stdout, stderr = proc.communicate(timeout=14)
    final_normalized = normalized_rows(db, project)
    return {
        "proc": proc,
        "stdout": stdout,
        "stderr": stderr,
        "partial_ok": partial_ok,
        "reset_ok": reset_ok,
        "requests_at_reset": requests_at_reset,
        "partial_rows": partial_rows,
        "reset_rows": reset_rows,
        "final_normalized": final_normalized,
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_stream_reset.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-session-stream-reset-"))
    ResetHandler.payloads = []
    ResetHandler.errors = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), ResetHandler)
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

    for side_name, side in (("upstream", upstream), ("blood", blood)):
        check(f"{side_name} exits successfully", side["proc"].returncode == 0, {"code": side["proc"].returncode, "stderr": side["stderr"][-500:]})
        check(f"{side_name} partial streamed text/input state persisted before reset", side["partial_ok"])
        check(f"{side_name} retry reset restores empty live assistant parts", side["reset_ok"])
        check(f"{side_name} reset observed before retry request", side["requests_at_reset"] == 1, side["requests_at_reset"])
    check("upstream and blood final SQL rows exactly match", upstream["final_normalized"] == blood["final_normalized"], {"upstream": upstream["final_normalized"], "blood": blood["final_normalized"]})
    check("mock server errors empty", not ResetHandler.errors, ResetHandler.errors)

    artifact = {
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "comparisons": comparisons,
        "passed": sum(1 for item in comparisons if item["pass"]),
        "total": len(comparisons),
        "upstream": {key: upstream[key] for key in ("partial_rows", "reset_rows", "final_normalized")},
        "blood": {key: blood[key] for key in ("partial_rows", "reset_rows", "final_normalized")},
    }
    out = pathlib.Path("docs/ux/session-sqlite-stream-reset-proof-2027-01-01.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    failed = [item for item in comparisons if not item["pass"]]
    print(json.dumps({"passed": not failed, "failed": failed, "artifact": str(out)}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
