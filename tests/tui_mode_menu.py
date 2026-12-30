#!/usr/bin/env python3
"""Paired physical proof for the alt+m mode menu."""

import hashlib
import json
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


def normalize(line):
    return re.sub(r"(^\s*> )(?:Ready|Working).*?$", r"\1<placeholder>", line.rstrip())


def rows(capture, start, end):
    lines = capture.splitlines()
    return [normalize(line) for line in lines[start:end]]


def run_one(binary, side, project, root):
    data = root / f"data-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"modemenu{side}", global_data=root / f"global-{side}")
    captures = {}
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        time.sleep(0.3)
        for name, keys in [("open", ["M-m"]), ("down", ["Down"]), ("up", ["Up"]), ("pick_plan", ["2"])]:
            for key in keys:
                bp.send(session, key)
                time.sleep(0.22)
            captures[name] = bp.capture(session)
        return captures
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def compare_state(name, upstream, blood):
    if name in {"open", "down", "up"}:
        return rows(upstream, 16, 28) == rows(blood, 16, 28) and rows(upstream, 28, 29) == rows(blood, 28, 29)
    return rows(upstream, -6, None) == rows(blood, -6, None)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_mode_menu.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="mode-menu-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_one(sys.argv[1], "upstream", project, root)
        blood = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
    states = ["open", "down", "up", "pick_plan"]
    matches = {name: compare_state(name, upstream[name], blood[name]) for name in states}
    artifact = {
        "passed": all(matches.values()),
        "width": 120,
        "height": 30,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "states": states,
        "matches": matches,
        "scope": "physical tmux comparison at 120x30 of alt+m mode-menu open, keyboard selection down/up, direct numeric plan selection, menu placement adjacent to the mode badge, focus bars, check mark, descriptions, numeric hints, and footer key hints. Random ready placeholder wording is masked.",
        "known_gaps": [
            "default-mode persistence and project override warnings are not implemented/proven",
            "sysadmin default confirmation, shift/right-click default selection, mouse press/release/hover hit testing, narrow width truncation, async plan-agent failure semantics, busy/mode-switching edge cases, broad sizes, and SGR/pixel parity remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-mode-menu-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "matches": matches}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
