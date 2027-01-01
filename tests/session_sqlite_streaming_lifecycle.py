#!/usr/bin/env python3
"""Paired physical proof for streaming text and tool-input SQLite lifecycle."""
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
from session_sqlite_live_lifecycle import normalize_timing_metadata, normalized_rows, raw_rows
from session_sqlite_parity import normalize_parts


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def responses_event(event):
    return "data: " + json.dumps(event, separators=(",", ":")) + "\n\n"


class StreamingLifecycleHandler(ft.FileToolHandler):
    first_fragment_sent = threading.Event()

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        type(self).chat_payloads.append(payload)
        responses_protocol = self.path.endswith("/responses")
        if responses_protocol:
            tool_count = sum(1 for item in payload.get("input", []) if item.get("type") == "function_call_output")
        else:
            tool_count = sum(1 for message in payload.get("messages", []) if message.get("role") == "tool")
        if tool_count == 0:
            encoded = json.dumps({"file_path": "a.txt"}, separators=(",", ":"))
            split = len(encoded) // 2
            self.send_headers()
            if responses_protocol:
                self.write(responses_event({"type": "response.created", "response": {"id": "resp_stream", "model": "synthetic-model", "created_at": 1}}))
                self.write(responses_event({"type": "response.output_item.added", "output_index": 0, "item": {"type": "message", "id": "msg_stream", "role": "assistant", "content": []}}))
                self.write(responses_event({"type": "response.output_text.delta", "item_id": "msg_stream", "output_index": 0, "delta": "alp"}))
                time.sleep(0.65)
                self.write(responses_event({"type": "response.output_text.delta", "item_id": "msg_stream", "output_index": 0, "delta": "ha"}))
                time.sleep(0.65)
                self.write(responses_event({"type": "response.output_item.added", "output_index": 1, "item": {"type": "function_call", "id": "fc_stream", "call_id": "streamcall_0", "name": "view", "arguments": ""}}))
                time.sleep(0.75)
                self.write(responses_event({"type": "response.function_call_arguments.delta", "output_index": 1, "delta": encoded[:split]}))
                type(self).first_fragment_sent.set()
                time.sleep(0.75)
                self.write(responses_event({"type": "response.function_call_arguments.delta", "output_index": 1, "delta": encoded[split:]}))
                time.sleep(0.45)
                self.write(responses_event({"type": "response.function_call_arguments.done", "output_index": 1, "arguments": encoded}))
                self.write(responses_event({"type": "response.output_item.done", "output_index": 1, "item": {"type": "function_call", "id": "fc_stream", "call_id": "streamcall_0", "name": "view", "arguments": encoded}}))
                self.write(responses_event({"type": "response.completed", "response": {"id": "resp_stream", "model": "synthetic-model", "created_at": 1, "usage": {"input_tokens": 4, "output_tokens": 5, "total_tokens": 9}}}))
            else:
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": "alp"}))
                time.sleep(0.65)
                self.write(base.sse_chunk({"content": "ha"}))
                time.sleep(0.65)
                self.write(base.sse_chunk({"tool_calls": [{"id": "streamcall_0", "type": "function", "index": 0, "function": {"name": "view", "arguments": ""}}]}))
                time.sleep(0.75)
                self.write(base.sse_chunk({"tool_calls": [{"index": 0, "function": {"arguments": encoded[:split]}}]}))
                type(self).first_fragment_sent.set()
                time.sleep(0.75)
                self.write(base.sse_chunk({"tool_calls": [{"index": 0, "function": {"arguments": encoded[split:]}}]}))
                time.sleep(0.45)
                self.write(base.sse_chunk({}, "tool_calls"))
                self.write("data: [DONE]\n\n")
            return
        if responses_protocol:
            body = "".join([
                responses_event({"type": "response.created", "response": {"id": "resp_done", "model": "synthetic-model", "created_at": 1}}),
                responses_event({"type": "response.output_text.delta", "item_id": "msg_done", "output_index": 0, "delta": "done"}),
                responses_event({"type": "response.completed", "response": {"id": "resp_done", "model": "synthetic-model", "created_at": 1, "usage": {"input_tokens": 4, "output_tokens": 5, "total_tokens": 9}}}),
            ]).encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = self.finish_payload("done").encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def launch_side(binary, side_root, port, provider_type):
    side_root.mkdir(parents=True)
    project = bp.make_project(side_root, port)
    config_path = project / "crush.json"
    config = json.loads(config_path.read_text())
    config["providers"]["local"]["type"] = provider_type
    config_path.write_text(json.dumps(config))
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


def assistant_parts(rows):
    out = []
    for role, parts, *_rest in rows:
        if role == "assistant":
            out.append(json.loads(parts))
    return out


def assistant_text(rows):
    for parsed in assistant_parts(rows):
        text = "".join(part.get("data", {}).get("text", "") for part in parsed if part.get("type") == "text")
        if text:
            return text
    return ""


