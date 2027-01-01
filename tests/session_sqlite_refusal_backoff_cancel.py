#!/usr/bin/env python3
"""Paired physical proof for SIGINT/SIGTERM/SIGHUP cancellation during content-filter refusal backoff."""
import hashlib
import json
import pathlib
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import session_sqlite_error_finish_settlement as refusal
from session_sqlite_live_lifecycle import normalized_rows, raw_rows


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def backoff_cancel_settled(rows):
    assistant_rows = 0
    saw_exact_cancel_finish = False
    saw_content_or_tool = False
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
                saw_content_or_tool = True
    return assistant_rows == 1 and saw_exact_cancel_finish and not saw_content_or_tool


def observe(binary, root, port, sig):
    if refusal.ErrorFinishHandler.finish_name == "content_filter":
        refusal.ErrorFinishHandler.refusal_success_attempts = 0
    payload_start = len(refusal.ErrorFinishHandler.chat_payloads)
    started = time.monotonic()
    proc, project, data = refusal.launch_side(binary, root, port)
    db = data / "crush.db"
    input_ok = False
    input_deadline = time.monotonic() + 2.0
    while time.monotonic() < input_deadline:
        try:
            if refusal.unfinished_input_state(raw_rows(db)):
                input_ok = True
                break
        except Exception:
            pass
        time.sleep(0.02)
    reset_ok = False
    reset_deadline = time.monotonic() + 4.0
    while input_ok and time.monotonic() < reset_deadline:
        try:
            if refusal.reset_streamed_state(raw_rows(db)):
                reset_ok = True
                break
        except Exception:
            pass
        time.sleep(0.02)
    # Let upstream's asynchronous answer printer observe the pre-reset partial
    # text, while remaining well inside the five-second refusal backoff.
    time.sleep(0.15)
    signal_started = time.monotonic()
    if reset_ok:
        proc.send_signal(sig)
    try:
        stdout, stderr = proc.communicate(timeout=4)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
    cancel_latency = time.monotonic() - signal_started
    elapsed = time.monotonic() - started
    rows = raw_rows(db)
    tool_requests = sum(1 for payload in refusal.ErrorFinishHandler.chat_payloads[payload_start:] if payload.get("tools"))
    return {
        "proc": proc,
        "stdout": stdout,
        "stderr": stderr,
        "input_ok": input_ok,
        "reset_ok": reset_ok,
        "cancel_latency": cancel_latency,
        "elapsed": elapsed,
        "tool_requests": tool_requests,
        "final_rows": rows,
        "final_normalized": normalized_rows(db, project),
        "session_usage": refusal.session_usage(db),
        "cancel_file_leftovers": len(list(data.glob("run-signal-cancel-*"))),
    }


def main():
    if len(sys.argv) != 3:
        print("usage: session_sqlite_refusal_backoff_cancel.py UPSTREAM_BIN BLOOD_BIN", file=sys.stderr)
        return 2
    upstream_bin, blood_bin = sys.argv[1:3]
    refusal.ErrorFinishHandler.errors = []
    refusal.ErrorFinishHandler.chat_payloads = []
    refusal.ErrorFinishHandler.finish_name = "content_filter"
    server = ThreadingHTTPServer(("127.0.0.1", 0), refusal.ErrorFinishHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-refusal-backoff-cancel-proof-"))
    cases = [
        ("sigint", signal.SIGINT, 130),
        ("sigterm", signal.SIGTERM, 143),
        ("sighup", signal.SIGHUP, 129),
    ]
    results = {}
    for key, sig, _status in cases:
        results[key] = {
            "upstream": observe(upstream_bin, root / key / "upstream", server.server_port, sig),
            "blood": observe(blood_bin, root / key / "blood", server.server_port, sig),
        }
    server.shutdown()
    server.server_close()

    comparisons = []
    def check(name, ok, detail=None):
        comparisons.append({"name": name, "pass": bool(ok), "detail": detail})

    for key, _sig, expected_status in cases:
        upstream = results[key]["upstream"]
        blood = results[key]["blood"]
        for side, item in (("upstream", upstream), ("blood", blood)):
            check(f"{key} {side} unfinished input visible before refusal finish", item["input_ok"])
            check(f"{key} {side} refusal reset visible before signal", item["reset_ok"])
            check(f"{key} {side} exits with 128 plus signal", item["proc"].returncode == expected_status, item["proc"].returncode)
            check(f"{key} {side} cancellation settles empty reset row", backoff_cancel_settled(item["final_rows"]))
            check(f"{key} {side} stdout is partial text plus newline", item["stdout"] == "he\n", repr(item["stdout"]))
            check(f"{key} {side} stderr empty", not item["stderr"], item["stderr"][-500:])
            check(f"{key} {side} sends no retry request", item["tool_requests"] == 1, item["tool_requests"])
            usage_rows = item["session_usage"]
            usage_exact = len(usage_rows) == 1 and (usage_rows[0][0], usage_rows[0][1]) == (0, 0)
            check(f"{key} {side} canceled refusal contributes zero usage", usage_exact, usage_rows)
            check(f"{key} {side} cancellation is prompt", item["cancel_latency"] < 1.0, item["cancel_latency"])
            check(f"{key} {side} internal cancel file is cleaned up", item["cancel_file_leftovers"] == 0, item["cancel_file_leftovers"])
        check(f"{key} upstream and blood final normalized SQL rows exactly match", upstream["final_normalized"] == blood["final_normalized"], {"upstream": upstream["final_normalized"], "blood": blood["final_normalized"]})
    check("mock server errors empty", not refusal.ErrorFinishHandler.errors, refusal.ErrorFinishHandler.errors)

    artifact = {
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "comparisons": comparisons,
        "passed": sum(1 for item in comparisons if item["pass"]),
        "total": len(comparisons),
        "cases": {
            key: {
                side: {field: results[key][side][field] for field in ("stdout", "cancel_latency", "elapsed", "tool_requests", "session_usage", "cancel_file_leftovers", "final_normalized")}
                for side in ("upstream", "blood")
            }
            for key, _sig, _status in cases
        },
        "scope": "Paired non-interactive loopback proof. The first response streams partial text and an unfinished tool input, finishes content_filter, both implementations reset the same assistant row to empty parts before upstream's one retry, and the harness sends SIGINT/SIGTERM/SIGHUP during the five-second backoff. It verifies durable cancellation settlement, 128+signal process statuses, exact stdout/stderr, zero usage, no retry request, prompt cancellation, and final normalized SQL rows.",
        "known_gaps": [
            "cancellation after completed input but before execution, cancellation while response headers or connection establishment are still blocked, signal delivery races in the first asynchronous output milliseconds, second-signal/forced-quit behavior, interactive Escape during refusal backoff, crash/power-loss repair, and pixel parity remain open",
        ],
    }
    out = pathlib.Path("docs/ux/session-sqlite-refusal-backoff-cancel-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    failed = [item for item in comparisons if not item["pass"]]
    print(json.dumps({"passed": not failed, "failed": failed, "artifact": str(out)}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
