#!/usr/bin/env python3
"""Paired physical proof for non-bash permission dialog content types."""
import json, pathlib, shutil, sys, time, subprocess, threading, os, multiprocessing as mp
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_runtime_block_wire as runtime
from tui_permission_simple_scroll import simple_compare

UPSTREAM_SHA = runtime.UPSTREAM_SHA
OUTSIDE = pathlib.Path("/tmp/crush-permission-content-outside")
MCP_SERVER = r"""#!/usr/bin/env python3
import json, sys
for line in sys.stdin:
    try:
        req = json.loads(line)
    except Exception:
        continue
    method = req.get("method")
    rid = req.get("id")
    if method == "initialize":
        result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}, "serverInfo": {"name": "permission-mock", "version": "1"}}
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        result = {"tools": [{"name": "payload", "description": "Synthetic payload", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "number"}, "options": {"type": "object"}}}}]}
    elif method == "tools/call":
        result = {"content": [{"type": "text", "text": "payload-output"}], "isError": False}
    else:
        if rid is not None:
            print(json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}}), flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}), flush=True)
"""
CASES = {
    "fetch_read": {"tool": "fetch", "arguments": {"url": "https://example.com/articles?id=42", "format": "markdown", "timeout": 30}},
    "fetch_save": {"tool": "fetch", "arguments": {"url": "https://example.com/file.txt", "file_path": "nested/out.txt", "timeout": 45}},
    "view_outside": {"tool": "view", "arguments": {"file_path": "/tmp/crush-permission-content-outside/secret.txt", "offset": 2, "limit": 7}},
    "ls_outside": {"tool": "ls", "arguments": {"path": "/tmp/crush-permission-content-outside", "ignore": ["*.log", "cache*"], "depth": 2}},
    "agentic_fetch_url": {"tool": "agentic_fetch", "arguments": {"url": "https://example.com/reference?page=7", "prompt": "Extract the synthetic migration steps."}},
    "agentic_fetch_search": {"tool": "agentic_fetch", "arguments": {"prompt": "Find the synthetic Blood release notes."}},
    "mcp_json": {
        "tool": "mcp__permsrv__payload",
        "arguments": {"query": "release", "limit": 2, "options": {"include_body": True, "tags": ["alpha", "beta"]}},
        "config": {"mcp": {"permsrv": {"type": "stdio", "command": "python3", "args": ["mcp_server.py"], "timeout": 5}}},
        "write_mcp_server": True,
    },
    "custom_action": {
        "tool": "demo_review",
        "arguments": {"action": "comment", "number": "7", "body": "ship it"},
        "config": {"custom_tools": {"demo_review": {
            "description": "Review synthetic changes.",
            "actions": {
                "comment": {"description": "Comment on one item.", "command": "printf commented", "params": {"number": "Item number", "body": "Comment body"}, "required": ["number", "body"]},
                "view": {"description": "Show one item.", "command": "printf viewed", "skip_permission": True},
            },
        }}},
    },
    "custom_default": {
        "tool": "demo_deploy",
        "arguments": {"target": "staging", "count": 3, "note": "line one\nline two"},
        "config": {"custom_tools": {"demo_deploy": {
            "description": "Deploy the synthetic build.",
            "command": "printf deployed",
            "params": {"target": "Target environment", "count": "Replica count", "note": "Operator note"},
            "required": ["target"],
        }}},
    },
}


