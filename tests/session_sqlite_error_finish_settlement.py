#!/usr/bin/env python3
"""Paired physical proof for provider-error finish settlement of streamed SQL rows."""
import hashlib
import json
import os
import pathlib
import subprocess
import sqlite3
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
    finish_name = "insufficient_system_resource"
    refusal_success_attempts = 0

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
            retry_success = type(self).finish_name in {"content_filter_then_success", "content_filter_then_divergent"}
            if retry_success:
                type(self).refusal_success_attempts += 1
            second_refusal_retry = retry_success and type(self).refusal_success_attempts % 2 == 0
            self.wfile.write(base.sse_chunk({"role": "assistant"}).encode())
            self.wfile.flush()
            if second_refusal_retry:
                if type(self).finish_name == "content_filter_then_divergent":
                    self.wfile.write(base.sse_chunk({"content": "x"}).encode())
                    self.wfile.flush()
                    self.wfile.write(base.sse_chunk({"content": "y"}).encode())
                    self.wfile.flush()
                else:
                    self.wfile.write(base.sse_chunk({"content": "he"}).encode())
                    self.wfile.flush()
                    self.wfile.write(base.sse_chunk({"content": "llo"}).encode())
                    self.wfile.flush()
                self.wfile.write(base.sse_chunk({}, "stop", usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}).encode())
                self.wfile.flush()
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            self.wfile.write(base.sse_chunk({"content": "he"}).encode())
            self.wfile.flush()
            first = {"id": "errorfinish_0", "type": "function", "index": 0, "function": {"name": "view", "arguments": ""}}
            self.wfile.write(base.sse_chunk({"tool_calls": [first]}).encode())
            self.wfile.flush()
            piece = {"index": 0, "function": {"arguments": "{\"file_path\":\"a.t"}}
            self.wfile.write(base.sse_chunk({"tool_calls": [piece]}).encode())
            self.wfile.flush()
            time.sleep(0.65)
            first_finish = "content_filter" if retry_success else type(self).finish_name
            self.wfile.write(base.sse_chunk({}, first_finish, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}).encode())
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


def abnormal_settled_state(rows, finish_reason, result_text):
    saw_error_finish = False
    saw_finished_call = False
    saw_abandoned_result = False
    for role, parts, *_rest in rows:
        parsed = json.loads(parts)
        if role == "assistant":
            for part in parsed:
                data = part.get("data", {})
                if part.get("type") == "finish" and data.get("reason") == finish_reason:
                    saw_error_finish = True
                if part.get("type") == "tool_call" and data.get("id") == "errorfinish_0" and data.get("finished") is True:
                    saw_finished_call = True
        elif role == "tool":
            for part in parsed:
                data = part.get("data", {})
                if part.get("type") == "tool_result" and data.get("tool_call_id") == "errorfinish_0" and data.get("is_error") is True and data.get("content", "") == result_text:
                    saw_abandoned_result = True
    return saw_error_finish and saw_finished_call and saw_abandoned_result


def successful_retry_state(rows, expected_text):
    assistant_rows = 0
    tool_rows = 0
    saw_hello = False
    saw_stop_finish = False
    saw_streamed_tool_call = False
    for role, parts, *_rest in rows:
        parsed = json.loads(parts)
        if role == "assistant":
            assistant_rows += 1
            text = "".join(part.get("data", {}).get("text", "") for part in parsed if part.get("type") == "text")
            if text == expected_text:
                saw_hello = True
            for part in parsed:
                data = part.get("data", {})
                if part.get("type") == "finish" and data.get("reason") in {"stop", "end_turn"}:
                    saw_stop_finish = True
                if part.get("type") == "tool_call" and data.get("id") == "errorfinish_0":
                    saw_streamed_tool_call = True
        elif role == "tool":
            tool_rows += 1
    return assistant_rows == 1 and tool_rows == 0 and saw_hello and saw_stop_finish and not saw_streamed_tool_call


def reset_streamed_state(rows):
    assistant_rows = 0
    saw_empty_reset = False
    for role, parts, *_rest in rows:
        if role != "assistant":
            continue
        assistant_rows += 1
        if json.loads(parts) == []:
            saw_empty_reset = True
    return assistant_rows == 1 and saw_empty_reset


def session_usage(db):
    con = sqlite3.connect(db)
    try:
        return con.execute("select prompt_tokens,completion_tokens,cost from sessions order by rowid").fetchall()
    finally:
        con.close()


