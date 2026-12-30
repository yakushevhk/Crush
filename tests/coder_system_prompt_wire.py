#!/usr/bin/env python3
"""Paired wire proof for the compact coder system prompt in non-interactive runs."""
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


def make_project(root, port):
    project = root / "project"
    project.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic benchmark fixture\n\nNo external data.\n")
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }))
    return project


def run_one(binary, project, data):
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
    data = root / f"interactive-data-{side}"
    data.mkdir()
    global_data = root / f"interactive-global-{side}"
    global_data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"prompt{side}", global_data)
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


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: coder_system_prompt_wire.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="coderprompt-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    bp.BenchHandler.chat_payloads = []
    try:
        project = make_project(root, server.server_port)
        upstream_result, upstream_payloads = run_one(pathlib.Path(sys.argv[1]).resolve(), project, root / "data-upstream")
        blood_result, blood_payloads = run_one(pathlib.Path(sys.argv[2]).resolve(), project, root / "data-bloodxxx")
        upstream_interactive, upstream_interactive_error = run_interactive(pathlib.Path(sys.argv[1]).resolve(), "upstream", project, root)
        blood_interactive, blood_interactive_error = run_interactive(pathlib.Path(sys.argv[2]).resolve(), "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()

    upstream_system = upstream_payloads[0]["messages"][0].get("content", "") if upstream_payloads else ""
    blood_system = blood_payloads[0]["messages"][0].get("content", "") if blood_payloads else ""
    upstream_interactive_system = upstream_interactive[0]["messages"][0].get("content", "") if upstream_interactive else ""
    blood_interactive_system = blood_interactive[0]["messages"][0].get("content", "") if blood_interactive else ""
    structural = {
        "both_runs_succeed": upstream_result.returncode == 0 and blood_result.returncode == 0,
        "one_agent_payload_each": len(upstream_payloads) == 1 and len(blood_payloads) == 1,
        "system_prompt_exact": upstream_system == blood_system,
        "upstream_static_shape": upstream_system.startswith("You are Crush, a powerful AI Assistant that runs in the CLI.") and "<available_skills>" in upstream_system and "<project_context>" in upstream_system,
        "noninteractive_omits_interactive_tool_guidance": "ASK BEFORE DESTROYING AMBIGUOUS TARGETS" not in upstream_system and "WAIT FOR REPORTS BY ENDING YOUR TURN" not in upstream_system,
        "blood_static_shape": blood_system.startswith("You are Crush, a powerful AI Assistant that runs in the CLI.") and "<available_skills>" in blood_system and "<project_context>" in blood_system,
        "one_interactive_payload_each": len(upstream_interactive) == 1 and len(blood_interactive) == 1,
        "interactive_system_prompt_exact": upstream_interactive_system == blood_interactive_system,
        "interactive_includes_interactive_tool_guidance": "ASK BEFORE DESTROYING AMBIGUOUS TARGETS" in upstream_interactive_system and "WAIT FOR REPORTS BY ENDING YOUR TURN" in upstream_interactive_system,
    }
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "structural": structural,
        "system_prompt_length_upstream": len(upstream_system),
        "system_prompt_length_blood": len(blood_system),
        "system_prompt_sha256_upstream": hashlib.sha256(upstream_system.encode()).hexdigest(),
        "system_prompt_sha256_blood": hashlib.sha256(blood_system.encode()).hexdigest(),
        "interactive_system_prompt_length_upstream": len(upstream_interactive_system),
        "interactive_system_prompt_length_blood": len(blood_interactive_system),
        "interactive_system_prompt_sha256_upstream": hashlib.sha256(upstream_interactive_system.encode()).hexdigest(),
        "interactive_system_prompt_sha256_blood": hashlib.sha256(blood_interactive_system.encode()).hexdigest(),
        "interactive_errors": {"upstream": upstream_interactive_error, "blood": blood_interactive_error},
        "upstream_tool_names": [tool.get("function", {}).get("name") for tool in upstream_payloads[0].get("tools", [])] if upstream_payloads else [],
        "blood_tool_names": [tool.get("function", {}).get("name") for tool in blood_payloads[0].get("tools", [])] if blood_payloads else [],
        "tool_choice_upstream": upstream_payloads[0].get("tool_choice") if upstream_payloads else None,
        "tool_choice_blood": blood_payloads[0].get("tool_choice") if blood_payloads else None,
        "upstream_system_prompt": upstream_system,
        "blood_system_prompt": blood_system,
        "scope": "physical paired loopback proof at exact upstream SHA: one non-interactive crush run in the same synthetic non-git project with one AGENTS.md context file. Compares the complete first system message byte-for-byte in non-interactive CLI and fullscreen interactive modes, including compact prompt rules, environment, built-in skill XML, project context whitespace, working directory, platform, date, and mode-dependent question/async-subagent guidance. Tool catalog and tool_choice are recorded but deliberately not part of this scoped pass.",
        "known_gaps": [
            "full non-compact prompt mode is not implemented",
            "git branch/status/recent-commit injection is not implemented for git repositories",
            "user/project skill merging with built-in skill XML is not upstream-complete",
            "regular tool catalog schemas/count/order and tool_choice remain mismatched",
            "platform is currently hard-coded to linux rather than fully portable",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-system-prompt-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "structural_failed": sorted(k for k, v in structural.items() if not v), "system_equal": upstream_system == blood_system, "interactive_system_equal": upstream_interactive_system == blood_interactive_system, "lengths": [len(upstream_system), len(blood_system)], "interactive_lengths": [len(upstream_interactive_system), len(blood_interactive_system)]}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
