#!/usr/bin/env python3
"""Wire-level plan-mode safety proof against the deterministic mock provider."""

import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp

MUTATION_TOOLS = {"bash", "write", "edit", "job_output", "job_kill", "terminal"}


def run_one(binary, side, project, root):
    bp.BenchHandler.request_models = []
    bp.BenchHandler.request_count = 0
    bp.BenchHandler.agent_count = 0
    data = root / f"data-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"planwire{side}", global_data=root / f"global-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.send(session, "BTab")
        time.sleep(0.8 if side == "upstream" else 0.4)
        if "▼ PLAN" not in bp.capture(session):
            raise RuntimeError(f"{side} did not enter plan mode")
        bp.type_prompt(session, "hello")
        deadline = time.time() + 8
        while time.time() < deadline:
            if any(entry.get("has_tools") for entry in bp.BenchHandler.request_models):
                break
            time.sleep(0.05)
        time.sleep(0.3)
        agent_entries = [entry for entry in bp.BenchHandler.request_models if entry.get("has_tools")]
        if not agent_entries:
            raise RuntimeError(f"{side} made no tool-capable agent request")
        return agent_entries[-1]
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: plan_mode_wire.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="plan-wire-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_one(sys.argv[1], "upstream", project, root)
        blood = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()
    upstream_names = set(upstream.get("tool_names", []))
    blood_names = set(blood.get("tool_names", []))
    mutation_absent = not (upstream_names & MUTATION_TOOLS) and not (blood_names & MUTATION_TOOLS)
    plan_prompt = bool(upstream.get("system_has_plan_markers")) and bool(blood.get("system_has_plan_markers"))
    opt_in_hidden = "lsp_definition" not in blood_names and "lsp_rename" not in blood_names
    exact_tool_set = upstream_names == blood_names
    scoped_pass = mutation_absent and plan_prompt and opt_in_hidden
    artifact = {
        "passed": scoped_pass,
        "scope_passed": scoped_pass,
        "exact_tool_set": exact_tool_set,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "upstream_tool_names": sorted(upstream_names),
        "blood_tool_names": sorted(blood_names),
        "matches": {
            "mutation_tools_physically_absent": mutation_absent,
            "plan_prompt_markers_present": plan_prompt,
            "opt_in_lsp_tools_hidden_by_default": opt_in_hidden,
            "exact_tool_set": exact_tool_set,
        },
        "scope": "wire-level deterministic mock-provider comparison after shift+tab into plan mode: mutation/state-changing tools must be physically absent, the plan system prompt must carry CRUSH_PLAN markers, and opt-in LSP tools must stay hidden by default",
        "known_gaps": [
            "exact plan tool inventory does not match upstream: Blood still uses synchronous agent while upstream exposes agent_dispatch/agent_send/agent_status/agent_stop, upstream includes sourcegraph, and Blood does not yet implement the async subagent wire lifecycle or full plan handoff confirmation flow",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "plan-mode-wire-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": scoped_pass, "exact_tool_set": exact_tool_set, "matches": artifact["matches"]}))
    if not scoped_pass:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