def observe(binary, root, port, expect_refusal_retry=False):
    if ErrorFinishHandler.finish_name in {"content_filter_then_success", "content_filter_then_divergent"}:
        ErrorFinishHandler.refusal_success_attempts = 0
    payload_start = len(ErrorFinishHandler.chat_payloads)
    started = time.monotonic()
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
    reset_ok = False
    if expect_refusal_retry and unfinished_ok:
        reset_deadline = time.monotonic() + 3.0
        while time.monotonic() < reset_deadline:
            try:
                if reset_streamed_state(raw_rows(db)):
                    reset_ok = True
                    break
            except Exception:
                pass
            time.sleep(0.03)
    stdout, stderr = proc.communicate(timeout=12)
    elapsed = time.monotonic() - started
    final_rows = raw_rows(db)
    final_normalized = normalized_rows(db, project)
    tool_requests = sum(1 for payload in ErrorFinishHandler.chat_payloads[payload_start:] if payload.get("tools"))
    return {
        "proc": proc,
        "stdout": stdout,
        "stderr": stderr,
        "elapsed": elapsed,
        "tool_requests": tool_requests,
        "unfinished_rows": unfinished_rows,
        "unfinished_ok": unfinished_ok,
        "reset_ok": reset_ok,
        "final_rows": final_rows,
        "session_usage": session_usage(db),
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
    cases = [
        ("provider-error", "insufficient_system_resource", "error", "the turn ended before the model finished writing this tool call, so the call was never run; retry the call if the result is still needed"),
        ("unknown-finish", "error", "unknown", "the turn ended before the model finished writing this tool call, so the call was never run; retry the call if the result is still needed"),
        ("length-finish", "length", "max_tokens", "the model ran out of output tokens before it finished writing this tool call, so the call was never run; retry with smaller arguments, splitting the work across several calls if that helps"),
        ("content-filter", "content_filter", "content_filter", "the provider\'s safety classifier stopped this response before the tool call was finished, so the call was never run; rephrase the request or try a different model"),
        ("refusal-success", "content_filter_then_success", "", ""),
        ("refusal-divergent", "content_filter_then_divergent", "", ""),
    ]
    results = {}
    for key, raw_finish, _sql_finish, _result_text in cases:
        ErrorFinishHandler.finish_name = raw_finish
        results[key] = {
            "upstream": observe(upstream_bin, root / key / "upstream", server.server_port, key in {"content-filter", "refusal-success", "refusal-divergent"}),
            "blood": observe(blood_bin, root / key / "blood", server.server_port, key in {"content-filter", "refusal-success", "refusal-divergent"}),
        }
    server.shutdown()
    server.server_close()
    thread.join(3)

    comparisons = []
    def check(name, ok, detail=None):
        comparisons.append({"name": name, "pass": bool(ok), "detail": detail})

    for key, _raw_finish, sql_finish, result_text in cases:
        upstream = results[key]["upstream"]
        blood = results[key]["blood"]
        for side, item in (("upstream", upstream), ("blood", blood)):
            check(f"{key} {side} unfinished streamed input state persisted before abnormal finish", item["unfinished_ok"])
            if key in {"refusal-success", "refusal-divergent"}:
                expected_text = "xy" if key == "refusal-divergent" else "hello"
                check(f"{key} {side} final SQL has successful retried response", successful_retry_state(item["final_rows"], expected_text))
            else:
                check(f"{key} {side} final SQL has abnormal-finish settlement", abnormal_settled_state(item["final_rows"], sql_finish, result_text))
            if key == "content-filter":
                check(f"{key} {side} stderr has refusal failure", bool(item["stderr"]), item["stderr"][-500:])
            else:
                check(f"{key} {side} stderr empty", not item["stderr"], item["stderr"][-500:])
        expected_tool_requests = 2 if key in {"content-filter", "refusal-success", "refusal-divergent"} else 1
        for side, item in (("upstream", upstream), ("blood", blood)):
            check(f"{key} {side} tool request count matches retry lifecycle", item["tool_requests"] == expected_tool_requests, item["tool_requests"])
            expected_usage = (0, 0) if key == "content-filter" else (4, 5)
            usage_rows = item["session_usage"]
            usage_exact = len(usage_rows) == 1 and (usage_rows[0][0], usage_rows[0][1]) == expected_usage
            check(f"{key} {side} session usage matches finish lifecycle", usage_exact, usage_rows)
            if key in {"content-filter", "refusal-success", "refusal-divergent"}:
                check(f"{key} {side} retry reset persisted as empty SQL parts", item["reset_ok"])
                check(f"{key} {side} refusal retry waits for backoff", item["elapsed"] >= 4.5, item["elapsed"])
        check(f"{key} upstream and blood exit statuses match", upstream["proc"].returncode == blood["proc"].returncode, {"upstream": upstream["proc"].returncode, "blood": blood["proc"].returncode})
        check(f"{key} upstream and blood stdout match", upstream["stdout"] == blood["stdout"], {"upstream": upstream["stdout"], "blood": blood["stdout"]})
        if key == "content-filter":
            check(f"{key} upstream and blood stderr match", upstream["stderr"] == blood["stderr"], {"upstream": upstream["stderr"], "blood": blood["stderr"]})
        check(f"{key} upstream and blood final normalized SQL rows exactly match", upstream["final_normalized"] == blood["final_normalized"], {"upstream": upstream["final_normalized"], "blood": blood["final_normalized"]})
    check("mock server errors empty", not ErrorFinishHandler.errors, ErrorFinishHandler.errors)

    artifact = {
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "comparisons": comparisons,
        "passed": sum(1 for item in comparisons if item["pass"]),
        "total": len(comparisons),
        "cases": {
            key: {
                side: {field: results[key][side][field] for field in ("unfinished_rows", "final_normalized", "stdout", "elapsed", "tool_requests", "session_usage")}
                for side in ("upstream", "blood")
            }
            for key, _raw, _finish, _text in cases
        },
    }
    out = pathlib.Path("docs/ux/session-sqlite-error-finish-settlement-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    failed = [item for item in comparisons if not item["pass"]]
    print(json.dumps({"passed": not failed, "failed": failed, "artifact": str(out)}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
