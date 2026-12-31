#!/usr/bin/env python3
"""Paired agentic_fetch nested redirect-following proof."""
import json, os, pathlib, re, shlex, shutil, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_runtime_block_wire as runtime
from cell_sgr_compare import compare_sgr_lines
from visual_permission_parity import normalize_dynamic_placeholders


def payload_classes(payloads):
    outer_initial = None
    subagent = None
    outer_final = None
    title = None
    for payload in payloads:
        messages = payload.get("messages", [])
        system = messages[0].get("content", "") if messages else ""
        tool_results = [m.get("tool_call_id", "") for m in messages if m.get("role") == "tool"]
        if not payload.get("tools"):
            title = payload
        elif "web content analysis agent" in system:
            subagent = payload
        elif tool_results:
            outer_final = payload
        elif outer_initial is None:
            outer_initial = payload
    return {"title": title, "outer_initial": outer_initial, "subagent": subagent, "outer_final": outer_final}


def normalize_payload(value, fixture, side):
    text = json.dumps(value, sort_keys=True, separators=(",", ":"))
    text = re.sub(re.escape(str(fixture / f"data-{side}")) + r"/crush-fetch-[^\"\\]+", "<FETCH_TMP>", text)
    return text


def normalize_capture(text):
    return normalize_dynamic_placeholders(text)