def live_assistant_predicate(text):
    def pred(rows):
        for parsed in assistant_parts(rows):
            if any(part.get("type") == "finish" for part in parsed):
                continue
            current = "".join(part.get("data", {}).get("text", "") for part in parsed if part.get("type") == "text")
            if current == text:
                return True
        return False
    return pred


def unfinished_input_start(rows):
    for parsed in assistant_parts(rows):
        if any(part.get("type") == "finish" for part in parsed):
            continue
        for part in parsed:
            data = part.get("data", {})
            if part.get("type") == "tool_call" and data.get("id") == "streamcall_0" and data.get("name") == "view" and data.get("input") == "" and data.get("finished") is False:
                return True
    return False


def partial_arguments_still_empty(rows):
    if not unfinished_input_start(rows):
        return False
    for parsed in assistant_parts(rows):
        for part in parsed:
            data = part.get("data", {})
            if part.get("type") == "tool_call" and data.get("id") == "streamcall_0":
                return data.get("input") == ""
    return False


def wait_for(db, predicate, timeout=7.0):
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


def observe(binary, root, port, provider_type):
    StreamingLifecycleHandler.first_fragment_sent.clear()
    proc, project, data = launch_side(binary, root, port, provider_type)
    db = data / "crush.db"
    first_rows, first_ok = wait_for(db, live_assistant_predicate("alp"), timeout=4.0)
    alpha_rows, alpha_ok = wait_for(db, live_assistant_predicate("alpha"), timeout=4.0)
    input_start_rows, input_start_ok = wait_for(db, unfinished_input_start, timeout=4.0)
    # The first argument fragment is deliberately in flight at this point; like
    # upstream (which registers no OnToolInputDelta callback), SQL must retain
    # the unfinished empty input rather than expose partial JSON.
    if not StreamingLifecycleHandler.first_fragment_sent.wait(timeout=3.0):
        partial_rows, partial_ok = input_start_rows, False
    else:
        partial_rows, partial_ok = wait_for(db, partial_arguments_still_empty, timeout=0.55)
    stdout, stderr = proc.communicate(timeout=15)
    final_normalized = normalized_rows(db, project)
    return {
        "proc": proc,
        "stdout": stdout,
        "stderr": stderr,
        "project": project,
        "first_ok": first_ok,
        "alpha_ok": alpha_ok,
        "input_start_ok": input_start_ok,
        "partial_ok": partial_ok,
        "first_rows": first_rows,
        "alpha_rows": alpha_rows,
        "input_start_rows": input_start_rows,
        "partial_rows": partial_rows,
        "final_normalized": final_normalized,
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_streaming_lifecycle.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-session-streaming-lifecycle-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), StreamingLifecycleHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port
    cases = {}
    for protocol_name, provider_type in (("openai_compatible", "openai-compat"), ("openai_responses", "openai")):
        upstream = observe(upstream_bin, root / f"{protocol_name}-upstream", port, provider_type)
        StreamingLifecycleHandler.chat_payloads = []
        blood = observe(blood_bin, root / f"{protocol_name}-blood", port, provider_type)
        StreamingLifecycleHandler.chat_payloads = []
        cases[protocol_name] = {"upstream": upstream, "blood": blood}
    server.shutdown()

    comparisons = []
    def check(name, ok, detail=None):
        comparisons.append({"name": name, "pass": bool(ok), "detail": detail})

    for protocol_name, case in cases.items():
        upstream = case["upstream"]
        blood = case["blood"]
        for side_name, side in (("upstream", upstream), ("blood", blood)):
            check(f"{protocol_name} {side_name} exits successfully", side["proc"].returncode == 0, {"code": side["proc"].returncode, "stderr": side["stderr"][-500:]})
            check(f"{protocol_name} {side_name} first text delta persisted mid-stream", side["first_ok"])
            check(f"{protocol_name} {side_name} accumulated text delta persisted mid-stream", side["alpha_ok"])
            check(f"{protocol_name} {side_name} unfinished empty tool input persisted at input start", side["input_start_ok"])
            check(f"{protocol_name} {side_name} partial tool input fragments stay unpersisted", side["partial_ok"])
        check(f"{protocol_name} upstream and blood final SQL rows exactly match", upstream["final_normalized"] == blood["final_normalized"], {"upstream": upstream["final_normalized"], "blood": blood["final_normalized"]})

    artifact = {
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "comparisons": comparisons,
        "passed": sum(1 for item in comparisons if item["pass"]),
        "total": len(comparisons),
        "cases": {
            protocol_name: {
                side_name: {key: side[key] for key in ("first_rows", "alpha_rows", "input_start_rows", "partial_rows", "final_normalized")}
                for side_name, side in case.items()
            }
            for protocol_name, case in cases.items()
        },
    }
    out = pathlib.Path("docs/ux/session-sqlite-streaming-lifecycle-proof-2027-01-01.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    failed = [item for item in comparisons if not item["pass"]]
    print(json.dumps({"passed": not failed, "failed": failed, "artifact": str(out)}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
