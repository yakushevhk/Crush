#!/usr/bin/env python3
"""Paired physical proof for upstream-shaped chat focus and keyboard scrolling."""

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
    line = re.sub(r"(^\s*> |^\s*::: )(?:Ready|Working).*?$", r"\1<placeholder>", line.rstrip())
    line = re.sub(r"• \d\d:\d\d ", "• <time> ", line)
    return line


def rows(capture):
    return [normalize(line) for line in capture.splitlines()]


def positions(capture):
    out = []
    for row, line in enumerate(capture.splitlines()):
        for index in range(70, 80):
            token = f"line0{index}"
            if token in line:
                out.append((row, line.find(token), token, "▌" in line))
    return out


def run_one(binary, side, project, root):
    data = root / f"data-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 80, 24, f"focus{side}", global_data=root / f"global-{side}")
    captures = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, "lines_80")
        bp.wait_token(session, "line079", timeout=8)
        time.sleep(0.4)
        captures["base"] = bp.capture(session)
        bp.send(session, "Tab")
        time.sleep(0.3)
        captures["focused"] = bp.capture(session)
        for name, key in [("up1", "Up"), ("up2", "Up"), ("down", "Down"), ("j", "j"), ("k", "k")]:
            bp.send(session, key)
            time.sleep(0.25)
            captures[name] = bp.capture(session)
        bp.send(session, "Tab")
        time.sleep(0.25)
        captures["editor"] = bp.capture(session)
        return captures
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_focus_chat.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="focus-chat-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_one(sys.argv[1], "upstream", project, root)
        blood = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()

    states = ["base", "focused", "up1", "up2", "down", "j", "k", "editor"]
    position_matches = {name: positions(upstream[name]) == positions(blood[name]) for name in states}
    row_matches = {name: rows(upstream[name]) == rows(blood[name]) for name in states}
    artifact = {
        "passed": all(position_matches.values()) and all(row_matches.values()),
        "width": 80,
        "height": 24,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "states": states,
        "position_matches": position_matches,
        "normalized_plain_row_matches": row_matches,
        "upstream_positions": {name: positions(upstream[name]) for name in states},
        "blood_positions": {name: positions(blood[name]) for name in states},
        "upstream_rows_focused": rows(upstream["focused"]),
        "blood_rows_focused": rows(blood["focused"]),
        "scope": "physical tmux comparison of tab chat-focus, focused assistant gutter, editor prompt/footer labels, arrow and j/k keyboard scrolling, and tab return at 80x24; random editor placeholders and clock minutes are masked; PASS is plain-cell visual/keyboard behavior only, not SGR/pixel equality or selection/copy mouse behavior",
        "known_gaps": [
            "focus semantics for multiple assistant messages, tool cards, markdown structures, selections, copy/cut shortcuts, and mouse interactions are not complete",
            "SGR and pixel parity are outside this proof",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-focus-chat-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "positions": position_matches, "rows": row_matches}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
