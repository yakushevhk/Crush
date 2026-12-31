#!/usr/bin/env python3
"""Paired approval lifecycle proof for MCP/custom default-permission tools."""
import json, os, pathlib, shutil, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_runtime_block_wire as runtime
from cell_sgr_compare import compare_sgr_lines
from visual_permission_parity import normalize_dynamic_placeholders
from tui_permission_content_types import MCP_SERVER

CASES = {
    "mcp_allow": {
        "tool": "mcp__permsrv__payload",
        "arguments": {"query": "release", "limit": 2, "options": {"include_body": True, "tags": ["alpha", "beta"]}},
        "config": {"mcp": {"permsrv": {"type": "stdio", "command": "python3", "args": ["mcp_server.py"], "timeout": 5}}},
        "write_mcp_server": True,
        "decision": "allow",
    },
    "custom_allow": {
        "tool": "demo_deploy",
        "arguments": {"target": "staging", "count": 3, "note": "First \u001b[31mline\nsecond\u0001 line"},
        "config": {"custom_tools": {"demo_deploy": {
            "description": "Deploy the synthetic build.",
            "command": "printf deployed",
            "params": {"target": "Target environment", "count": "Replica count", "note": "Operator note", "channel": "Release channel"},
            "required": ["target"],
            "title": "Deploy {{.target}}",
            "summary": "{{plural .count 2 \"replica\"}} on {{or .channel \"stable\"}}: \"{{truncate 20 .note}}\"",
        }}},
        "decision": "allow",
    },
    "mcp_deny": {
        "tool": "mcp__permsrv__payload",
        "arguments": {"query": "release", "limit": 2, "options": {"include_body": True, "tags": ["alpha", "beta"]}},
        "config": {"mcp": {"permsrv": {"type": "stdio", "command": "python3", "args": ["mcp_server.py"], "timeout": 5}}},
        "write_mcp_server": True,
        "decision": "deny",
    },
    "custom_deny": {
        "tool": "demo_deploy",
        "arguments": {"target": "staging", "count": 3, "note": "First \u001b[31mline\nsecond\u0001 line"},
        "config": {"custom_tools": {"demo_deploy": {
            "description": "Deploy the synthetic build.",
            "command": "printf deployed",
            "params": {"target": "Target environment", "count": "Replica count", "note": "Operator note", "channel": "Release channel"},
            "required": ["target"],
            "title": "Deploy {{.target}}",
            "summary": "{{plural .count 2 \"replica\"}} on {{or .channel \"stable\"}}: \"{{truncate 20 .note}}\"",
        }}},
        "decision": "deny",
    },
    "mcp_session": {
        "tool": "mcp__permsrv__payload",
        "arguments": {"query": "release", "limit": 2, "options": {"include_body": True, "tags": ["alpha", "beta"]}},
        "config": {"mcp": {"permsrv": {"type": "stdio", "command": "python3", "args": ["mcp_server.py"], "timeout": 5}}},
        "write_mcp_server": True,
        "decision": "session",
    },
    "custom_session": {
        "tool": "demo_deploy",
        "arguments": {"target": "staging", "count": 3, "note": "First \u001b[31mline\nsecond\u0001 line"},
        "config": {"custom_tools": {"demo_deploy": {
            "description": "Deploy the synthetic build.",
            "command": "printf deployed",
            "params": {"target": "Target environment", "count": "Replica count", "note": "Operator note", "channel": "Release channel"},
            "required": ["target"],
            "title": "Deploy {{.target}}",
            "summary": "{{plural .count 2 \"replica\"}} on {{or .channel \"stable\"}}: \"{{truncate 20 .note}}\"",
        }}},
        "decision": "session",
    },
}


