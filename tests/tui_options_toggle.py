#!/usr/bin/env python3
"""Paired physical proof for TUI transparency/mouse toggles and persisted labels."""
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import visual_parity as vp


def central_lines(capture, first_row=4, last_row=25, first_col=25, last_col=95):
    rows = capture.splitlines()
    return [row[first_col:last_col] for row in rows[first_row:last_row + 1]]


def plain(text):
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def tmux(*args):
    return subprocess.run(["tmux", *map(str, args)], capture_output=True, text=True)


def capture(session):
    return tmux("capture-pane", "-t", session, "-e", "-p").stdout


def mouse_flags(session):
    out = tmux("display-message", "-p", "-t", session, "#{mouse_any_flag} #{mouse_standard_flag} #{mouse_all_flag} #{mouse_button_flag} #{mouse_sgr_flag}").stdout.strip().split()
    keys = ("any", "standard", "all", "button", "sgr")
    return {key: value == "1" for key, value in zip(keys, out)}


def launch(binary, label, project, data, global_data, session_name):
    env = "CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost" if label == "upstream" else "CRUSH_TUI=1"
    args = f"--cwd '{project}' --data-dir '{data}'" + ("" if label == "upstream" else " interactive") + " --yolo"
    cmd = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_GLOBAL_DATA='{global_data}' {env} '{binary}' {args}"
    subprocess.run(["tmux", "new-session", "-d", "-s", session_name, "-x", "120", "-y", "30", cmd], capture_output=True)


def run_side(binary, label, server, run_id):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"tui-options-{label}-"))
    project = root / "project"
    project.mkdir()
    (project / "AGENTS.md").write_text("# Synthetic TUI options fixture\n")
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }))
    data = root / "data"
    data.mkdir()
    global_data = root / "global"
    global_data.mkdir()
    session = f"tuiopt{label}{run_id}{os.getpid()}"
    launch(binary, label, project, data, global_data, session)
    try:
        if not bp.wait_token(session, ":::", timeout=8)[0]:
            raise RuntimeError(f"{label} did not become ready")
        initial_mouse_flags = mouse_flags(session)
        bp.type_prompt(session, "hello")
        if not bp.wait_token(session, "reply to", timeout=7)[0]:
            raise RuntimeError(f"{label} did not answer prompt")
        time.sleep(0.5)
        bp.send(session, "/")
        time.sleep(0.25)
        bp.send(session, "background")
        time.sleep(0.25)
        bp.send(session, "Enter")
        time.sleep(0.8)
        after_transparent = capture(session)
        bp.send(session, "/")
        time.sleep(0.25)
        bp.send(session, "mouse")
        time.sleep(0.25)
        bp.send(session, "Enter")
        time.sleep(0.8)
        after_mouse = capture(session)
        disabled_mouse_flags = mouse_flags(session)
        global_text = (global_data / "crush.json").read_text() if (global_data / "crush.json").exists() else ""
    finally:
        tmux("kill-session", "-t", session)

    session = f"tuioptr{label}{run_id}{os.getpid()}"
    launch(binary, label, project, data, global_data, session)
    try:
        if not bp.wait_token(session, ":::", timeout=8)[0]:
            raise RuntimeError(f"{label} restart did not become ready")
        bp.type_prompt(session, "hello")
        if not bp.wait_token(session, "reply to", timeout=7)[0]:
            raise RuntimeError(f"{label} restart did not answer prompt")
        time.sleep(0.4)
        restart_filters = {}
        for filter_text in ("background", "mouse"):
            bp.send(session, "/")
            time.sleep(0.2)
            bp.send(session, filter_text)
            time.sleep(0.25)
            restart_filters[filter_text] = capture(session)
            bp.send(session, "Escape")
            time.sleep(0.12)
    finally:
        tmux("kill-session", "-t", session)
    return {
        "after_transparent": after_transparent,
        "after_mouse": after_mouse,
        "global_json": global_text,
        "restart_filters": restart_filters,
        "initial_mouse_flags": initial_mouse_flags,
        "disabled_mouse_flags": disabled_mouse_flags,
    }


def main():
    upstream_binary = sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin"
    blood_binary = sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-dev7"
    server = ThreadingHTTPServer(("127.0.0.1", 0), vp.VisualHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    run_id = str(time.time_ns())[-8:]
    try:
        upstream = run_side(upstream_binary, "upstream", server, run_id)
        blood = run_side(blood_binary, "blood", server, run_id)
    finally:
        server.shutdown()
    expected_global = '{"options":{"tui":{"transparent":true,"mouse":false}}}'
    checks = {
        "global_json_exact": upstream["global_json"] == blood["global_json"] == expected_global,
        "upstream_mouse_notice": "Mouse support disabled" in plain(upstream["after_mouse"]),
        "blood_mouse_notice": "Mouse support disabled" in plain(blood["after_mouse"]),
        "restart_background_label": "Enable Background Color" in plain(upstream["restart_filters"]["background"]) and "Enable Background Color" in plain(blood["restart_filters"]["background"]),
        "restart_mouse_label": "Enable Mouse" in plain(upstream["restart_filters"]["mouse"]) and "Enable Mouse" in plain(blood["restart_filters"]["mouse"]),
        "initial_mouse_flags_exact": upstream["initial_mouse_flags"] == blood["initial_mouse_flags"] == {"any": True, "standard": False, "all": False, "button": True, "sgr": True},
        "disabled_mouse_flags_exact": upstream["disabled_mouse_flags"] == blood["disabled_mouse_flags"] == {"any": False, "standard": False, "all": False, "button": False, "sgr": False},
    }
    artifact = {
        "suite": "tui_options_toggle",
        "terminal": "tmux 120x30",
        "upstream_binary": upstream_binary,
        "upstream_binary_sha256": hashlib.sha256(pathlib.Path(upstream_binary).read_bytes()).hexdigest(),
        "blood_binary": blood_binary,
        "blood_binary_sha256": hashlib.sha256(pathlib.Path(blood_binary).read_bytes()).hexdigest(),
        "checks": checks,
        "informational_central_row_equality": {
            "background": central_lines(upstream["restart_filters"]["background"]) == central_lines(blood["restart_filters"]["background"]),
            "mouse": central_lines(upstream["restart_filters"]["mouse"]) == central_lines(blood["restart_filters"]["mouse"]),
        },
        "global_json": {"upstream": upstream["global_json"], "blood": blood["global_json"]},
        "mouse_flags": {"upstream": {"initial": upstream["initial_mouse_flags"], "disabled": upstream["disabled_mouse_flags"]}, "blood": {"initial": blood["initial_mouse_flags"], "disabled": blood["disabled_mouse_flags"]}},
        "scope_note": "This proves upstream-shaped command actions, machine-owned JSON persistence, restart decoding, dynamic labels, and notice text. It does not yet prove full mouse interaction behavior or complete transparent-rendering pixel equality.",
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-options-toggle-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"artifact": str(out), "checks": checks}, indent=2, sort_keys=True))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
