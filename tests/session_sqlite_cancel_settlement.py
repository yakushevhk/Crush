#!/usr/bin/env python3
"""Paired physical proof for cancellation settlement of live streamed SQL rows."""
import hashlib
import json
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
import tui_agent_subprocess as base
from session_sqlite_live_lifecycle import normalized_rows, raw_rows


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class CancelSettlementHandler(BaseHTTPRequestHandler):
    errors = []
    chat_payloads = []

    def log_message(self, *args):
        pass

    def user_text(self, payload):
        for message in reversed(payload.get("messages", [])):
            if message.get("role") == "user":
                content = message.get("content", "")
                if isinstance(content, str):
                    return content.strip()
                return "".join(part.get("text", "") for part in content if isinstance(part, dict)).strip()
        return ""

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
            first = {"id": "cancelstream_0", "type": "function", "index": 0, "function": {"name": "view", "arguments": ""}}
            self.wfile.write(base.sse_chunk({"tool_calls": [first]}).encode())
            self.wfile.flush()
            piece = {"index": 0, "function": {"arguments": "{\"file_path\":\"a.t"}}
            self.wfile.write(base.sse_chunk({"tool_calls": [piece]}).encode())
            self.wfile.flush()
            base.watch_peer_close(self.connection, 10.0, self)
        except Exception as exc:
            type(self).errors.append(repr(exc))


def launch_side(binary, side, project, root):
    data = root / f"data-cancel-sql-{side}"
    data.mkdir()
    session, pid = bp.launch(binary, side, project, data, 100, 30, f"cancelsql{side}", global_data=root / f"global-cancel-sql-{side}")
    return session, pid, data


def assistant_rows(rows):
    return [json.loads(parts) for role, parts, *_rest in rows if role == "assistant"]


def partial_streamed_state(rows):
    for parsed in assistant_rows(rows):
        if any(part.get("type") == "finish" for part in parsed):
            continue
        text = "".join(part.get("data", {}).get("text", "") for part in parsed if part.get("type") == "text")
        tool = next((part.get("data", {}) for part in parsed if part.get("type") == "tool_call" and part.get("data", {}).get("id") == "cancelstream_0"), None)
        if text == "he" and tool and tool.get("input") == "" and tool.get("finished") is False:
            return True
    return False


def cancelled_state(rows):
    saw_cancel_finish = False
    saw_finished_call = False
    saw_cancel_result = False
    for role, parts, *_rest in rows:
        parsed = json.loads(parts)
        if role == "assistant":
            for part in parsed:
                data = part.get("data", {})
                if part.get("type") == "finish" and data.get("reason") == "canceled":
                    saw_cancel_finish = True
                if part.get("type") == "tool_call" and data.get("id") == "cancelstream_0" and data.get("finished") is True:
                    saw_finished_call = True
        elif role == "tool":
            for part in parsed:
                data = part.get("data", {})
                if part.get("type") == "tool_result" and data.get("tool_call_id") == "cancelstream_0" and data.get("is_error") is True and data.get("outcome") == "cancelled":
                    saw_cancel_result = True
    return saw_cancel_finish and saw_finished_call and saw_cancel_result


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
        time.sleep(0.035)
    return last, False


def observe(binary, side, project, root):
    session, pid, data = launch_side(binary, side, project, root)
    db = data / "crush.db"
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.type_prompt(session, "cancelsql")
        partial_rows, partial_ok = wait_for(db, partial_streamed_state, timeout=4.0)
        bp.send(session, "Escape")
        time.sleep(0.12)
        bp.send(session, "Escape")
        cancel_rows, cancel_ok = wait_for(db, cancelled_state, timeout=5.0)
        time.sleep(0.25)
        final_rows = raw_rows(db)
        final_normalized = normalized_rows(db, project)
        capture = bp.capture(session)
        return {
            "partial_rows": partial_rows,
            "partial_ok": partial_ok,
            "cancel_rows": cancel_rows,
            "cancel_ok": cancel_ok,
            "final_rows": final_rows,
            "final_normalized": final_normalized,
            "capture": capture,
        }
    finally:
        bp.kill(session)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_cancel_settlement.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-cancel-sql-proof-"))
    CancelSettlementHandler.errors = []
    CancelSettlementHandler.chat_payloads = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), CancelSettlementHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    project = bp.make_project(root, server.server_port)
    (project / "a.txt").write_text("alpha\nbeta\ngamma\n")
    upstream = observe(upstream_bin, "upstream", project, root)
    blood = observe(blood_bin, "blood", project, root)
    server.shutdown()
    server.server_close()
    thread.join(3)

    comparisons = []
    def check(name, ok, detail=None):
        comparisons.append({"name": name, "pass": bool(ok), "detail": detail})

    for side in ("upstream", "blood"):
        item = upstream if side == "upstream" else blood
        check(f"{side} partial streamed text/input state persisted before cancellation", item["partial_ok"])
        check(f"{side} cancellation settles unfinished streamed call in SQL", item["cancel_ok"])
        check(f"{side} final SQL contains cancellation finish", any(part.get("type") == "finish" and part.get("data", {}).get("reason") == "canceled" for row in item["final_normalized"] for part in row["parts"] if row["role"] == "assistant"))
    check("upstream and blood final normalized SQL rows exactly match", upstream["final_normalized"] == blood["final_normalized"], {"upstream": upstream["final_normalized"], "blood": blood["final_normalized"]})
    check("mock server errors empty", not CancelSettlementHandler.errors, CancelSettlementHandler.errors)

    artifact = {
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "comparisons": comparisons,
        "passed": sum(1 for item in comparisons if item["pass"]),
        "total": len(comparisons),
        "upstream": {key: upstream[key] for key in ("partial_rows", "cancel_rows", "final_normalized", "capture")},
        "blood": {key: blood[key] for key in ("partial_rows", "cancel_rows", "final_normalized", "capture")},
    }
    out = pathlib.Path("docs/ux/session-sqlite-cancel-settlement-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    failed = [item for item in comparisons if not item["pass"]]
    print(json.dumps({"passed": not failed, "failed": failed, "artifact": str(out)}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
