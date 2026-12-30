#!/usr/bin/env python3
"""Paired physical proof for mode-menu mouse click/default/drag behavior."""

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


def raw(session, sequence):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def mouse_down(session, col, row, button=0):
    raw(session, f"\x1b[<{button};{col};{row}M")


def mouse_up(session, col, row, button=0):
    raw(session, f"\x1b[<{button};{col};{row}m")


def click(session, col, row, button=0):
    mouse_down(session, col, row, button)
    time.sleep(0.03)
    mouse_up(session, col, row, button)


def rows(capture, start, end=None):
    return [line.rstrip() for line in capture.splitlines()[start:end]]


def normalize(line):
    return re.sub(r"(^\s*> )(?:Ready|Working).*?$", r"\1<placeholder>", line.rstrip())


def tail_rows(capture):
    return [normalize(line) for line in capture.splitlines()[-7:]]


def run_one(binary, side, project, root):
    data = root / f"data-{side}"
    data.mkdir()
    global_data = root / f"global-{side}"
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"modemouse{side}", global_data=global_data)
    captures = {}
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        time.sleep(0.3)
        bp.send(session, "M-m")
        time.sleep(0.25)
        click(session, 10, 21)
        time.sleep(0.35)
        captures["left_plan"] = bp.capture(session)

        bp.send(session, "M-m")
        time.sleep(0.25)
        click(session, 100, 5)
        time.sleep(0.3)
        captures["outside_close"] = bp.capture(session)

        bp.send(session, "M-m")
        time.sleep(0.25)
        click(session, 10, 23, button=2)
        time.sleep(0.35)
        captures["right_yolo_default"] = bp.capture(session)

        mouse_down(session, 10, 18)
        time.sleep(0.05)
        mouse_up(session, 10, 25)
        time.sleep(0.35)
        captures["drag_release_sysadmin"] = bp.capture(session)

        config = list(global_data.rglob("crush.json"))
        captures["global_json"] = config[0].read_text() if config else ""
        return captures
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def compare_state(name, upstream, blood):
    if name == "right_yolo_default":
        return rows(upstream, 16, 29) == rows(blood, 16, 29)
    return tail_rows(upstream) == tail_rows(blood)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_mode_menu_mouse.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="mode-menu-mouse-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_one(sys.argv[1], "upstream", project, root)
        blood = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()
    states = ["left_plan", "outside_close", "right_yolo_default", "drag_release_sysadmin"]
    matches = {name: compare_state(name, upstream[name], blood[name]) for name in states}
    matches["global_json"] = upstream["global_json"] == blood["global_json"] == '{"options":{"default_mode":"yolo"}}'
    artifact = {
        "passed": all(matches.values()),
        "width": 120,
        "height": 30,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "states": states + ["global_json"],
        "matches": matches,
        "scope": "physical tmux SGR-mouse comparison at 120x30 of left-click mode selection, click-outside close, right-click default persistence without changing keyboard focus or current mode, byte-exact machine-owned JSON, and press-inside/release-over-mode native-menu drag selection",
        "known_gaps": [
            "hover visual styling without a pressed button is limited by upstream-shaped button-motion capture, shift-click key-position/modifier edge cases, narrow truncation, resizing while open, sysadmin right-click double confirmation, and pixel parity remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-mode-menu-mouse-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "matches": matches}))
    if not artifact["passed"]:
        for name in states:
            print(name, file=sys.stderr)
            print("upstream:", tail_rows(upstream[name]) if name != "right_yolo_default" else rows(upstream[name], 16, 29), file=sys.stderr)
            print("blood:", tail_rows(blood[name]) if name != "right_yolo_default" else rows(blood[name], 16, 29), file=sys.stderr)
        print("json", upstream["global_json"], blood["global_json"], file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
