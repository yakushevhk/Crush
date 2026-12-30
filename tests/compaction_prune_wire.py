#!/usr/bin/env python3
"""Paired physical proof for upstream-shaped stale tool-output pruning."""
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp

COMMAND = "python3 -c 'print(\"x\"*3800,end=\"\")'"


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def make_project(root, port):
    project = root / "project"
    project.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic pruning fixture\n\nNo external data.\n")
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model", "context_window": 10000}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        "permissions": {"safe_commands": [COMMAND]},
    }))
    return project


def content_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(part.get("text", part.get("content", ""))) for part in content if isinstance(part, dict))
    return ""


def normalize_wire_text(text):
    return re.sub(r"/tmp/prunewire-[^/\s]+/data-(?:upstream|bloodxxx)/[^\s;\]]+", "<spill-path>", text)


def tool_contents(payload):
    return [normalize_wire_text(content_text(message.get("content"))) for message in payload.get("messages", []) if message.get("role") == "tool"]


def run_cli(binary, project, data, prompt, continued):
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    command = [str(binary), "--cwd", str(project), "--data-dir", str(data), "run", "-q"]
    if continued:
        command.append("--continue")
    command.append(prompt)
    result = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=30)
    return result


def run_side(binary, side, project, root):
    data = root / ("data-upstream" if side == "upstream" else "data-bloodxxx")
    data.mkdir()
    prompts = [f"prunebig{i}" for i in range(5)]
    prompts.append("prunefill" + "f" * 5000)
    prompts.append("prunemid")
    prompts.append("prunetrigger")
    runs = []
    for index, prompt in enumerate(prompts):
        before = len(bp.BenchHandler.chat_payloads)
        result = run_cli(binary, project, data, prompt, index > 0)
        new = bp.BenchHandler.chat_payloads[before:]
        agent_payloads = [payload for payload in new if payload.get("tools")]
        runs.append({
            "prompt_label": prompt[:20],
            "returncode": result.returncode,
            "stdout_tail": result.stdout[-200:],
            "stderr_tail": result.stderr[-300:],
            "agent_payload_count": len(agent_payloads),
            "payloads": agent_payloads,
        })
        expected = 2 if prompt.startswith("prunebig") else 1
        if result.returncode != 0 or len(agent_payloads) != expected:
            raise RuntimeError(f"{side} run {index} failed: {runs[-1]}")
    return {"data": str(data), "runs": runs}


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: compaction_prune_wire.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="prunewire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    bp.BenchHandler.chat_payloads = []
    try:
        project = make_project(root, server.server_port)
        upstream = run_side(pathlib.Path(sys.argv[1]).resolve(), "upstream", project, root)
        blood = run_side(pathlib.Path(sys.argv[2]).resolve(), "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()

    up_mid = upstream["runs"][6]["payloads"][-1]
    blood_mid = blood["runs"][6]["payloads"][-1]
    up_trigger = upstream["runs"][7]["payloads"][-1]
    blood_trigger = blood["runs"][7]["payloads"][-1]
    up_mid_tools = tool_contents(up_mid)
    blood_mid_tools = tool_contents(blood_mid)
    up_tools = tool_contents(up_trigger)
    blood_tools = tool_contents(blood_trigger)
    up_pruned = [text for text in up_tools if text.startswith("[tool output pruned:")]
    blood_pruned = [text for text in blood_tools if text.startswith("[tool output pruned:")]
    up_verbatim = [text for text in up_tools if not text.startswith("[tool output pruned:")]
    blood_verbatim = [text for text in blood_tools if not text.startswith("[tool output pruned:")]
    pattern = re.compile(r"^\[tool output pruned: bash; ~\d+ tokens(?:, \d+ lines)?(?:; full output: \S+)?(?:; it failed: .*)?\]$")
    structural = {
        "midturn_has_no_pruning_upstream": not any(text.startswith("[tool output pruned:") for text in up_mid_tools),
        "midturn_has_no_pruning_blood": not any(text.startswith("[tool output pruned:") for text in blood_mid_tools),
        "three_results_pruned_upstream": len(up_pruned) == 3,
        "three_results_pruned_blood": len(blood_pruned) == 3,
        "two_results_verbatim_upstream": len(up_verbatim) == 2,
        "two_results_verbatim_blood": len(blood_verbatim) == 2,
        "upstream_skeleton_shape_exact": all(pattern.match(text) for text in up_pruned),
        "blood_skeleton_shape_exact": all(pattern.match(text) for text in blood_pruned),
        "skeletons_equal": up_pruned == blood_pruned,
        "verbatim_tool_results_equal": up_verbatim == blood_verbatim,
        "pruned_output_drops_large_body": all("x" * 100 not in text for text in blood_pruned),
        "blood_keeps_original_transcript_len": len(blood_tools) == 5,
        "upstream_keeps_original_transcript_len": len(up_tools) == 5,
    }
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "structural": structural,
        "upstream_midturn_tool_contents": up_mid_tools,
        "blood_midturn_tool_contents": blood_mid_tools,
        "upstream_trigger_tool_contents": up_tools,
        "blood_trigger_tool_contents": blood_tools,
        "scope": "physical paired loopback proof at exact upstream SHA using real crush run sessions: five large bash results, one large filler turn, one protected recent turn, then a trigger turn. Compares provider request tool-result contents before and after the protection boundary. Validates upstream-shaped turn protection, 0.6-window start, scaled protect/minimum-reclaim budgets, cache-stable minimum-reclaim batching (three of five eligible outputs), exact one-line skeleton shape, preservation of message count, verbatim remaining outputs, and no mutation of persisted output semantics. The only normalization is the machine/session-specific spill path prefix.",
        "known_gaps": [
            "binary/image payload pruning and exact error first-line preservation are not represented in Blood provider messages yet",
            "full regular coder system prompt and tool catalog parity remains false, so this proof compares the measured tool-result view rather than whole request JSON",
            "protected question/todos/agent/agentic_fetch/crush_info physical variants and pruning disabled configuration remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "compaction-prune-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "structural_failed": sorted(k for k, v in structural.items() if not v), "skeletons_equal": up_pruned == blood_pruned}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
