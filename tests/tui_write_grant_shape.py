#!/usr/bin/env python3
"""Paired write session-grant project/file shape proof."""
import json, os, pathlib, shutil, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_runtime_block_wire as runtime
from cell_sgr_compare import compare_sgr_lines
from visual_permission_parity import normalize_dynamic_placeholders

CALLS = [
    ("write_project_first", {"file_path": "one.txt", "content": "first synthetic content\n"}),
    ("write_project_second", {"file_path": "two.txt", "content": "second synthetic content\n"}),
    ("write_git_file", {"file_path": ".git/hooks/run", "content": "# synthetic hook\n"}),
]


def agent_count(state):
    return sum(1 for payload in state["payloads"] if payload.get("tools"))


def run_side(side, binary, project, data, server_port, state, out_dir):
    state.clear()
    state.update({"requests": 0, "errors": [], "payloads": []})

    def chunks(payload):
        tool_results = [str(message.get("tool_call_id", "")) for message in payload.get("messages", []) if message.get("role") == "tool"]
        index = len(tool_results)
        if payload.get("tools") and index < len(CALLS):
            call_id, args = CALLS[index]
            if call_id not in tool_results:
                return [
                    {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": "write", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                    {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
                ]
        return [
            {"choices": [{"delta": {"role": "assistant", "content": "write-grant-complete"}}]},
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

    state["post"] = post
    config = {
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }
    (project / "crush.json").write_text(json.dumps(config))
    session = f"crush-write-grant-{side}-{os.getpid()}"
    try:
        if side == "upstream":
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        runtime.tmux("new-session", "-d", "-s", session, "-x", "110", "-y", "30", shell + "; sleep 3600")
        time.sleep(2)
        runtime.tmux("send-keys", "-t", session, "go")
        runtime.tmux("send-keys", "-t", session, "Enter")
        first_prompt = ""
        deadline = time.time() + 7
        while time.time() < deadline:
            time.sleep(0.1)
            first_prompt = runtime.capture(session, out_dir / f"{side}-first-prompt.sgr.txt")
            if "Permission Required" in first_prompt:
                break
        time.sleep(0.75)
        runtime.tmux("send-keys", "-t", session, "Right")
        runtime.tmux("send-keys", "-t", session, "Enter")

        git_prompt = ""
        deadline = time.time() + 10
        while time.time() < deadline:
            time.sleep(0.15)
            git_prompt = runtime.capture(session, out_dir / f"{side}-git-prompt.sgr.txt")
            if agent_count(state) >= 3 and "Permission Required" in git_prompt:
                break
        time.sleep(0.5)
        git_prompt = runtime.capture(session, out_dir / f"{side}-git-prompt.sgr.txt")
        runtime.tmux("send-keys", "-t", session, "Enter")

        final = ""
        deadline = time.time() + 10
        while time.time() < deadline:
            time.sleep(0.15)
            final = runtime.capture(session, out_dir / f"{side}-final.sgr.txt")
            if "write-grant-complete" in final and " in " in final:
                break
        time.sleep(0.3)
        final = runtime.capture(session, out_dir / f"{side}-final.sgr.txt")
        return {
            "first_prompt_visible": "Permission Required" in first_prompt,
            "git_prompt_visible_after_project_grants": agent_count(state) >= 3 and "Permission Required" in git_prompt,
            "final_complete": "write-grant-complete" in final,
            "final_permission_open": "Permission Required" in final,
            "provider_requests": state["requests"],
            "agent_requests": agent_count(state),
            "payloads": [payload for payload in state["payloads"] if payload.get("tools")],
            "errors": state["errors"],
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def compare_stage(out_dir, stage):
    upstream = normalize_dynamic_placeholders((out_dir / f"upstream-{stage}.sgr.txt").read_text(errors="replace"))
    blood = normalize_dynamic_placeholders((out_dir / f"blood-{stage}.sgr.txt").read_text(errors="replace"))
    return compare_sgr_lines(upstream.splitlines(), blood.splitlines(), canonical=True, normalize_placeholders=True)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-downloadgrant").resolve()
    out_dir = pathlib.Path("docs/ux/write-grant-shape")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    state = {"requests": 0, "errors": [], "payloads": [], "post": None}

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

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    fixture = pathlib.Path("/tmp/crush-write-grant-shape-fixture")
    shutil.rmtree(fixture, ignore_errors=True)
    project = fixture / "project"
    (project / ".git/hooks").mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    results = {}
    try:
        for side, binary in (("upstream", upstream), ("blood", blood)):
            for relative in ("one.txt", "two.txt", ".git/hooks/run"):
                try:
                    (project / relative).unlink()
                except FileNotFoundError:
                    pass
            data = fixture / f"data-{side}"
            data.mkdir(parents=True, exist_ok=True)
            results[side] = run_side(side, binary, project, data, server.server_port, state, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(fixture, ignore_errors=True)
    up = results["upstream"]
    bl = results["blood"]
    wire_equal = up["payloads"] == bl["payloads"]
    stages = {stage: compare_stage(out_dir, stage) for stage in ("first-prompt", "git-prompt", "final")}
    comparisons = {
        "first_prompt_visible_both": up["first_prompt_visible"] and bl["first_prompt_visible"],
        "project_grant_covers_second_write": up["agent_requests"] == bl["agent_requests"] == 4,
        "git_file_prompts_again": up["git_prompt_visible_after_project_grants"] and bl["git_prompt_visible_after_project_grants"],
        "final_complete_both": up["final_complete"] and bl["final_complete"],
        "final_permission_closed": not up["final_permission_open"] and not bl["final_permission_open"],
        "request_counts_exact": up["provider_requests"] == bl["provider_requests"],
        "provider_wire_exact": wire_equal,
        "first_prompt_cell_sgr_exact": stages["first-prompt"]["rows"] == 0 and stages["first-prompt"]["cells"] == 0,
        "git_prompt_cell_sgr_exact": stages["git-prompt"]["rows"] == 0 and stages["git-prompt"]["cells"] == 0,
        "final_cell_sgr_exact": stages["final"]["rows"] == 0 and stages["final"]["cells"] == 0,
        "no_server_errors": not up["errors"] and not bl["errors"],
    }
    report = {
        "date": "2026-12-30",
        "purpose": "Prove upstream write session-grant shape: ordinary in-project writes share the project grant while .git files remain narrowed to exact files.",
        "method": "Paired real tmux sessions at 110x30 share one deterministic provider. The provider writes one.txt, then two.txt, then .git/hooks/run. The first prompt is granted for the session; the second write must autoapprove; the .git write must prompt again and is approved once. Canonical cell+SGR comparison covers both prompts and the final screen; complete provider wires are compared exactly.",
        "upstream_sha256": runtime.hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(blood.read_bytes()).hexdigest(),
        "results": {side: {k: v for k, v in value.items() if k != "payloads"} for side, value in results.items()},
        "stage_canonical": stages,
        "provider_wire_exact": wire_equal,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-write-grant-shape-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))


if __name__ == "__main__":
    main()
