#!/usr/bin/env python3
"""Paired physical proof for mode-menu sysadmin default confirmation."""

import hashlib
import json
import os
import pathlib
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp


def launch_without_mode_flag(binary, side, project, data, global_data, unique):
    session = f"defrestart{side}{unique}{os.getpid()}"
    env = "TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 CRUSH_TUI=1"
    if side == "upstream":
        env = env.replace(" CRUSH_TUI=1", "")
    command = (
        f"cd {shlex.quote(str(project))} && exec env {env} "
        f"CRUSH_GLOBAL_DATA={shlex.quote(str(global_data))} {shlex.quote(binary)} "
        f"--cwd {shlex.quote(str(project))} --data-dir {shlex.quote(str(data))}"
    )
    subprocess.run(["tmux", "new-session", "-d", "-s", session, "-x", "120", "-y", "30", command], check=True)
    return session


def capture_restart(binary, side, project, root):
    data = root / f"restart-data-{side}"
    data.mkdir()
    session = launch_without_mode_flag(binary, side, project, data, root / f"global-{side}", "x")
    try:
        deadline = time.time() + 5
        capture = ""
        while time.time() < deadline:
            capture = bp.capture(session)
            if "▼ SYSADMIN" in capture or "▼ NORMAL" in capture:
                break
            time.sleep(0.05)
        time.sleep(0.15)
        return bp.capture(session)
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def rows(capture, start, end):
    return [line.rstrip() for line in capture.splitlines()[start:end]]


def run_one(binary, side, project, root):
    data = root / f"data-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"defmenu{side}", global_data=root / f"global-{side}")
    captures = {}
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        time.sleep(0.3)
        for name, key in [("first_warning", "M-m"), ("first_warning_d", "d"), ("first_warning_pick", "4"), ("second_setting", "d"), ("second_pick", "4")]:
            bp.send(session, key)
            time.sleep(0.32)
            captures[name] = bp.capture(session)
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
    global_json_path = root / f"global-{side}" / "crush.json"
    global_json = global_json_path.read_text() if global_json_path.exists() else "<missing>"
    restart = capture_restart(binary, side, project, root)
    return captures, global_json, restart


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_mode_menu_sysadmin_default.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="mode-sysadmin-default-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream, upstream_json, upstream_restart = run_one(sys.argv[1], "upstream", project, root)
        blood, blood_json, blood_restart = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
    states = ["first_warning", "first_warning_d", "first_warning_pick", "second_setting", "second_pick"]
    matches = {}
    for name in states:
        matches[name] = rows(upstream[name], 16, 28) == rows(blood[name], 16, 28) and rows(upstream[name], 28, 29) == rows(blood[name], 28, 29)
    matches["global_json"] = upstream_json == blood_json == '{"options":{"default_mode":"sysadmin"}}'
    upstream_plan = any("▼ SYSADMIN" in line for line in upstream_restart.splitlines())
    blood_plan = any("▼ SYSADMIN" in line for line in blood_restart.splitlines())
    matches["restart_sysadmin_mode"] = upstream_plan and blood_plan
    artifact = {
        "passed": all(matches.values()),
        "width": 120,
        "height": 30,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "matches": matches,
        "global_json": {"upstream": upstream_json, "blood": blood_json},
        "scope": "physical tmux comparison at 120x30 of mode-menu sysadmin set-default confirmation flow: first numeric Sysadmin pick arms instead of writing, exact warning/again-to-confirm rows, repeated d+4 writes, visible (default) tag, exact machine-owned global JSON, and restart without an explicit mode flag entering sysadmin mode.",
        "known_gaps": [
            "project-level default-mode override precedence/warning, sysadmin double confirmation, shift/right-click selection, mouse behavior, invalid config values, broad sizes, async failure semantics, and SGR/pixel parity remain open",
            "restart comparison proves the SYSADMIN badge/mode row but does not compare random logo/editor placeholder rows or full landing pixel output",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-mode-menu-sysadmin-default-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "matches": matches}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