def one_case(args):
    case, side, binary, fixture_root, out_dir = args
    spec = CASES[case]
    tool, arguments = spec["tool"], spec["arguments"]
    root = fixture_root / f"{side}-{case}"
    project = root / "project"
    data = root / "data"
    project.mkdir(parents=True)
    data.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    state = {"requests": 0, "errors": [], "payloads": []}
    call_id = f"{case}_call"

    def chunks(payload):
        tool_results = {str(message.get("tool_call_id", "")) for message in payload.get("messages", []) if message.get("role") == "tool"}
        if payload.get("tools") and call_id not in tool_results:
            return [
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": tool, "arguments": json.dumps(arguments, separators=(",", ":"))}}]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        return [
            {"choices": [{"delta": {"role": "assistant", "content": "content-complete"}}]},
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
                body = "".join("data: " + json.dumps(item, separators=(",", ":")) + "\n\n" for item in chunks(payload)) + "data: [DONE]\n\n"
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
    if spec.get("write_mcp_server"):
        (project / "mcp_server.py").write_text(MCP_SERVER)
    project_config = {
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }
    project_config.update(spec.get("config", {}))
    (project / "crush.json").write_text(json.dumps(project_config))
    session = f"crush-permcontent-{side}-{case}-{os.getpid()}"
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
        prompt = ""
        while time.time() < deadline:
            time.sleep(0.1)
            prompt = runtime.capture(session, out_dir / f"{side}-{case}-initial.sgr.txt")
            if "Permission Required" in prompt:
                break
        time.sleep(0.5)
        prompt = runtime.capture(session, out_dir / f"{side}-{case}-initial.sgr.txt")
        return case, side, {
            "prompt_visible": "Permission Required" in prompt,
            "provider_requests": state["requests"],
            "errors": state["errors"],
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)


def compare_case(out_dir, case):
    # Copy the case-specific captures to the simple comparator's expected
    # stage naming in memory-efficient temporary hardlinks.
    # The comparator is small and pure, so reproduce its invocation by using
    # a temporary directory per case with symlink names.
    tmp = out_dir / f"compare-{case}"
    tmp.mkdir(exist_ok=True)
    for side in ("upstream", "blood"):
        for ext in ("sgr.txt", "sgr.plain.txt"):
            src = out_dir / f"{side}-{case}-initial.{ext}"
            dst = tmp / f"{side}-initial.{ext}"
            if dst.exists(): dst.unlink()
            dst.hardlink_to(src)
    return simple_compare(tmp, "initial")


def main():
    upstream = str(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve())
    blood = str(pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-nonbash").resolve())
    out_dir = pathlib.Path("docs/ux/permission-content-types")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    fixture_root = pathlib.Path("/tmp/crush-permission-content-fixture")
    shutil.rmtree(fixture_root, ignore_errors=True)
    fixture_root.mkdir()
    shutil.rmtree(OUTSIDE, ignore_errors=True)
    OUTSIDE.mkdir(parents=True)
    (OUTSIDE / "secret.txt").write_text("one\ntwo\nthree\nfour\nfive\n")
    (OUTSIDE / "cache-file").write_text("cache\n")
    try:
        specs = [(case, side, binary, fixture_root, out_dir) for case in CASES for side, binary in (("upstream", upstream), ("blood", blood))]
        with mp.Pool(4) as pool:
            pairs = pool.map(one_case, specs)
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
        shutil.rmtree(OUTSIDE, ignore_errors=True)
    results = {}
    for case, side, result in pairs:
        results.setdefault(case, {})[side] = result
    cases = {}
    for case in CASES:
        compare = compare_case(out_dir, case)
        up = results[case]["upstream"]
        bl = results[case]["blood"]
        comparisons = {
            "prompt_visible_exact": up["prompt_visible"] and bl["prompt_visible"],
            "cell_sgr_exact": compare["rows"] == 0 and compare["cells"] == 0,
            "provider_request_count_exact": up["provider_requests"] == bl["provider_requests"] and up["provider_requests"] > 0,
            "no_server_errors": not up["errors"] and not bl["errors"],
        }
        cases[case] = {"upstream": up, "blood": bl, "canonical": compare, "comparisons": comparisons, "passed": all(comparisons.values())}
    report = {
        "date": "2026-12-30",
        "purpose": "Prove non-bash permission dialog headers, content panels, and session-button labels against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 110x30 with deterministic mock providers. Cases cover fetch URL content and site-qualified session label, fetch-with-file_path rendered as the retired download permission shape, outside-file view metadata, outside-directory ls metadata including ignore patterns, agentic-fetch URL/search prompt content, and shell-backed custom tools using upstream default permission summary/details, including an action-specific invocation. Dialogs remain pending and sessions are killed; execution/network behavior is outside this visual/content proof.",
        "upstream_sha256": runtime.hashlib.sha256(pathlib.Path(upstream).read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(pathlib.Path(blood).read_bytes()).hexdigest(),
        "cases": cases,
        "passed": all(case["passed"] for case in cases.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-permission-content-types-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [f"{name}.{key}" for name, case in cases.items() for key, value in case["comparisons"].items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
