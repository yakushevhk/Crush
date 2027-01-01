#!/usr/bin/env python3
"""Paired physical proof for live mid-run SQLite message lifecycle."""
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
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_file_tool_wire as ft
import tui_agent_subprocess as base
from session_sqlite_parity import normalize_parts


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class LiveTimingHandler(ft.FileToolHandler):
    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        type(self).chat_payloads.append(payload)
        messages = payload.get("messages", [])
        tool_count = sum(1 for message in messages if message.get("role") == "tool")
        if tool_count == 0:
            # Keep PrepareStep visible long enough for the test to observe the
            # empty row that upstream creates before the provider request.
            time.sleep(0.7)
        chain = [(type(self).tool_name, type(self).tool_args)]
        if tool_count < len(chain):
            tool_name, tool_args = chain[tool_count]
            self.send_headers()
            self.write(base.sse_chunk({"role": "assistant"}))
            encoded = json.dumps(tool_args, separators=(",", ":")).replace("{port}", str(self.server.server_port))
            self.write(base.sse_chunk({"tool_calls": [{"id": f"filecall_{tool_count}", "type": "function", "index": 0, "function": {"name": tool_name, "arguments": ""}}]}))
            self.write(base.sse_chunk({"tool_calls": [{"index": 0, "function": {"arguments": encoded}}]}))
            self.write(base.sse_chunk({}, "tool_calls"))
            self.write("data: [DONE]\n\n")
            return
        body = self.finish_payload("done").encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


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
    command = [binary, "--cwd", str(project), "--data-dir", str(data), "--yolo", "run", "-q", "x"]
    proc = subprocess.Popen(command, cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL)
    return proc, project, data


def raw_rows(db):
    con = sqlite3.connect(db)
    try:
        return con.execute("select role,parts,model,model_name,provider,is_summary_message,finished_at from messages order by rowid").fetchall()
    finally:
        con.close()


def normalize_timing_metadata(value):
    if isinstance(value, dict):
        return {key: ("<TIME_MS>" if key in {"start_time", "end_time"} and isinstance(item, (int, float)) else normalize_timing_metadata(item)) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_timing_metadata(item) for item in value]
    return value


def normalized_rows(db, project):
    out = []
    for role, parts, model, model_name, provider, is_summary, finished_at in raw_rows(db):
        normalized = normalize_parts(parts, project)
        for part in normalized:
            data = part.get("data", {})
            if isinstance(data.get("metadata"), dict):
                data["metadata"] = normalize_timing_metadata(data["metadata"])
        out.append({
            "role": role,
            "parts": normalized,
            "model": model,
            "model_name": model_name,
            "provider": provider,
            "is_summary_message": is_summary,
            "finished_at": "<TIME>" if finished_at is not None else None,
        })
    return out


def wait_for(db, predicate, timeout=8.0):
    deadline = time.monotonic() + timeout
    last = []
    while time.monotonic() < deadline:
        try:
            last = raw_rows(db)
            if predicate(last):
                return last
        except sqlite3.Error:
            pass
        time.sleep(0.04)
    return last


def empty_assistant_row(rows):
    for role, parts, *_rest in rows:
        if role == "assistant" and json.loads(parts) == []:
            return True
    return False


def started_running_tool(rows):
    for role, parts, *_rest in rows:
        if role != "assistant":
            continue
        parsed = json.loads(parts)
        if any(part.get("type") == "finish" for part in parsed):
            continue
        for part in parsed:
            data = part.get("data", {})
            if part.get("type") == "tool_call" and data.get("name") == "bash" and data.get("started_at_ms"):
                return True
    return False


def final_tool_result(rows):
    return any(role == "tool" and any(part.get("type") == "tool_result" and part.get("data", {}).get("finished_at_ms") for part in json.loads(parts)) for role, parts, *_rest in rows)


