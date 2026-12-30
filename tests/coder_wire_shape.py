#!/usr/bin/env python3
"""Paired whole-request wire proof for the default regular coder catalog."""
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_cli(binary, project, data):
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    before = len(bp.BenchHandler.chat_payloads)
    result = subprocess.run([str(binary), "--cwd", str(project), "--data-dir", str(data), "run", "-q", "hello"], cwd=project, env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    payloads = [payload for payload in bp.BenchHandler.chat_payloads[before:] if payload.get("tools")]
    return result, payloads


def run_interactive(binary, side, project, root):
    data = root / f"wire-interactive-data-{side}"
    data.mkdir()
    global_data = root / f"wire-interactive-global-{side}"
    global_data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"wire{side}", global_data)
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            return [], "TUI did not become usable"
        before = len(bp.BenchHandler.chat_payloads)
        bp.type_prompt(session, "hello")
        if not bp.wait_text(session, "bench-response", timeout=10)[0]:
            return [], "interactive response did not finish"
        time.sleep(0.2)
        return [payload for payload in bp.BenchHandler.chat_payloads[before:] if payload.get("tools")], ""
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def diff_paths(upstream, blood, path="$", limit=200):
    out = []
    def walk(a, b, p):
        if len(out) >= limit:
            return
        if type(a) is not type(b):
            out.append({"path": p, "upstream": repr(a)[:240], "blood": repr(b)[:240], "kind": "type"})
            return
        if isinstance(a, dict):
            for key in sorted(set(a) | set(b)):
                if key not in a:
                    out.append({"path": f"{p}.{key}", "upstream": "<missing>", "blood": repr(b[key])[:240], "kind": "missing-upstream"})
                elif key not in b:
                    out.append({"path": f"{p}.{key}", "upstream": repr(a[key])[:240], "blood": "<missing>", "kind": "missing-blood"})
                else:
                    walk(a[key], b[key], f"{p}.{key}")
        elif isinstance(a, list):
            if len(a) != len(b):
                out.append({"path": p, "upstream": f"list length {len(a)}", "blood": f"list length {len(b)}", "kind": "length"})
                return
            for index, (left, right) in enumerate(zip(a, b)):
                walk(left, right, f"{p}[{index}]")
        elif a != b:
            out.append({"path": p, "upstream": repr(a)[:240], "blood": repr(b)[:240], "kind": "value"})
    walk(upstream, blood, path)
    return out


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: coder_wire_shape.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="coderwire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    bp.BenchHandler.chat_payloads = []
    try:
        project = bp.make_project(root, server.server_port)
        upstream_result, upstream_cli = run_cli(pathlib.Path(sys.argv[1]).resolve(), project, root / "data-upstream-cli")
        blood_result, blood_cli = run_cli(pathlib.Path(sys.argv[2]).resolve(), project, root / "data-bloodxxx-cli")
        upstream_interactive, upstream_interactive_error = run_interactive(pathlib.Path(sys.argv[1]).resolve(), "upstream", project, root)
        blood_interactive, blood_interactive_error = run_interactive(pathlib.Path(sys.argv[2]).resolve(), "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()

    up_cli_payload = upstream_cli[0] if upstream_cli else {}
    blood_cli_payload = blood_cli[0] if blood_cli else {}
    up_tui_payload = upstream_interactive[0] if upstream_interactive else {}
    blood_tui_payload = blood_interactive[0] if blood_interactive else {}
    cli_diff = diff_paths(up_cli_payload, blood_cli_payload)
    tui_diff = diff_paths(up_tui_payload, blood_tui_payload)
    up_cli_tools = [tool.get("function", {}).get("name") for tool in up_cli_payload.get("tools", [])]
    blood_cli_tools = [tool.get("function", {}).get("name") for tool in blood_cli_payload.get("tools", [])]
    up_tui_tools = [tool.get("function", {}).get("name") for tool in up_tui_payload.get("tools", [])]
    blood_tui_tools = [tool.get("function", {}).get("name") for tool in blood_tui_payload.get("tools", [])]
    structural = {
        "cli_runs_succeed": upstream_result.returncode == 0 and blood_result.returncode == 0,
        "one_cli_payload_each": len(upstream_cli) == 1 and len(blood_cli) == 1,
        "one_interactive_payload_each": len(upstream_interactive) == 1 and len(blood_interactive) == 1,
        "cli_whole_request_exact": up_cli_payload == blood_cli_payload,
        "interactive_whole_request_exact": up_tui_payload == blood_tui_payload,
        "cli_tool_names_exact": up_cli_tools == blood_cli_tools,
        "interactive_tool_names_exact": up_tui_tools == blood_tui_tools,
        "tool_choice_auto_exact": up_cli_payload.get("tool_choice") == blood_cli_payload.get("tool_choice") == "auto" and up_tui_payload.get("tool_choice") == blood_tui_payload.get("tool_choice") == "auto",
        "interactive_catalog_has_async_subagents": all(name in blood_tui_tools for name in ["agent_dispatch", "agent_send", "agent_status", "agent_stop"]),
        "cli_catalog_has_sync_agent": blood_cli_tools[0] == "agent" if blood_cli_tools else False,
    }
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "structural": structural,
        "cli_diff": cli_diff,
        "interactive_diff": tui_diff,
        "interactive_errors": {"upstream": upstream_interactive_error, "blood": blood_interactive_error},
        "cli_tool_names_upstream": up_cli_tools,
        "cli_tool_names_blood": blood_cli_tools,
        "interactive_tool_names_upstream": up_tui_tools,
        "interactive_tool_names_blood": blood_tui_tools,
        "cli_payload_sha256_upstream": hashlib.sha256(json.dumps(up_cli_payload, sort_keys=True).encode()).hexdigest(),
        "cli_payload_sha256_blood": hashlib.sha256(json.dumps(blood_cli_payload, sort_keys=True).encode()).hexdigest(),
        "interactive_payload_sha256_upstream": hashlib.sha256(json.dumps(up_tui_payload, sort_keys=True).encode()).hexdigest(),
        "interactive_payload_sha256_blood": hashlib.sha256(json.dumps(blood_tui_payload, sort_keys=True).encode()).hexdigest(),
        "upstream_cli_payload": up_cli_payload,
        "blood_cli_payload": blood_cli_payload,
        "upstream_interactive_payload": up_tui_payload,
        "blood_interactive_payload": blood_tui_payload,
        "scope": "physical paired loopback proof at exact upstream SHA in one synthetic non-git project. Compares the complete first regular-coder chat-completion request byte content semantically as decoded JSON in both non-interactive CLI and fullscreen interactive modes: exact compact system prompt, reminder/user message shape including the CLI leading blank lines, tool count/order/names/descriptions/JSON schemas/strict false, tool_choice auto, stream flag, and other request fields. The simple hello fixture does not invoke the newly exposed tools.",
        "known_gaps": [
            "agent_dispatch/agent_send/agent_status/agent_stop asynchronous lifecycle is schema-visible but not implemented",
            "agentic_fetch, sourcegraph, and terminal execution are not implemented",
            "small-context compact omitted-tool filtering and opt-in LSP/MCP/custom tool ordering are not exact",
            "plan/read-only/subagent catalogs remain partial",
            "wire equality after real tool use depends on execution-result parity and remains open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-wire-shape-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "structural_failed": sorted(k for k, v in structural.items() if not v), "cli_equal": up_cli_payload == blood_cli_payload, "interactive_equal": up_tui_payload == blood_tui_payload, "cli_diff_count": len(cli_diff), "interactive_diff_count": len(tui_diff)}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
