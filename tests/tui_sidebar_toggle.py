#!/usr/bin/env python3
"""Paired physical proof for ctrl+b sidebar compact-mode lifecycle."""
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
import visual_parity as vp
from cell_sgr_compare import compare_sgr_lines


def tmux(*args):
    return subprocess.run(["tmux", *map(str, args)], capture_output=True, text=True)


def capture(session):
    return tmux("capture-pane", "-t", session, "-e", "-p").stdout


def plain(text):
    import re
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def launch(binary, label, project, data, global_data, session_name):
    env = "CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost" if label == "upstream" else "CRUSH_TUI=1"
    args = f"--cwd '{project}' --data-dir '{data}'" + ("" if label == "upstream" else " interactive") + " --yolo"
    cmd = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_GLOBAL_DATA='{global_data}' {env} '{binary}' {args}"
    subprocess.run(["tmux", "new-session", "-d", "-s", session_name, "-x", "120", "-y", "30", cmd], capture_output=True)


def run_side(binary, label, server, run_id):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"sidebar-toggle-{label}-"))
    project = root / "project"
    project.mkdir()
    (project / "AGENTS.md").write_text("# Synthetic sidebar fixture\n")
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }))
    data = root / "data"
    data.mkdir()
    global_data = root / "global"
    global_data.mkdir()
    session = f"sidebart{label}{run_id}{os.getpid()}"
    launch(binary, label, project, data, global_data, session)
    try:
        if not bp.wait_token(session, ":::", timeout=8)[0]:
            raise RuntimeError(f"{label} did not become ready")
        bp.type_prompt(session, "hello")
        if not bp.wait_token(session, "reply to", timeout=7)[0]:
            raise RuntimeError(f"{label} did not answer prompt")
        time.sleep(0.8)
        before = capture(session)
        bp.send(session, "C-b")
        time.sleep(1.0)
        after = capture(session)
        global_text = (global_data / "crush.json").read_text() if (global_data / "crush.json").exists() else ""
    finally:
        tmux("kill-session", "-t", session)

    # Restart against the same machine-owned global config and create a fresh
    # chat. The sidebar must stay hidden only because compact_mode persisted.
    session = f"sidebarr{label}{run_id}{os.getpid()}"
    launch(binary, label, project, data, global_data, session)
    try:
        if not bp.wait_token(session, ":::", timeout=8)[0]:
            raise RuntimeError(f"{label} restart did not become ready")
        bp.type_prompt(session, "hello")
        if not bp.wait_token(session, "reply to", timeout=7)[0]:
            raise RuntimeError(f"{label} restart did not answer prompt")
        time.sleep(0.8)
        restarted = capture(session)
    finally:
        tmux("kill-session", "-t", session)
    return {
        "before": before,
        "after": after,
        "restarted": restarted,
        "global_json": global_text,
    }


def main():
    upstream_binary = sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin"
    blood_binary = sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-dev5"
    server = ThreadingHTTPServer(("127.0.0.1", 0), vp.VisualHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    run_id = str(time.time_ns())[-8:]
    try:
        upstream = run_side(upstream_binary, "upstream", server, run_id)
        blood = run_side(blood_binary, "blood", server, run_id)
    finally:
        server.shutdown()

    comparisons = {}
    for key in ("before", "after", "restarted"):
        comparisons[key] = compare_sgr_lines(upstream[key].splitlines(), blood[key].splitlines(), canonical=True, normalize_placeholders=True)
        comparisons[key].pop("details", None)

    checks = {
        "global_json_exact": upstream["global_json"] == blood["global_json"] == '{"options":{"tui":{"compact_mode":true}}}',
        "upstream_after_hides_sidebar": "LSPs" not in plain(upstream["after"]) and "MCPs" not in plain(upstream["after"]),
        "blood_after_hides_sidebar": "LSPs" not in plain(blood["after"]) and "MCPs" not in plain(blood["after"]),
        "upstream_restart_hides_sidebar": "LSPs" not in plain(upstream["restarted"]) and "MCPs" not in plain(upstream["restarted"]),
        "blood_restart_hides_sidebar": "LSPs" not in plain(blood["restarted"]) and "MCPs" not in plain(blood["restarted"]),
        "upstream_after_advertises_ctrl_b": "ctrl+b" in plain(upstream["after"]),
        "blood_after_advertises_ctrl_b": "ctrl+b" in plain(blood["after"]),
    }
    artifact = {
        "upstream_binary": upstream_binary,
        "blood_binary": blood_binary,
        "terminal": "tmux 120x30",
        "checks": checks,
        "canonical_cell_sgr": comparisons,
        "global_json": {"upstream": upstream["global_json"], "blood": blood["global_json"]},
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-sidebar-toggle-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"artifact": str(out), "checks": checks, "canonical_cell_sgr": comparisons}, indent=2, sort_keys=True))
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
