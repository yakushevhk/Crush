#!/usr/bin/env python3
"""Paired large-page agentic_fetch view-only-reader spill-file wire proof."""
import json, os, pathlib, re, shutil, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_runtime_block_wire as runtime
from cell_sgr_compare import compare_sgr_lines
from tui_agentic_fetch_url import payload_classes, normalize_payload

INNER_PAGE = r'{"id":9007199254740993,"value":0.1234567890123456789,"z":1,"a":2,"nested":{"s":"\u00e9","html":"<b>&</b>"}}'
PAGE = "".join(f"synthetic-line-{i:03d}-" + "x" * 79 + "\n" for i in range(600))


def run_side(side, binary, project, data, server_port, state):
    state.clear()
    state.update({"requests": 0, "errors": [], "payloads": [], "gets": []})

    def chunks(payload):
        messages = payload.get("messages", [])
        system = messages[0].get("content", "") if messages else ""
        tool_results = [m.get("tool_call_id", "") for m in messages if m.get("role") == "tool"]
        if payload.get("tools") and "agentic-viewonly" in tool_results:
            return [
                {"choices": [{"delta": {"role": "assistant", "content": "large-outer-complete"}}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
            ]
        if payload.get("tools") and "web content analysis agent" in system:
            if "webfetch-refused" in tool_results:
                return [
                    {"choices": [{"delta": {"role": "assistant", "content": "large analysis answer\n\n## Sources\n- http://example.test/large"}}]},
                    {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 2, "completion_tokens": 2}},
                ]
            if "webfetch-badutf" in tool_results:
                args = {"url": "http://127.0.0.1:1/refused"}
                return [
                    {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "webfetch-refused", "type": "function", "function": {"name": "web_fetch", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                    {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
                ]
            if "webfetch-missing" in tool_results:
                args = {"url": f"http://127.0.0.1:{server_port}/badutf"}
                return [
                    {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "webfetch-badutf", "type": "function", "function": {"name": "web_fetch", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                    {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
                ]
            if "view-overflow" in tool_results:
                args = {"url": f"http://127.0.0.1:{server_port}/missing"}
                return [
                    {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "webfetch-missing", "type": "function", "function": {"name": "web_fetch", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                    {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
                ]
            if "webfetch-overflow" in tool_results:
                content = next((m.get("content", "") for m in messages if m.get("role") == "tool" and m.get("tool_call_id") == "webfetch-overflow"), "")
                match = re.search(r"saved to: (\S+)", content)
                if not match:
                    raise RuntimeError("overflow result did not contain a spill path")
                args = {"file_path": match.group(1), "limit": 10, "offset": 52425}
                return [
                    {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "view-overflow", "type": "function", "function": {"name": "view", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                    {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
                ]
            if "webfetch-large" in tool_results:
                args = {"url": f"http://127.0.0.1:{server_port}/overflow"}
                return [
                    {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "webfetch-overflow", "type": "function", "function": {"name": "web_fetch", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                    {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
                ]
            if "webfetch-inner" in tool_results:
                args = {"url": f"http://127.0.0.1:{server_port}/large2"}
                return [
                    {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "webfetch-large", "type": "function", "function": {"name": "web_fetch", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                    {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
                ]
            if "view-large" in tool_results:
                args = {"url": f"http://127.0.0.1:{server_port}/inner"}
                return [
                    {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "webfetch-inner", "type": "function", "function": {"name": "web_fetch", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                    {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
                ]
                return [
                    {"choices": [{"delta": {"role": "assistant", "content": "large analysis answer\n\n## Sources\n- http://example.test/large"}}]},
                    {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 2, "completion_tokens": 2}},
                ]
            user = messages[-1].get("content", "")
            match = re.search(r"saved to: (\S+)", user)
            if not match:
                raise RuntimeError("large-page prompt did not contain a spill path")
            args = {"file_path": match.group(1), "limit": 3, "offset": 0}
            return [
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "view-large", "type": "function", "function": {"name": "view", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        if payload.get("tools"):
            args = {"url": f"http://127.0.0.1:{server_port}/large", "prompt": "analyze large synthetic page"}
            return [
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "agentic-viewonly", "type": "function", "function": {"name": "agentic_fetch", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        return [
            {"choices": [{"delta": {"role": "assistant", "content": "synthetic title"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
        ]

    def post(handler, payload):
        state["requests"] += 1
        state["payloads"].append(payload)
        try:
            body = "".join("data: " + json.dumps(item, separators=(",", ":")) + "\n\n" for item in chunks(payload)) + "data: [DONE]\n\n"
            encoded = body.encode()
            handler.send_response(200)
            handler.send_header("content-type", "text/event-stream")
            handler.send_header("content-length", str(len(encoded)))
            handler.end_headers()
            handler.wfile.write(encoded)
        except Exception as exc:
            state["errors"].append(str(exc))
            raise

    state["post"] = post
    config = {
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        "options": {"disabled_tools": ["grep"]},
    }
    (project / "crush.json").write_text(json.dumps(config))
    session = f"crush-agentic-viewonly-{side}-{os.getpid()}"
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
        while time.time() < deadline:
            time.sleep(0.1)
            if "Permission Required" in runtime.capture(session, pathlib.Path("/tmp") / f"{session}-permission.sgr.txt"):
                break
        time.sleep(0.75)
        runtime.tmux("send-keys", "-t", session, "Enter")
        final = ""
        deadline = time.time() + 20
        while time.time() < deadline:
            time.sleep(0.2)
            final_path = pathlib.Path("/tmp") / f"{session}-final.sgr.txt"
            final = runtime.capture(session, final_path)
            if "large-outer-complete" in final and " in " in final:
                break
        final_sgr = final_path.read_text() if final_path.exists() else ""
        classes = payload_classes(state["payloads"])
        # payload_classes keeps one subagent payload; collect every round separately.
        subagent_payloads = [p for p in state["payloads"] if p.get("tools") and p.get("messages") and "web content analysis agent" in p["messages"][0].get("content", "")]
        return {
            "final_complete": "large-outer-complete" in final,
            "provider_requests": state["requests"],
            "gets": list(state["gets"]),
            "outer_initial": classes["outer_initial"],
            "outer_final": classes["outer_final"],
            "subagent_payloads": subagent_payloads,
            "errors": state["errors"],
            "final_sgr": final_sgr,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-agentic").resolve()
    state = {"requests": 0, "errors": [], "payloads": [], "gets": [], "post": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return
        def do_GET(self):
            state["gets"].append(self.path)
            body = b"bad\xffutf" if self.path == "/badutf" else ((b"x" * 98 + b"\n") * 52430 + b"too much") if self.path == "/overflow" else (INNER_PAGE if self.path == "/inner" else PAGE).encode()
            self.send_response(500 if self.path == "/missing" else 200)
            self.send_header("content-type", "application/json" if self.path == "/inner" else "text/plain; charset=utf-8")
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
    fixture = pathlib.Path("/tmp/crush-agentic-viewonly-fixture")
    shutil.rmtree(fixture, ignore_errors=True)
    project = fixture / "project"
    project.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    results = {}
    try:
        for side, binary in (("upstream", upstream), ("blood", blood)):
            data = fixture / f"data-{side}"
            data.mkdir(parents=True, exist_ok=True)
            results[side] = run_side(side, binary, project, data, server.server_port, state)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
    up = results["upstream"]
    bl = results["blood"]

    def norm(value, side):
        return normalize_payload(value, fixture, side)

    wire_pairs = {
        "outer_initial": (up["outer_initial"], bl["outer_initial"]),
        "outer_final": (up["outer_final"], bl["outer_final"]),
    }
    for index in range(max(len(up["subagent_payloads"]), len(bl["subagent_payloads"]))):
        wire_pairs[f"subagent_{index}"] = (
            up["subagent_payloads"][index] if index < len(up["subagent_payloads"]) else None,
            bl["subagent_payloads"][index] if index < len(bl["subagent_payloads"]) else None,
        )
    wire_equal = {}
    for name, (left, right) in wire_pairs.items():
        wire_equal[name] = left is not None and right is not None and norm(left, "upstream") == norm(right, "blood")
    def normalized_capture(text):
        text = re.sub(r"data-(?:upstream|blood)", "data-SIDE", text)
        text = re.sub(r"crush-fetch-[^\x1b\s]*", "crush-fetch-NORMALIZED", text)
        return text.splitlines()

    def final_duration(text):
        plain = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)
        match = re.search(r" in (\d+)s •", plain)
        return int(match.group(1)) if match else None

    capture_final = compare_sgr_lines(normalized_capture(up["final_sgr"]), normalized_capture(bl["final_sgr"]), canonical=True, normalize_placeholders=True)
    comparisons = {
        "page_fetched_once_each": up["gets"] == ["/large", "/inner", "/large2", "/overflow", "/missing", "/badutf"] and bl["gets"] == ["/large", "/inner", "/large2", "/overflow", "/missing", "/badutf"],
        "nine_subagent_requests_each": len(up["subagent_payloads"]) == 9 and len(bl["subagent_payloads"]) == 9,
        "wire_exact": all(wire_equal.values()),
        "final_cell_sgr_exact": capture_final["rows"] == 0 and capture_final["cells"] == 0,
        "final_complete_both": up["final_complete"] and bl["final_complete"],
        "request_counts_exact": up["provider_requests"] == bl["provider_requests"],
        "temporary_directories_removed": not list((fixture / "data-upstream").glob("crush-fetch-*")) and not list((fixture / "data-blood").glob("crush-fetch-*")),
        "no_server_errors": not up["errors"] and not bl["errors"],
    }
    report = {
        "date": "2026-12-31",
        "purpose": "Prove upstream-shaped large-page agentic_fetch spill-file delegation when view is available but grep is disabled.",
        "method": "Paired real tmux sessions share one deterministic loopback text page larger than 50000 bytes. With grep disabled, the web-analysis subagent is driven to view the saved spill path, fetch precise-number JSON, large, and HTTP-500, 5MiB-overflow, invalid-UTF8, and connection-refused inner pages with web_fetch, then answer. Complete payloads are compared exactly after normalizing only the implementation-specific crush-fetch temporary path. Canonical cell+SGR visual parity includes the resulting eight nested-tool tree rows; wall-clock duration is reported separately rather than normalized away.",
        "page_bytes": len(PAGE.encode()),
        "overflow_response_bytes": 52430 * 100 + 8,
        "upstream_fetch_read_limit_bytes": 5 * 1024 * 1024,
        "upstream_final_turn_duration_seconds": final_duration(up["final_sgr"]),
        "blood_final_turn_duration_seconds": final_duration(bl["final_sgr"]),
        "upstream_sha256": runtime.hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(blood.read_bytes()).hexdigest(),
        "wire_equal": wire_equal,
        "capture_final_canonical": capture_final,
        "results": {side: {key: value for key, value in result.items() if key not in ("outer_initial", "outer_final", "subagent_payloads", "final_sgr")} for side, result in results.items()},
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    if not report["passed"]:
        debug = {name: {"upstream": json.loads(norm(left, "upstream")) if left is not None else None, "blood": json.loads(norm(right, "blood")) if right is not None else None} for name, (left, right) in wire_pairs.items()}
        pathlib.Path("docs/ux/tui-agentic-fetch-viewonly-debug.json").write_text(json.dumps(debug, indent=2, sort_keys=True) + "\n")
    artifact = pathlib.Path("docs/ux/tui-agentic-fetch-viewonly-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    shutil.rmtree(fixture, ignore_errors=True)
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value], "wire_failed": [key for key, value in wire_equal.items() if not value]}))


if __name__ == "__main__":
    main()
