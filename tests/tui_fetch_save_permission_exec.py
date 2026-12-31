#!/usr/bin/env python3
"""Paired physical proof for standalone fetch save approval and post-approval execution."""
import json, os, pathlib, re, shutil, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_runtime_block_wire as runtime
import coder_file_tool_wire as filewire
from cell_sgr_compare import compare_sgr_lines

UPSTREAM_SHA = runtime.UPSTREAM_SHA

def normalize(value, project, data, port):
    value = filewire.normalize_json(value, project, data)
    text = json.dumps(value, sort_keys=True, separators=(",", ":")).replace(str(port), "<PORT>")
    return json.loads(text)

def run_side(side, binary, fixture_root, out_dir):
    root = fixture_root / side
    project = root / "project"
    data = root / "data"
    project.mkdir(parents=True)
    data.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    state = {"requests": 0, "errors": [], "payloads": [], "page_hits": []}
    call_id = "fetchsaveperm_call"

    def final_chunks():
        return [
            {"choices": [{"delta": {"role": "assistant", "content": "fetch-complete"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
        ]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return
        def do_GET(self):
            state["page_hits"].append({"path": self.path, "host": self.headers.get("host", ""), "user_agent": self.headers.get("user-agent", "")})
            body = b"downloaded approved body\n"
            self.send_response(200)
            self.send_header("content-type", "text/plain; charset=utf-8")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def do_POST(self):
            try:
                payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode())
                state["requests"] += 1
                state["payloads"].append(payload)
                tool_results = {str(message.get("tool_call_id", "")) for message in payload.get("messages", []) if message.get("role") == "tool"}
                if payload.get("tools") and call_id not in tool_results:
                    args = {"url": f"http://127.0.0.1:{self.server.server_port}/save-approved", "file_path": "downloads/out.txt", "timeout": 15}
                    chunks = [
                        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": "fetch", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
                    ]
                else:
                    chunks = final_chunks()
                body = "".join("data: " + json.dumps(item, separators=(",", ":")) + "\n\n" for item in chunks) + "data: [DONE]\n\n"
                encoded = body.encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
            except Exception as exc:
                state["errors"].append(str(exc))

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }))
    session = f"crush-fetchsaveperm-{side}-{os.getpid()}"
    try:
        if side == "upstream":
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        runtime.tmux("new-session", "-d", "-s", session, "-x", "110", "-y", "30", shell + "; sleep 3600")
        time.sleep(2)
        runtime.tmux("send-keys", "-t", session, "go")
        runtime.tmux("send-keys", "-t", session, "Enter")
        deadline = time.time() + 5
        pending = ""
        while time.time() < deadline:
            time.sleep(0.1)
            pending = runtime.capture(session, out_dir / f"{side}-pending.sgr.txt")
            if "Permission Required" in pending:
                break
        time.sleep(0.4)
        pending = runtime.capture(session, out_dir / f"{side}-pending.sgr.txt")
        runtime.tmux("send-keys", "-t", session, "Enter")
        deadline = time.time() + 8
        final = ""
        while time.time() < deadline:
            time.sleep(0.2)
            final = runtime.capture(session, out_dir / f"{side}-final.sgr.txt")
            if "fetch-complete" in final:
                break
        time.sleep(0.4)
        final = runtime.capture(session, out_dir / f"{side}-final.sgr.txt")
        payloads = [normalize(payload, project, data, server.server_port) for payload in state["payloads"]]
        output_path = project / "downloads" / "out.txt"
        return {
            "pending_visible": "Permission Required" in pending,
            "completed": "fetch-complete" in final,
            "page_hits": state["page_hits"],
            "payloads": payloads,
            "provider_requests": state["requests"],
            "errors": state["errors"],
            "output_exists": output_path.exists(),
            "output_bytes_hex": output_path.read_bytes().hex() if output_path.exists() else "",
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)

