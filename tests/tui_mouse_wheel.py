#!/usr/bin/env python3
"""Paired physical proof for transcript mouse-wheel scrolling."""

import hashlib
import json
import re
import pathlib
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


def wheel_up(session, col, row):
    raw(session, f"\x1b[<64;{col};{row}M")


def wheel_down(session, col, row):
    raw(session, f"\x1b[<65;{col};{row}M")


def line_positions(capture):
    out = []
    for row, line in enumerate(capture.splitlines()):
        for index in range(70, 80):
            token = f"line0{index}"
            if token in line:
                out.append((row, token))
    return out


def run_one(binary, side, project, root, server):
    data = root / f"data-{side}"
    data.mkdir()
    global_data = root / f"global-{side}"
    session, _pid = bp.launch(binary, side, project, data, 80, 24, f"wheel{side}", global_data=global_data)
    captures = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, "lines_80")
        bp.wait_token(session, "line079", timeout=8)
        time.sleep(0.4)
        captures["base"] = bp.capture(session)
        for name, pos in [("up_editor", (20, 20)), ("up_header", (20, 1)), ("up_chat", (20, 5))]:
            wheel_up(session, *pos)
            time.sleep(0.28)
            captures[name] = bp.capture(session)
        for index in range(3):
            wheel_down(session, 20, 5)
            time.sleep(0.28)
            captures[f"down{index + 1}"] = bp.capture(session)
        return captures
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def normalize_nondeterministic(line):
    return re.sub(r"(^\s*> )(?:Ready|Working).*?$", r"\1<placeholder>", line.rstrip())


def normalized_rows(capture):
    return [normalize_nondeterministic(line) for line in capture.splitlines()]


def row_mismatches(left, right):
    a = left.splitlines()
    b = right.splitlines()
    count = abs(len(a) - len(b))
    for index in range(min(len(a), len(b))):
        if a[index].rstrip() != b[index].rstrip():
            count += 1
    return count


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_mouse_wheel.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="mouse-wheel-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_one(sys.argv[1], "upstream", project, root, server)
        blood = run_one(sys.argv[2], "blood", project, root, server)
    finally:
        server.shutdown()

    states = ["base", "up_editor", "up_header", "up_chat", "down1", "down2", "down3"]
    positions = {name: line_positions(upstream[name]) == line_positions(blood[name]) for name in states}
    final_restored = line_positions(blood["down3"]) == line_positions(blood["base"])
    raw_final_row_mismatches = row_mismatches(upstream["down3"], blood["down3"])
    final_full_rows_match_normalized = normalized_rows(upstream["down3"]) == normalized_rows(blood["down3"])
    artifact = {
        "passed": all(positions.values()) and final_restored and final_full_rows_match_normalized,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "width": 80,
        "height": 24,
        "states": states,
        "positions_match": positions,
        "final_restored_to_bottom_positions": final_restored,
        "final_full_rows_match_normalized": final_full_rows_match_normalized,
        "upstream_positions": {name: line_positions(upstream[name]) for name in states},
        "blood_positions": {name: line_positions(blood[name]) for name in states},
        "raw_final_row_mismatches": raw_final_row_mismatches,
        "upstream_final_rows": upstream["down3"].splitlines(),
        "blood_final_rows": blood["down3"].splitlines(),
        "known_gaps": [
            "scrollbar persistence/geometry and assistant metadata visibility are reproduced only for the measured narrow transcript fixture",
            "click, drag, double-click, hover-dependent mouse capture, and horizontal scrolling are not implemented",
        ],
        "scope": "physical tmux comparison of numbered transcript row positions for wheel-up over editor/header/chat and wheel-down restoration at 80x24; PASS is scoped to semantic vertical scroll positions, not full scrollbar/metadata visual parity",
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-mouse-wheel-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "positions": positions, "restored": final_restored, "final_full_rows_match_normalized": final_full_rows_match_normalized, "raw_final_row_mismatches": raw_final_row_mismatches}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