def run_side(side, binary, project, data, server_port, state, out_dir):
    hosts_file = state.get("hosts_file", "")
    state.clear()
    state.update({"requests": 0, "errors": [], "payloads": [], "gets": [], "hosts_file": hosts_file})

    def chunks(payload):
        messages = payload.get("messages", [])
        system = messages[0].get("content", "") if messages else ""
        tool_results = [m.get("tool_call_id", "") for m in messages if m.get("role") == "tool"]
        if payload.get("tools") and "agentic-1" in tool_results:
            return [
                {"choices": [{"delta": {"role": "assistant", "content": "agentic-outer-complete"}}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
            ]
        if payload.get("tools") and "web content analysis agent" in system:
            def call(call_id, path):
                args = {"url": f"http://127.0.0.1:{server_port}{path}"}
                return [
                    {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": "web_fetch", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                    {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
                ]
            if "webfetch-missing" in tool_results:
                return [
                    {"choices": [{"delta": {"role": "assistant", "content": "analysis answer\n\n## Sources\n- http://example.test/page"}}]},
                    {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 2, "completion_tokens": 2}},
                ]
            if "webfetch-loop" in tool_results:
                return call("webfetch-missing", "/missing-location")
            if "webfetch-boundary10" in tool_results:
                return call("webfetch-loop", "/loop")
            if "webfetch-boundary9" in tool_results:
                return call("webfetch-boundary10", "/h10-1")
            if "webfetch-chain" in tool_results:
                return call("webfetch-boundary9", "/h9-1")
            if "webfetch-redirect-metadata" in tool_results:
                return call("webfetch-chain", "/chain1")
            if "webfetch-redirect" in tool_results:
                return call("webfetch-redirect-metadata", "/redirect-metadata")
            return call("webfetch-redirect", "/redirect")
        if payload.get("tools"):
            args = {"url": f"http://127.0.0.1:{server_port}/page", "prompt": "analyze synthetic page"}
            return [
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "agentic-1", "type": "function", "function": {"name": "agentic_fetch", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        return [
            {"choices": [{"delta": {"role": "assistant", "content": "synthetic title"}}]},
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
    session = f"crush-agentic-fetch-{side}-{os.getpid()}"
    try:
        wrapper = data / f"wrapped-{side}.sh"
        env_prefix = "TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost" if side == "upstream" else "TERM=xterm-256color CRUSH_TUI=1"
        args = f"--cwd {shlex.quote(str(project))} --data-dir {shlex.quote(str(data))}" + ("" if side == "upstream" else " --normal interactive")
        wrapper.write_text("\n".join([
            "#!/bin/sh",
            f"mount --bind {shlex.quote(state['hosts_file'])} /etc/hosts || exit 1",
            f"cd {shlex.quote(str(project))} || exit 1",
            f"exec env {env_prefix} {shlex.quote(str(binary))} {args}",
            "",
        ]))
        wrapper.chmod(0o755)
        shell = f"unshare -Urm sh {shlex.quote(str(wrapper))}"
        runtime.tmux("new-session", "-d", "-s", session, "-x", "110", "-y", "30", shell + "; sleep 3600")
        time.sleep(2)
        runtime.tmux("send-keys", "-t", session, "go")
        runtime.tmux("send-keys", "-t", session, "Enter")
        prompt = ""
        deadline = time.time() + 8
        while time.time() < deadline:
            time.sleep(0.1)
            prompt = runtime.capture(session, out_dir / f"{side}-permission.sgr.txt")
            if "Permission Required" in prompt:
                break
        time.sleep(0.75)
        runtime.tmux("send-keys", "-t", session, "Enter")
        final = ""
        deadline = time.time() + 16
        while time.time() < deadline:
            time.sleep(0.2)
            final = runtime.capture(session, out_dir / f"{side}-final.sgr.txt")
            if "agentic-outer-complete" in final and " in " in final:
                break
        time.sleep(0.4)
        final = runtime.capture(session, out_dir / f"{side}-final.sgr.txt")
        classes = payload_classes(state["payloads"])
        return {
            "permission_visible": "Permission Required" in prompt,
            "final_complete": "agentic-outer-complete" in final,
            "final_permission_open": "Permission Required" in final,
            "provider_requests": state["requests"],
            "gets": list(state["gets"]),
            "classes": classes,
            "class_names": {key: value is not None for key, value in classes.items()},
            "errors": state["errors"],
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def compare_capture(out_dir, stage):
    upstream = normalize_capture((out_dir / f"upstream-{stage}.sgr.txt").read_text(errors="replace"))
    blood = normalize_capture((out_dir / f"blood-{stage}.sgr.txt").read_text(errors="replace"))
    return compare_sgr_lines(upstream.splitlines(), blood.splitlines(), canonical=True, normalize_placeholders=True)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-agentic").resolve()
    out_dir = pathlib.Path("docs/ux/agentic-fetch-redirect")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    state = {"requests": 0, "errors": [], "payloads": [], "gets": [], "post": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return
        daemon_threads = True
        block_on_close = False
        def do_GET(self):
            state["gets"].append(self.path)
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("location", "/target")
                self.send_header("content-length", "0")
                self.end_headers()
                return
            if self.path == "/redirect-metadata":
                self.send_response(302)
                self.send_header("location", "http://metadata.test/latest/meta-data")
                self.send_header("content-length", "0")
                self.end_headers()
                return
            boundary = re.fullmatch(r"/h(9|10)-(\d+)", self.path)
            if boundary:
                total = int(boundary.group(1)); index = int(boundary.group(2))
                if index <= total:
                    self.send_response(302)
                    self.send_header("location", f"/h{total}-{index + 1}")
                    self.send_header("content-length", "0")
                    self.end_headers()
                    return
                body = b"redirect target body"
                self.send_response(200)
                self.send_header("content-type", "text/plain")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/chain1":
                self.send_response(302)
                self.send_header("location", f"http://127.0.0.1:{server.server_port}/chain2")
                self.send_header("content-length", "0")
                self.end_headers()
                return
            if self.path == "/chain2":
                self.send_response(301)
                self.send_header("location", "/target")
                self.send_header("content-length", "0")
                self.end_headers()
                return
            if self.path == "/loop":
                self.send_response(302)
                self.send_header("location", "/loop")
                self.send_header("content-length", "0")
                self.end_headers()
                return
            if self.path == "/missing-location":
                self.send_response(302)
                self.send_header("content-length", "0")
                self.end_headers()
                return
            if self.path == "/target":
                body = b"redirect target body"
                self.send_response(200)
                self.send_header("content-type", "text/plain")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            body = b"<html><body>Synthetic alpha beta gamma</body></html>"
            self.send_response(200)
            self.send_header("content-type", "text/html")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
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
    fixture = pathlib.Path("/tmp/crush-agentic-fetch-redirect-fixture")
    shutil.rmtree(fixture, ignore_errors=True)
    project = fixture / "project"
    project.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    hosts = fixture / "hosts"
    hosts.write_text((pathlib.Path("/etc/hosts").read_text() + "\n169.254.169.254 metadata.test\n").replace("\n\n", "\n"))
    state["hosts_file"] = str(hosts)
    results = {}
    try:
        for side, binary in (("upstream", upstream), ("blood", blood)):
            data = fixture / f"data-{side}"
            data.mkdir(parents=True, exist_ok=True)
            results[side] = run_side(side, binary, project, data, server.server_port, state, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
    up = results["upstream"]
    bl = results["blood"]
    payload_equal = {}
    for cls in ("title", "outer_initial", "subagent", "outer_final"):
        if up["classes"][cls] is None or bl["classes"][cls] is None:
            payload_equal[cls] = False
        else:
            payload_equal[cls] = normalize_payload(up["classes"][cls], fixture, "upstream") == normalize_payload(bl["classes"][cls], fixture, "blood")
    captures = {stage: compare_capture(out_dir, stage) for stage in ("permission", "final")}
    comparisons = {
        "permission_visible_both": up["permission_visible"] and bl["permission_visible"],
        "redirect_sequence_exact": up["gets"] == bl["gets"] and up["gets"][:5] == ["/page", "/redirect", "/target", "/redirect-metadata", "/chain1"],
        "payload_classes_present": all(up["class_names"].values()) and all(bl["class_names"].values()),
        "title_wire_exact": payload_equal["title"],
        "outer_initial_wire_exact": payload_equal["outer_initial"],
        "subagent_wire_exact": payload_equal["subagent"],
        "outer_final_wire_exact": payload_equal["outer_final"],
        "final_complete_both": up["final_complete"] and bl["final_complete"],
        "final_permission_closed": not up["final_permission_open"] and not bl["final_permission_open"],
        "request_counts_exact": up["provider_requests"] == bl["provider_requests"],
        "permission_cell_sgr_exact": captures["permission"]["rows"] == 0 and captures["permission"]["cells"] == 0,
        "final_cell_sgr_exact": captures["final"]["rows"] == 0 and captures["final"]["cells"] == 0,
        "temporary_directories_removed": not list((fixture / "data-upstream").glob("crush-fetch-*")) and not list((fixture / "data-blood").glob("crush-fetch-*")),
        "no_server_errors": not up["errors"] and not bl["errors"],
    }
    report = {
        "date": "2026-12-31",
        "purpose": "Prove upstream-shaped nested web_fetch redirect following inside synchronous agentic_fetch.",
        "method": "Paired real tmux sessions at 110x30 share one deterministic loopback page/provider. The outer model calls agentic_fetch once; the web-analysis subagent is driven through a relative 302 redirect that must be followed to the final text page plus a second redirect to a hostname resolving to a cloud-metadata target that must be refused before any dial, then returns a fixed answer. Payloads are classified semantically and compared exactly after normalizing only the implementation-specific temporary crush-fetch directory path. Canonical cell+SGR comparison covers permission and final screens.",
        "upstream_sha256": runtime.hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(blood.read_bytes()).hexdigest(),
        "results": {side: {key: value for key, value in result.items() if key != "classes"} for side, result in results.items()},
        "payload_equal": payload_equal,
        "capture_canonical": captures,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    if not report["passed"]:
        debug = {}
        for cls in ("title", "outer_initial", "subagent", "outer_final"):
            if up["classes"][cls] is not None and bl["classes"][cls] is not None:
                debug[cls] = {
                    "upstream": json.loads(normalize_payload(up["classes"][cls], fixture, "upstream")),
                    "blood": json.loads(normalize_payload(bl["classes"][cls], fixture, "blood")),
                }
        (out_dir / "normalized-payload-debug.json").write_text(json.dumps(debug, indent=2, sort_keys=True) + "\n")
    artifact = pathlib.Path("docs/ux/tui-agentic-fetch-redirect-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    shutil.rmtree(fixture, ignore_errors=True)
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))


if __name__ == "__main__":
    main()