def cropped_compare(out_dir, stage, up_port, bl_port):
    up_text = (out_dir / f"upstream-{stage}.sgr.txt").read_text(errors="replace").replace(up_port, "00000")
    bl_text = (out_dir / f"blood-{stage}.sgr.txt").read_text(errors="replace").replace(bl_port, "00000")
    up_raw = up_text.splitlines()
    bl_raw = bl_text.splitlines()
    up_plain = (out_dir / f"upstream-{stage}.sgr.plain.txt").read_text(errors="replace").splitlines()
    bl_plain = (out_dir / f"blood-{stage}.sgr.plain.txt").read_text(errors="replace").splitlines()
    needle = "Permission Required" if stage == "pending" else "✓ Fetch"
    try:
        us = next(i for i, line in enumerate(up_plain) if needle in line)
        bs = next(i for i, line in enumerate(bl_plain) if needle in line)
    except StopIteration:
        return {"rows": 999, "cells": 999, "details": [{"error": "needle missing"}]}
    count = 14 if stage == "pending" else 8
    return compare_sgr_lines(up_raw[us:us + count], bl_raw[bs:bs + count], canonical=True, normalize_placeholders=True)

def main():
    upstream = str(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve())
    blood = str(pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-redact2").resolve())
    out_dir = pathlib.Path("docs/ux/fetch-save-permission-exec")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    fixture_root = pathlib.Path("/tmp/crush-fetch-save-permission-fixture")
    shutil.rmtree(fixture_root, ignore_errors=True)
    fixture_root.mkdir()
    try:
        up = run_side("upstream", upstream, fixture_root, out_dir)
        bl = run_side("blood", blood, fixture_root, out_dir)
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
    up_port = up["page_hits"][0]["host"].rsplit(":", 1)[1] if up["page_hits"] else ""
    bl_port = bl["page_hits"][0]["host"].rsplit(":", 1)[1] if bl["page_hits"] else ""
    pending_cmp = cropped_compare(out_dir, "pending", up_port, bl_port)
    final_cmp = cropped_compare(out_dir, "final", up_port, bl_port)
    comparisons = {
        "pending_visible_exact": up["pending_visible"] and bl["pending_visible"],
        "execution_completed_exact": up["completed"] and bl["completed"],
        "page_hits_exact": [{**hit, "host": "<HOST>"} for hit in up["page_hits"]] == [{**hit, "host": "<HOST>"} for hit in bl["page_hits"]] and len(up["page_hits"]) == 1,
        "provider_wires_exact": up["payloads"] == bl["payloads"] and len(up["payloads"]) == 3,
        "provider_request_count_exact": up["provider_requests"] == bl["provider_requests"] == 3,
        "downloaded_file_exact": up["output_exists"] and bl["output_exists"] and up["output_bytes_hex"] == bl["output_bytes_hex"] == "646f776e6c6f6164656420617070726f76656420626f64790a",
        "pending_canonical_cell_sgr_exact": pending_cmp["rows"] == 0 and pending_cmp["cells"] == 0,
        "final_canonical_cell_sgr_exact": final_cmp["rows"] == 0 and final_cmp["cells"] == 0,
        "no_server_errors": not up["errors"] and not bl["errors"],
    }
    report = {
        "date": "2026-12-31",
        "purpose": "Prove standalone fetch save approval and post-approval loopback execution against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 110x30. The deterministic provider emits one file_path fetch with a 15-second timeout for a loopback URL; Enter approves the pending permission; the same server records the page hit and returns bytes. Complete provider wires, page hits, file effects, pending dialog rows, and final fetch-card rows are compared after only machine-specific path/port and random placeholder/time normalization.",
        "upstream_sha256": runtime.hashlib.sha256(pathlib.Path(upstream).read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(pathlib.Path(blood).read_bytes()).hexdigest(),
        "upstream": up,
        "blood": bl,
        "pending_canonical": pending_cmp,
        "final_canonical": final_cmp,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-fetch-save-permission-exec-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1

if __name__ == "__main__":
    sys.exit(main())
