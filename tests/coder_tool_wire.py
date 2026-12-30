#!/usr/bin/env python3
"""Paired post-tool wire proof for a safe bash command."""
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_one(binary, project, data):
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    before = len(bp.BenchHandler.chat_payloads)
    result = subprocess.run([str(binary), "--cwd", str(project), "--data-dir", str(data), "run", "-q", "tool0"], cwd=project, env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    payloads = [payload for payload in bp.BenchHandler.chat_payloads[before:] if payload.get("tools")]
    return result, payloads


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: coder_tool_wire.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="codertoolwire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    bp.BenchHandler.chat_payloads = []
    try:
        project = bp.make_project(root, server.server_port)
        upstream_result, upstream = run_one(pathlib.Path(sys.argv[1]).resolve(), project, root / "data-upstream")
        blood_result, blood = run_one(pathlib.Path(sys.argv[2]).resolve(), project, root / "data-bloodxxx")
    finally:
        server.shutdown()
        server.server_close()

    up_first = upstream[0] if upstream else {}
    blood_first = blood[0] if blood else {}
    up_second = upstream[1] if len(upstream) > 1 else {}
    blood_second = blood[1] if len(blood) > 1 else {}
    up_tool = next((message for message in up_second.get("messages", []) if message.get("role") == "tool"), {})
    blood_tool = next((message for message in blood_second.get("messages", []) if message.get("role") == "tool"), {})
    structural = {
        "both_runs_succeed": upstream_result.returncode == 0 and blood_result.returncode == 0,
        "two_payloads_each": len(upstream) == 2 and len(blood) == 2,
        "first_requests_exact": up_first == blood_first,
        "second_requests_exact": up_second == blood_second,
        "tool_result_exact": up_tool == blood_tool,
        "safe_printf_executes_without_permission": "tool-complete-0" in blood_tool.get("content", "") and "permission denied" not in blood_tool.get("content", ""),
        "cwd_framing_exact": blood_tool.get("content", "").endswith(f"<cwd>{project}</cwd>"),
        "assistant_tool_call_exact": up_second.get("messages", [])[3:4] == blood_second.get("messages", [])[3:4] if len(up_second.get("messages", [])) > 3 and len(blood_second.get("messages", [])) > 3 else False,
        "final_output_correct": "tool-final-0" in upstream_result.stdout and "tool-final-0" in blood_result.stdout,
    }
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "structural": structural,
        "upstream_second_payload": up_second,
        "blood_second_payload": blood_second,
        "stdout": {"upstream": upstream_result.stdout, "blood": blood_result.stdout},
        "stderr": {"upstream": upstream_result.stderr[-1000:], "blood": blood_result.stderr[-1000:]},
        "scope": "physical paired loopback proof at exact upstream SHA in one synthetic non-git project. The mock provider first emits one bash tool call for the read-only printf command, then both agents execute it in normal mode and send the continuation request. Compares the complete first and second chat-completion requests as decoded JSON, including assistant tool-call serialization, tool role/tool_call_id, exact output text, cwd framing, compact system prompt, and regular catalog. stdin is /dev/null so piped-stdin composition is outside scope.",
        "known_gaps": [
            "the shell analyzer is still a narrow safe-command subset rather than upstream shell AST semantics",
            "other tools, tool errors, parallel tool calls, streaming tool events, permission dialog execution, and restored-session wire shapes remain open",
            "agentic_fetch/sourcegraph/terminal/async subagent execution remains unimplemented",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-tool-wire-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "structural_failed": sorted(k for k, v in structural.items() if not v), "second_equal": up_second == blood_second}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
