#!/usr/bin/env python3
"""Paired physical proof for View offset/limit transcript cards."""
import json, os, pathlib, shutil, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_runtime_block_wire as runtime
import coder_file_tool_wire as filewire
from cell_sgr_compare import compare_sgr_lines

UPSTREAM_SHA = runtime.UPSTREAM_SHA


def normalize(value, project, data):
    return filewire.normalize_json(value, project, data)


def run_side(side, binary, fixture_root, out_dir):
    root = fixture_root / side
    project = root / "project"
    data = root / "data"
    project.mkdir(parents=True)
    data.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    (project / "sample.txt").write_text("".join(f"line-{i:02d}\n" for i in range(1, 121)))
    state = {"requests": 0, "errors": [], "payloads": []}
    call_id = "viewoffset_call"

    def final_chunks():
        return [
            {"choices": [{"delta": {"role": "assistant", "content": "view-complete"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
        ]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return
        def do_POST(self):
            try:
                payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode())
                state["requests"] += 1
                state["payloads"].append(payload)
                tool_results = {str(message.get("tool_call_id", "")) for message in payload.get("messages", []) if message.get("role") == "tool"}
                if payload.get("tools") and call_id not in tool_results:
                    args = {"file_path": "sample.txt", "offset": 96, "limit": 5}
                    chunks = [
                        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": "view", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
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
    session = f"crush-viewoffset-{side}-{os.getpid()}"
    try:
        if side == "upstream":
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        runtime.tmux("new-session", "-d", "-s", session, "-x", "110", "-y", "30", shell + "; sleep 3600")
        time.sleep(2)
        runtime.tmux("send-keys", "-t", session, "go")
        runtime.tmux("send-keys", "-t", session, "Enter")
        deadline = time.time() + 8
        final = ""
        while time.time() < deadline:
            time.sleep(0.2)
            final = runtime.capture(session, out_dir / f"{side}-final.sgr.txt")
            if "view-complete" in final:
                break
        time.sleep(0.4)
        final = runtime.capture(session, out_dir / f"{side}-final.sgr.txt")
        return {
            "completed": "view-complete" in final,
            "payloads": [normalize(payload, project, data) for payload in state["payloads"]],
            "provider_requests": state["requests"],
            "errors": state["errors"],
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)



def canonical_wire_order(payloads):
    titles = [payload for payload in payloads if not payload.get("tools")]
    coder = [payload for payload in payloads if payload.get("tools")]
    return titles + coder

def cropped_compare(out_dir):
    up_raw = (out_dir / "upstream-final.sgr.txt").read_text(errors="replace").splitlines()
    bl_raw = (out_dir / "blood-final.sgr.txt").read_text(errors="replace").splitlines()
    up_plain = (out_dir / "upstream-final.sgr.plain.txt").read_text(errors="replace").splitlines()
    bl_plain = (out_dir / "blood-final.sgr.plain.txt").read_text(errors="replace").splitlines()
    try:
        us = next(i for i, line in enumerate(up_plain) if "✓ View" in line)
        bs = next(i for i, line in enumerate(bl_plain) if "✓ View" in line)
    except StopIteration:
        return {"rows": 999, "cells": 999, "details": [{"error": "view header missing"}]}
    return compare_sgr_lines(up_raw[us:us + 10], bl_raw[bs:bs + 10], canonical=True, normalize_placeholders=True)


def main():
    upstream = str(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve())
    blood = str(pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-hdrfinal2").resolve())
    out_dir = pathlib.Path("docs/ux/view-offset-card")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    fixture_root = pathlib.Path("/tmp/crush-view-offset-fixture")
    shutil.rmtree(fixture_root, ignore_errors=True)
    fixture_root.mkdir()
    try:
        up = run_side("upstream", upstream, fixture_root, out_dir)
        bl = run_side("blood", blood, fixture_root, out_dir)
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
    card_cmp = cropped_compare(out_dir)
    comparisons = {
        "execution_completed_exact": up["completed"] and bl["completed"],
        "provider_wires_exact": canonical_wire_order(up["payloads"]) == canonical_wire_order(bl["payloads"]) and len(up["payloads"]) == 3,
        "provider_request_count_exact": up["provider_requests"] == bl["provider_requests"] == 3,
        "card_canonical_cell_sgr_exact": card_cmp["rows"] == 0 and card_cmp["cells"] == 0,
        "no_server_errors": not up["errors"] and not bl["errors"],
    }
    report = {
        "date": "2026-12-31",
        "purpose": "Prove View offset/limit transcript card rendering against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 110x30. The deterministic provider emits one inside-project view for sample.txt with offset 96 and limit 5. Complete provider wires and ten measured final card rows are compared after machine-specific path normalization; only concurrent title/coder arrival ordering is canonicalized because both sides launch those requests concurrently.",
        "upstream_sha256": runtime.hashlib.sha256(pathlib.Path(upstream).read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(pathlib.Path(blood).read_bytes()).hexdigest(),
        "upstream": up,
        "blood": bl,
        "card_canonical": card_cmp,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-view-offset-card-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value], "cells": card_cmp["cells"]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