def observe(binary, root, port):
    LiveTimingHandler.chat_payloads = []
    LiveTimingHandler.tool_name = "bash"
    LiveTimingHandler.tool_args = {"command": "sleep 4", "description": "Sleep for live SQL proof"}
    proc, project, data = launch_side(binary, root, port)
    db = data / "crush.db"
    empty_rows = wait_for(db, empty_assistant_row, timeout=5.0)
    running_rows = wait_for(db, started_running_tool, timeout=7.0)
    running_normalized = normalized_rows(db, project) if running_rows else []
    running_raw = list(running_rows)
    stdout, stderr = proc.communicate(timeout=15)
    final_rows = wait_for(db, final_tool_result, timeout=3.0)
    final_normalized = normalized_rows(db, project)
    return {
        "proc": proc,
        "stdout": stdout,
        "stderr": stderr,
        "project": project,
        "empty_rows": empty_rows,
        "running_raw": running_raw,
        "running_normalized": running_normalized,
        "final_normalized": final_normalized,
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_live_lifecycle.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-session-live-lifecycle-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), LiveTimingHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        up = observe(upstream_bin, root / "up", server.server_port)
        blood = observe(blood_bin, root / "bl", server.server_port)
    finally:
        server.shutdown()
        server.server_close()

    def assistant_running(rows):
        for role, parts, *_rest in rows:
            if role == "assistant":
                parsed = json.loads(parts)
                if any(part.get("type") == "tool_call" for part in parsed):
                    return parsed
        return []

    up_live = assistant_running(up["running_raw"])
    blood_live = assistant_running(blood["running_raw"])
    up_live_tool = next((part.get("data", {}) for part in up_live if part.get("type") == "tool_call"), {})
    blood_live_tool = next((part.get("data", {}) for part in blood_live if part.get("type") == "tool_call"), {})
    comparisons = {
        "returncodes_zero": up["proc"].returncode == 0 and blood["proc"].returncode == 0,
        "stdout_exact": up["stdout"] == blood["stdout"],
        "stderr_empty_exact": up["stderr"] == blood["stderr"] == "",
        "empty_assistant_before_provider_each": empty_assistant_row(up["empty_rows"]) and empty_assistant_row(blood["empty_rows"]),
        "live_tool_call_rows_present_each": bool(up_live) and bool(blood_live),
        "live_tool_call_has_no_finish_part_each": bool(up_live) and bool(blood_live) and not any(part.get("type") == "finish" for part in up_live) and not any(part.get("type") == "finish" for part in blood_live),
        "live_started_at_ms_while_tool_running_each": bool(up_live_tool.get("started_at_ms")) and bool(blood_live_tool.get("started_at_ms")),
        "live_tool_result_absent_while_running_each": not any(role == "tool" for role, *_rest in up["running_raw"]) and not any(role == "tool" for role, *_rest in blood["running_raw"]),
        "live_normalized_rows_exact_after_time_path_normalization": up["running_normalized"] == blood["running_normalized"],
        "final_tool_result_present_each": final_tool_result(raw_rows((up["project"].parent / "data" / "crush.db"))) and final_tool_result(raw_rows((blood["project"].parent / "data" / "crush.db"))),
        "final_normalized_rows_exact_after_time_path_normalization": up["final_normalized"] == blood["final_normalized"],
    }
    artifact = {
        "passed": all(comparisons.values()),
        "upstream_revision": "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9",
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "comparisons": comparisons,
        "live_upstream_rows": up["running_normalized"],
        "live_blood_rows": blood["running_normalized"],
        "final_upstream_rows": up["final_normalized"],
        "final_blood_rows": blood["final_normalized"],
        "scope": "physical paired loopback proof that SQLite assistant rows are created before the provider request, updated in progress with structured tool calls and execution starts while bash is still running, and reconciled to finished final rows without duplicate message rows. Exact UUIDs, wall-clock values, temporary paths, and independent process timing are normalized; row order, part order, roles, model/provider fields, live absence of finish/result rows, and final structure are strict.",
        "known_gaps": [
            "this covers one synchronous bash tool in a top-level non-interactive run; streaming text deltas, cancellation/error settlement, permission-reset concurrency, parallel-call ordering, crash recovery, and interactive session lifecycle remain open",
        ],
    }
    out = pathlib.Path("docs/ux/session-sqlite-live-lifecycle-proof-2027-01-01.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": artifact["passed"], "failed": sorted(k for k, v in comparisons.items() if not v)}))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
