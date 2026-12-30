#!/usr/bin/env python3
"""Paired physical proof for Commands palette permission-mode actions."""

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


def bottom_rows(capture):
    return [normalize(line) for line in capture.splitlines()[-6:]]


def invoke_palette(session, query):
    bp.send(session, "C-p")
    time.sleep(0.18)
    for char in query:
        bp.send(session, char)
        time.sleep(0.025)
    time.sleep(0.16)
    bp.send(session, "Enter")
    time.sleep(0.30)


def run_one(binary, side, project, root):
    data = root / f"data-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"palmode{side}", global_data=root / f"global-{side}")
    captures = {}
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        time.sleep(0.3)
        captures["base"] = bp.capture(session)
        invoke_palette(session, "yolo")
        captures["yolo_on"] = bp.capture(session)
        invoke_palette(session, "yolo")
        captures["yolo_off"] = bp.capture(session)
        invoke_palette(session, "sysadmin")
        captures["sysadmin_on"] = bp.capture(session)
        invoke_palette(session, "sysadmin")
        captures["sysadmin_off"] = bp.capture(session)
        return captures
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_palette_modes.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="palette-modes-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_one(sys.argv[1], "upstream", project, root)
        blood = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
    states = ["base", "yolo_on", "yolo_off", "sysadmin_on", "sysadmin_off"]
    matches = {name: bottom_rows(upstream[name]) == bottom_rows(blood[name]) for name in states}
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
        "upstream_rows": {name: bottom_rows(upstream[name]) for name in states},
        "blood_rows": {name: bottom_rows(blood[name]) for name in states},
        "scope": "physical tmux comparison at 120x30 of Commands palette Toggle Yolo Mode and Toggle Sysadmin Mode on/off. PASS covers editor mode prompt/placeholders, badges, persistent banners, and Permission mode normal notices after each action. Random ready placeholder wording is masked.",
        "known_gaps": [
            "permission backend/cache persistence, mode-menu default selection, sysadmin confirmation semantics, mouse/default-mode behavior, busy/mode-switching edge cases, broad sizes, and SGR/pixel parity remain open",
            "palette rows during filtering are not part of this PASS; only post-action bottom rows are compared",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-palette-modes-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "matches": matches}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
