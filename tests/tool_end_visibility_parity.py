#!/usr/bin/env python3
"""Paired live ToolEnd visibility proof before the provider continuation completes."""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base
from visual_parity import tmux, capture


def text_capture(session):
    path = pathlib.Path(f"/tmp/crush-tool-end-capture-{os.getpid()}.txt")
    return capture(session, path)


def run_side(side, binary, project, root, width, height):
    state = {"requests": 0, "agent": 0, "continuation_started": 0.0}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            state["requests"] += 1
            length = int(self.headers.get("content-length", "0"))
            payload = json.loads(self.rfile.read(length))
            has_tools = bool(payload.get("tools"))
            messages = payload.get("messages", [])
            continuation = bool(messages and messages[-1].get("role") == "tool")
            if has_tools:
                state["agent"] += 1
            chunks = [base.sse_chunk({"role": "assistant"})]
            if has_tools and not continuation:
                args = json.dumps({"description": "tool end visibility probe", "command": "printf visible-tool-outp'u't"})
                chunks.append(base.sse_chunk({"tool_calls": [{"id": "call_end_visibility", "type": "function", "index": 0, "function": {"name": "bash", "arguments": args}}]}))
                finish = "tool_calls"
            elif continuation:
                state["continuation_started"] = time.time()
                time.sleep(1.8)
                chunks.append(base.sse_chunk({"content": "tool-workflow-complete"}))
                finish = "stop"
            else:
                chunks.append(base.sse_chunk({"content": "synthetic-title"}))
                finish = "stop"
            chunks.append(base.sse_chunk({}, finish))
            chunks.append(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
            chunks.append("data: [DONE]\n\n")
            body = "".join(chunks).encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    session = f"crush-tool-end-{side}-{os.getpid()}"
    try:
        data = root / side / "data"
        shutil.rmtree(data, ignore_errors=True)
        data.mkdir(parents=True)
        (project / "crush.json").write_text(json.dumps({
            "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
            "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        }))
        if side == "upstream":
            command = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            command = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        tmux("new-session", "-d", "-s", session, "-x", width, "-y", height, command + "; printf '\\n[exit]\\n'; sleep 3600")
        deadline = time.time() + 5
        while time.time() < deadline and "NORMAL" not in text_capture(session):
            time.sleep(0.05)
        tmux("send-keys", "-t", session, "hello")
        tmux("send-keys", "-t", session, "Enter")
        deadline = time.time() + 5
        while time.time() < deadline and "Allow" not in text_capture(session):
            time.sleep(0.05)
        time.sleep(1.0)
        tmux("send-keys", "-t", session, "s")
        intermediate = ""
        intermediate_at = None
        deadline = time.time() + 5
        while time.time() < deadline:
            intermediate = text_capture(session)
            if "visible-tool-output" in intermediate:
                intermediate_at = time.time()
                break
            time.sleep(0.05)
        final = ""
        deadline = time.time() + 7
        while time.time() < deadline:
            final = text_capture(session)
            if "tool-workflow-complete" in final:
                break
            time.sleep(0.05)
        return {
            "state": dict(state),
            "intermediate": intermediate,
            "final": final,
            "tool_output_visible_before_final": bool(intermediate_at and "visible-tool-output" in intermediate and "tool-workflow-complete" not in intermediate),
            "final_visible": "tool-workflow-complete" in final,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood_binary = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-dev").resolve()
    out_dir = pathlib.Path(sys.argv[3] if len(sys.argv) > 3 else "docs/ux").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    root = pathlib.Path("/tmp/crush-tool-end-fixture")
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    try:
        project = root / "project"
        project.mkdir()
        (project / "AGENTS.md").write_text("# Synthetic fixture\n\nTool end visibility fixture.\n")
        up = run_side("upstream", upstream, project, root, 120, 30)
        blood = run_side("blood", blood_binary, project, root, 120, 30)
        (out_dir / "tool-end-upstream-intermediate.plain.txt").write_text(up["intermediate"])
        (out_dir / "tool-end-upstream-final.plain.txt").write_text(up["final"])
        (out_dir / "tool-end-blood-intermediate.plain.txt").write_text(blood["intermediate"])
        (out_dir / "tool-end-blood-final.plain.txt").write_text(blood["final"])
        report = {
            "suite": "tool_end_visibility_parity",
            "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
            "blood_sha256": hashlib.sha256(blood_binary.read_bytes()).hexdigest(),
            "upstream": {k: v for k, v in up.items() if k not in ("intermediate", "final")},
            "blood": {k: v for k, v in blood.items() if k not in ("intermediate", "final")},
            "passed": up["tool_output_visible_before_final"] and blood["tool_output_visible_before_final"] and up["final_visible"] and blood["final_visible"],
            "scope": "120x30 tmux functional visibility check: completed bash output must appear while the continuation response is still delayed; exact card styling is measured separately and is not claimed here",
        }
        path = out_dir / "tool-end-visibility-parity-2026-12-30.json"
        path.write_text(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
