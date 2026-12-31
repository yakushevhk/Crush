#!/usr/bin/env python3
"""Paired symlink-normalized download session-grant proof."""
import json, os, pathlib, shutil, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_runtime_block_wire as runtime


def run_side(side, binary, project, data, server_port, state):
    state.clear()
    state.update({"requests": 0, "errors": [], "payloads": [], "download_hits": []})
    first_id = "fetch_origin_first"
    second_id = "fetch_origin_second"
    first_url = f"http://127.0.0.1:{server_port}/download-one"
    second_url = f"http://127.0.0.1:{server_port}/download-two"

    def chunks(payload):
        tool_results = [str(message.get("tool_call_id", "")) for message in payload.get("messages", []) if message.get("role") == "tool"]
        if payload.get("tools") and first_id not in tool_results:
            args = {"url": first_url, "file_path": "linkdir/out.txt", "timeout": 30}
            return [
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": first_id, "type": "function", "function": {"name": "fetch", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        if payload.get("tools") and len(tool_results) == 1 and second_id not in tool_results:
            args = {"url": second_url, "file_path": "realdir/out.txt", "timeout": 30}
            return [
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": second_id, "type": "function", "function": {"name": "fetch", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        return [
            {"choices": [{"delta": {"role": "assistant", "content": "download-grant-complete"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
        ]

    def post(handler, payload):
        state["requests"] += 1
        state["payloads"].append(payload)
        body = "".join("data: " + json.dumps(item, separators=(",", ":")) + "\n\n" for item in chunks(payload)) + "data: [DONE]\n\n"
        encoded = body.encode()
        handler.send_response(200)
        handler.send_header("content-type", "text/event-stream")
        handler.send_header("content-length", str(len(encoded)))
        handler.end_headers()
        handler.wfile.write(encoded)

    # The shared HTTP server calls back through this side-local POST hook.
    state["post"] = post
    config = {
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }
    (project / "crush.json").write_text(json.dumps(config))
    session = f"crush-download-grant-{side}-{os.getpid()}"
    try:
        if side == "upstream":
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        runtime.tmux("new-session", "-d", "-s", session, "-x", "110", "-y", "30", shell + "; sleep 3600")
        time.sleep(2)
        runtime.tmux("send-keys", "-t", session, "go")
        runtime.tmux("send-keys", "-t", session, "Enter")
        prompt = ""
        deadline = time.time() + 7
        while time.time() < deadline:
            time.sleep(0.1)
            prompt = runtime.capture(session, pathlib.Path("/tmp") / f"{session}-prompt.sgr.txt")
            if "Permission Required" in prompt:
                break
        time.sleep(0.75)
        runtime.tmux("send-keys", "-t", session, "Right")
        runtime.tmux("send-keys", "-t", session, "Enter")
        final = ""
        deadline = time.time() + 10
        while time.time() < deadline:
            time.sleep(0.15)
            final = runtime.capture(session, pathlib.Path("/tmp") / f"{session}-final.sgr.txt")
            if "download-grant-complete" in final and " in " in final:
                break
        time.sleep(0.3)
        final = runtime.capture(session, pathlib.Path("/tmp") / f"{session}-final.sgr.txt")
        agent_payloads = [payload for payload in state["payloads"] if payload.get("tools")]
        return {
            "prompt_visible": "Permission Required" in prompt,
            "final_complete": "download-grant-complete" in final,
            "final_permission_open": "Permission Required" in final,
            "provider_requests": state["requests"],
            "agent_requests": len(agent_payloads),
            "download_hits": list(state["download_hits"]),
            "payloads": agent_payloads,
            "errors": state["errors"],
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-ansi").resolve()
    state = {"requests": 0, "errors": [], "payloads": [], "download_hits": [], "post": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return
        def do_POST(self):
            try:
                payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode())
                post = state.get("post")
                if post is None:
                    raise RuntimeError("provider POST without active side")
                post(self, payload)
            except Exception as exc:
                state["errors"].append(str(exc))
                try:
                    self.send_response(500); self.end_headers()
                except Exception:
                    pass
        def do_GET(self):
            state["download_hits"].append(self.path)
            body = f"synthetic fetched content for {self.path}\n".encode()
            self.send_response(200)
            self.send_header("content-type", "text/plain; charset=utf-8")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    fixture = pathlib.Path("/tmp/crush-download-symlink-grant-fixture")
    shutil.rmtree(fixture, ignore_errors=True)
    project = fixture / "project"
    project.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    (project / "realdir").mkdir()
    os.symlink(project / "realdir", project / "linkdir")
    results = {}
    try:
        for side, binary in (("upstream", upstream), ("blood", blood)):
            data = fixture / f"data-{side}"
            data.mkdir(parents=True, exist_ok=True)
            results[side] = run_side(side, binary, project, data, server.server_port, state)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(fixture, ignore_errors=True)
    up = results["upstream"]
    bl = results["blood"]
    wire_equal = up["payloads"] == bl["payloads"]
    comparisons = {
        "prompt_visible_both": up["prompt_visible"] and bl["prompt_visible"],
        "final_complete_both": up["final_complete"] and bl["final_complete"],
        "second_download_autoapproved": not up["final_permission_open"] and not bl["final_permission_open"],
        "request_counts_exact": up["provider_requests"] == bl["provider_requests"] and up["agent_requests"] == bl["agent_requests"] == 3,
        "download_hits_exact": up["download_hits"] == bl["download_hits"] == ["/download-one", "/download-two"],
        "provider_wire_exact": wire_equal,
        "no_server_errors": not up["errors"] and not bl["errors"],
    }
    report = {
        "date": "2026-12-30",
        "purpose": "Prove that a download session grant follows the upstream resolved target file rather than the spelling or symlink used in file_path.",
        "method": "Paired real tmux sessions at 110x30 share one deterministic loopback server. The mock provider first calls fetch with file_path linkdir/out.txt, the user chooses Allow for Session, and the provider then calls fetch for realdir/out.txt, where linkdir is a symlink to realdir. The scoped pass measures autoapproval across the two spellings, exact loopback download hits, provider request counts, provider wires, and final completion; complete download rendering and outside-root symlink behavior are outside this grant-key proof.",
        "upstream_sha256": runtime.hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(blood.read_bytes()).hexdigest(),
        "results": {side: {k: v for k, v in value.items() if k != "payloads"} for side, value in results.items()},
        "provider_wire_exact": wire_equal,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-download-symlink-grants-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))


if __name__ == "__main__":
    main()