def run_case(case, side, binary, project, data, out_dir):
    spec = CASES[case]
    if spec.get("write_mcp_server"):
        (project / "mcp_server.py").write_text(MCP_SERVER)
    state = {"requests": 0, "errors": [], "payloads": []}
    call_id = case + "_call"

    def chunks(payload):
        tool_results = [str(message.get("tool_call_id", "")) for message in payload.get("messages", []) if message.get("role") == "tool"]
        if payload.get("tools") and call_id not in tool_results:
            return [
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": spec["tool"], "arguments": json.dumps(spec["arguments"], separators=(",", ":"))}}]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        second_id = call_id + "_again"
        if spec["decision"] == "session" and payload.get("tools") and len(tool_results) == 1 and second_id not in tool_results:
            return [
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": second_id, "type": "function", "function": {"name": spec["tool"], "arguments": json.dumps(spec["arguments"], separators=(",", ":"))}}]}}]},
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
    config = {
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }
    config.update(spec.get("config", {}))
    (project / "crush.json").write_text(json.dumps(config))
    session = f"crush-permlife-{side}-{case}-{os.getpid()}"
    try:
        if side == "upstream":
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        runtime.tmux("new-session", "-d", "-s", session, "-x", "110", "-y", "30", shell + "; sleep 3600")
        time.sleep(2)
        runtime.tmux("send-keys", "-t", session, "go")
        runtime.tmux("send-keys", "-t", session, "Enter")
        deadline = time.time() + 6
        prompt = ""
        while time.time() < deadline:
            time.sleep(0.1)
            prompt = runtime.capture(session, out_dir / f"{side}-{case}-prompt.sgr.txt")
            if "Permission Required" in prompt:
                break
        time.sleep(0.75)
        prompt = runtime.capture(session, out_dir / f"{side}-{case}-prompt.sgr.txt")
        if spec["decision"] == "deny":
            runtime.tmux("send-keys", "-t", session, "Right")
            runtime.tmux("send-keys", "-t", session, "Right")
        elif spec["decision"] == "session":
            runtime.tmux("send-keys", "-t", session, "Right")
        runtime.tmux("send-keys", "-t", session, "Enter")
        final = ""
        deadline = time.time() + 8
        while time.time() < deadline:
            time.sleep(0.15)
            final = runtime.capture(session, out_dir / f"{side}-{case}-final.sgr.txt")
            if spec["decision"] == "deny":
                if "Permission Required" not in final and "Working" not in final and "Thinking" not in final and "Brrrrr" not in final and "Prrrrr" not in final:
                    break
            elif "content-complete" in final and " in " in final:
                break
        time.sleep(0.5)
        final = runtime.capture(session, out_dir / f"{side}-{case}-final.sgr.txt")
        return {
            "prompt_visible": "Permission Required" in prompt,
            "final_complete": "content-complete" in final,
            "final_permission_open": "Permission Required" in final,
            "provider_requests": state["requests"],
            "agent_requests": sum(1 for payload in state["payloads"] if payload.get("tools")),
            "payload_shapes": [{"tools": bool(payload.get("tools")), "messages": len(payload.get("messages", [])), "tool_messages": sum(1 for message in payload.get("messages", []) if message.get("role") == "tool")} for payload in state["payloads"]],
            "payloads": state["payloads"],
            "errors": state["errors"],
        }
    finally:
        (out_dir / f"{side}-{case}-payloads.json").write_text(json.dumps(state["payloads"], indent=2, sort_keys=True) + "\n")
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)


def compare_stage(out_dir, case, stage):
    upstream = normalize_dynamic_placeholders((out_dir / f"upstream-{case}-{stage}.sgr.txt").read_text(errors="replace"))
    blood = normalize_dynamic_placeholders((out_dir / f"blood-{case}-{stage}.sgr.txt").read_text(errors="replace"))
    return compare_sgr_lines(upstream.splitlines(), blood.splitlines(), canonical=True, normalize_placeholders=True)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-agenticperm").resolve()
    out_dir = pathlib.Path("docs/ux/permission-default-lifecycle")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    fixture = pathlib.Path("/tmp/crush-permission-default-lifecycle-fixture")
    shutil.rmtree(fixture, ignore_errors=True)
    project = fixture / "project"
    project.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    cases = {}
    try:
        for case in CASES:
            results = {}
            for side, binary in (("upstream", upstream), ("blood", blood)):
                data = fixture / f"data-{side}-{case}"
                data.mkdir(parents=True, exist_ok=True)
                results[side] = run_case(case, side, binary, project, data, out_dir)
            spec = CASES[case]
            prompt_cmp = compare_stage(out_dir, case, "prompt")
            final_cmp = compare_stage(out_dir, case, "final")
            up = results["upstream"]
            bl = results["blood"]
            up_agent_payloads = [payload for payload in up["payloads"] if payload.get("tools")]
            bl_agent_payloads = [payload for payload in bl["payloads"] if payload.get("tools")]
            wire_equal = len(up_agent_payloads) == len(bl_agent_payloads) and up_agent_payloads == bl_agent_payloads
            expected_agent_requests = 1 if spec["decision"] == "deny" else (3 if spec["decision"] == "session" else 2)
            expect_complete = spec["decision"] != "deny"
            comparisons = {
                "prompt_visible_exact": up["prompt_visible"] and bl["prompt_visible"],
                "prompt_cell_sgr_exact": prompt_cmp["rows"] == 0 and prompt_cmp["cells"] == 0,
                "final_complete_exact": (up["final_complete"] and bl["final_complete"]) if expect_complete else (not up["final_complete"] and not bl["final_complete"]),
                "final_permission_closed": not up["final_permission_open"] and not bl["final_permission_open"],
                "final_cell_sgr_exact": final_cmp["rows"] == 0 and final_cmp["cells"] == 0,
                "provider_request_count_exact": up["provider_requests"] == bl["provider_requests"] and up["agent_requests"] == bl["agent_requests"] == expected_agent_requests,
                "post_tool_wire_exact": wire_equal,
                "no_server_errors": not up["errors"] and not bl["errors"],
            }
            cases[case] = {"upstream": {k: v for k, v in up.items() if k != "payloads"}, "blood": {k: v for k, v in bl.items() if k != "payloads"}, "prompt_canonical": prompt_cmp, "final_canonical": final_cmp, "post_tool_wire_exact": wire_equal, "comparisons": comparisons, "passed": all(comparisons.values())}
    finally:
        shutil.rmtree(fixture, ignore_errors=True)
    report = {
        "date": "2026-12-30",
        "purpose": "Prove approval, denial, session-grant execution lifecycles, and custom display-template rendering for MCP/custom tools after upstream-shaped permission dialogs.",
        "method": "Paired real tmux sessions at 110x30 against the same project path. Each deterministic provider emits one fixed MCP/custom tool call; Enter accepts, session-grants, or denies the pending permission dialog depending on the case. Custom cases configure upstream display title/summary templates using plural, or, and truncate helpers plus multiline ANSI/control-bearing model input, so pending permission headlines exercise printable sanitization and final transcript headers exercise template rendering plus safe SGR color reflection. Decoded agent payloads are compared exactly and canonical cell+SGR comparison covers both pending and final screens. Only process-random placeholders, clock digits, and elapsed digits are normalized by the shared comparator.",
        "upstream_sha256": runtime.hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": cases,
        "passed": all(case["passed"] for case in cases.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-permission-default-lifecycle-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [f"{name}.{key}" for name, case in cases.items() for key, value in case["comparisons"].items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
