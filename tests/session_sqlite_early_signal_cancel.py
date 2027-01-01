#!/usr/bin/env python3
"""Paired physical proof for signal cancellation before the first streamed chunk."""
import hashlib
import json
import pathlib
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import session_sqlite_error_finish_settlement as refusal
import tui_agent_subprocess as base
from session_sqlite_live_lifecycle import normalized_rows, raw_rows


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class EarlyCancelHandler(BaseHTTPRequestHandler):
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
            # Headers are available immediately, but the first SSE body byte is
            # deliberately held long enough that a prompt signal must cancel a
            # blocked response-body read rather than merely race a completed stream.
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("cache-control", "no-cache")
            self.end_headers()
            self.wfile.flush()
            time.sleep(3.0)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except Exception as exc:
            type(self).errors.append(repr(exc))


def empty_assistant_state(rows):
    assistant_rows = 0
    saw_empty = False
    for role, parts, *_rest in rows:
        if role != "assistant":
            continue
        assistant_rows += 1
        if json.loads(parts) == []:
            saw_empty = True
    return assistant_rows == 1 and saw_empty


def early_cancel_settled(rows):
    assistant_rows = 0
    saw_exact_cancel_finish = False
    saw_streamed_content = False
    for role, parts, *_rest in rows:
        if role != "assistant":
            continue
        assistant_rows += 1
        parsed = json.loads(parts)
        if len(parsed) == 1:
            part = parsed[0]
            data = part.get("data", {})
            saw_exact_cancel_finish = part.get("type") == "finish" and data.get("reason") == "canceled" and data.get("message") == "User canceled request"
        for part in parsed:
            if part.get("type") in {"text", "tool_call"}:
                saw_streamed_content = True
    return assistant_rows == 1 and saw_exact_cancel_finish and not saw_streamed_content


def observe(binary, root, port, sig, payload_start):
    started = time.monotonic()
    proc, project, data = refusal.launch_side(binary, root, port)
    db = data / "crush.db"
    assistant_ok = False
    request_ok = False
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        try:
            if empty_assistant_state(raw_rows(db)):
                assistant_ok = True
        except Exception:
            pass
        request_ok = sum(1 for payload in EarlyCancelHandler.chat_payloads[payload_start:] if payload.get("tools")) == 1
        if assistant_ok and request_ok:
            break
        time.sleep(0.02)
    # Stay far inside the server's three-second pre-first-byte delay while
    # giving upstream's asynchronous database writer time to publish the row.
    time.sleep(0.15)
    signal_started = time.monotonic()
    if assistant_ok and request_ok:
        proc.send_signal(sig)
    try:
        stdout, stderr = proc.communicate(timeout=2.5)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
    cancel_latency = time.monotonic() - signal_started
    elapsed = time.monotonic() - started
    rows = raw_rows(db)
    return {
        "proc": proc,
        "stdout": stdout,
        "stderr": stderr,
        "assistant_ok": assistant_ok,
        "request_ok": request_ok,
        "cancel_latency": cancel_latency,
        "elapsed": elapsed,
        "final_rows": rows,
        "final_normalized": normalized_rows(db, project),
        "session_usage": refusal.session_usage(db),
        "cancel_file_leftovers": len(list(data.glob("run-signal-cancel-*"))),
    }


def main():
    if len(sys.argv) != 3:
        print("usage: session_sqlite_early_signal_cancel.py UPSTREAM_BIN BLOOD_BIN", file=sys.stderr)
        return 2
    upstream_bin, blood_bin = sys.argv[1:3]
    EarlyCancelHandler.errors = []
    EarlyCancelHandler.chat_payloads = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), EarlyCancelHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-early-signal-cancel-proof-"))
    cases = [
        ("sigint", signal.SIGINT, 130),
        ("sigterm", signal.SIGTERM, 143),
        ("sighup", signal.SIGHUP, 129),
    ]
    results = {}
    for key, sig, _status in cases:
        payload_start = len(EarlyCancelHandler.chat_payloads)
        results[key] = {
            "upstream": observe(upstream_bin, root / key / "upstream", server.server_port, sig, payload_start),
        }
        payload_start = len(EarlyCancelHandler.chat_payloads)
        results[key]["blood"] = observe(blood_bin, root / key / "blood", server.server_port, sig, payload_start)
    server.shutdown()
    server.server_close()

    comparisons = []
    def check(name, ok, detail=None):
        comparisons.append({"name": name, "pass": bool(ok), "detail": detail})

    for key, _sig, expected_status in cases:
        upstream = results[key]["upstream"]
        blood = results[key]["blood"]
        for side, item in (("upstream", upstream), ("blood", blood)):
            check(f"{key} {side} empty prepare-step assistant row visible", item["assistant_ok"])
            check(f"{key} {side} provider request reached server before signal", item["request_ok"])
            check(f"{key} {side} exits with 128 plus signal", item["proc"].returncode == expected_status, item["proc"].returncode)
            check(f"{key} {side} cancellation settles assistant row without streamed content", early_cancel_settled(item["final_rows"]))
            check(f"{key} {side} stdout is final newline", item["stdout"] == "\n", repr(item["stdout"]))
            check(f"{key} {side} stderr empty", not item["stderr"], item["stderr"][-500:])
            usage_rows = item["session_usage"]
            usage_exact = len(usage_rows) == 1 and (usage_rows[0][0], usage_rows[0][1]) == (0, 0)
            check(f"{key} {side} canceled attempt contributes zero usage", usage_exact, usage_rows)
            check(f"{key} {side} blocked body read cancels promptly", item["cancel_latency"] < 1.0, item["cancel_latency"])
            check(f"{key} {side} process exits before delayed first chunk", item["elapsed"] < 2.5, item["elapsed"])
            check(f"{key} {side} internal cancel file is cleaned up", item["cancel_file_leftovers"] == 0, item["cancel_file_leftovers"])
        check(f"{key} upstream and blood final normalized SQL rows exactly match", upstream["final_normalized"] == blood["final_normalized"], {"upstream": upstream["final_normalized"], "blood": blood["final_normalized"]})
    check("mock server errors empty", not EarlyCancelHandler.errors, EarlyCancelHandler.errors)

    artifact = {
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "comparisons": comparisons,
        "passed": sum(1 for item in comparisons if item["pass"]),
        "total": len(comparisons),
        "cases": {
            key: {
                side: {field: results[key][side][field] for field in ("stdout", "cancel_latency", "elapsed", "session_usage", "cancel_file_leftovers", "final_normalized")}
                for side in ("upstream", "blood")
            }
            for key, _sig, _status in cases
        },
        "scope": "Paired non-interactive loopback proof. The mock provider returns response headers immediately but withholds the first SSE body byte for three seconds. The harness waits for upstream's PrepareStep empty assistant row and the provider request, sends SIGINT/SIGTERM/SIGHUP, and verifies prompt cancellation of the blocked body read, durable canceled settlement without streamed content, exact stdout/stderr, zero usage, 128+signal statuses, and exact final normalized SQL rows.",
        "known_gaps": [
            "cancellation while response headers or connection establishment are still blocked, cancellation after completed input but before execution, signal delivery races in the first asynchronous output milliseconds, second-signal/forced-quit behavior, interactive Escape before the first chunk, crash/power-loss repair, and pixel parity remain open",
        ],
    }
    out = pathlib.Path("docs/ux/session-sqlite-early-signal-cancel-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    failed = [item for item in comparisons if not item["pass"]]
    print(json.dumps({"passed": not failed, "failed": failed, "artifact": str(out)}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
