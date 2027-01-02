#!/usr/bin/env python3
"""Paired physical proof for upstream-shaped chat focus, mouse focus routing, and keyboard scrolling."""

import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from cell_sgr_compare import compare_sgr_lines, parse_cells
from tui_main_editor_cursor import cursor_state


def normalize(line):
    line = re.sub(r"(^\s*> |^\s*::: )(?:Ready|Working).*?$", r"\1<placeholder>", line.rstrip())
    line = re.sub(r"• \d\d:\d\d ", "• <time> ", line)
    line = re.sub(r" in \d+s ", " in <elapsed> ", line)
    return line


def plain_lines(capture):
    return ["".join(ch for ch, _style in parse_cells(line)) for line in capture.splitlines()]


def rows(capture):
    return [normalize(line) for line in plain_lines(capture)]


def positions(capture):
    out = []
    for row, line in enumerate(plain_lines(capture)):
        for index in range(70, 80):
            token = f"line0{index}"
            if token in line:
                out.append((row, line.find(token), token, "▌" in line))
    return out


def wait_capture_count(session, token, count, timeout=8):
    deadline = time.time() + timeout
    while time.time() < deadline:
        text = bp.tmux("capture-pane", "-t", session, "-p").stdout
        if text.count(token) >= count:
            return text
        time.sleep(0.03)
    raise RuntimeError(f"timed out waiting for {count} occurrences of {token}")


def capture(session, path):
    result = bp.tmux("capture-pane", "-t", session, "-p", "-e")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout)
    return result.stdout


def click(session, x, y, button=0):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", f"\x1b[<{button};{x};{y}M\x1b[<{button};{x};{y}m"], check=True)


def run_one(binary, side, project, root, capture_dir):
    data = root / f"data-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 80, 24, f"focus{side}", global_data=root / f"global-{side}")
    captures = {}
    cursors = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, "lines_80")
        bp.wait_token(session, "line079", timeout=8)
        bp.wait_token(session, "synthetic-model", timeout=8)
        time.sleep(0.4)

        def snap(name):
            time.sleep(0.22)
            captures[name] = capture(session, capture_dir / f"{side}-{name}.sgr.txt")
            cursors[name] = cursor_state(session)

        snap("base")
        click(session, 1, 10)
        snap("outside_noop")
        click(session, 10, 10)
        snap("mouse_focus")
        click(session, 10, 19)
        snap("mouse_editor")
        click(session, 10, 10)
        snap("mouse_refocus")
        click(session, 10, 10, button=2)
        snap("right_noop")
        click(session, 10, 19)
        snap("click_return")
        bp.send(session, "Tab")
        snap("focused")
        for name, key in [
            ("up1", "Up"), ("up2", "Up"), ("down", "Down"), ("j", "j"), ("k", "k"),
            ("half_up", "u"), ("half_down", "d"), ("page_up_b", "b"), ("page_down_f", "f"),
            ("item_up_k", "K"), ("item_down_j", "J"), ("shift_item_up", "S-Up"), ("shift_item_down", "S-Down"), ("ctrl_up", "C-k"), ("ctrl_down", "C-j"),
            ("home_g", "g"), ("end_g", "G"), ("page_up_key", "PageUp"), ("page_down_key", "PageDown"),
            ("home_key", "Home"), ("ctrl_end", "C-End"), ("end_key", "End"), ("space_bottom_noop", "Space"),
        ]:
            bp.send(session, key)
            snap(name)
        bp.send(session, "Tab")
        snap("editor")
        bp.type_prompt(session, "lines_6")
        bp.wait_token(session, "line005", timeout=8)
        bp.wait_token(session, "synthetic-model", timeout=8)
        time.sleep(0.2)
        bp.send(session, "Tab")
        snap("multi_focused")
        bp.send(session, "K")
        snap("multi_item_up")
        bp.send(session, "J")
        snap("multi_item_down")
        bp.send(session, "Up")
        snap("before_editor_ctrl_end")
        bp.send(session, "Tab")
        snap("editor_scrolled")
        bp.send(session, "C-End")
        snap("editor_ctrl_end")
        subprocess.run(["tmux", "send-keys", "-t", session, "-l", "\x1b[<64;40;8M"], check=True)
        snap("autohide_visible")
        time.sleep(1.2)
        snap("autohide_still_visible")
        time.sleep(1.3)
        snap("autohide_hidden")
        return captures, cursors
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_focus_chat.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="focus-chat-proof-"))
    capture_dir = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "focus-chat"
    if capture_dir.exists():
        shutil.rmtree(capture_dir)
    capture_dir.mkdir(parents=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream, upstream_cursors = run_one(sys.argv[1], "upstream", project, root, capture_dir)
        blood, blood_cursors = run_one(sys.argv[2], "blood", project, root, capture_dir)
    finally:
        server.shutdown()

    states = [
        "base", "outside_noop", "mouse_focus", "mouse_editor", "mouse_refocus", "right_noop", "click_return",
        "focused", "up1", "up2", "down", "j", "k",
        "half_up", "half_down", "page_up_b", "page_down_f", "item_up_k", "item_down_j", "shift_item_up", "shift_item_down", "ctrl_up", "ctrl_down", "home_g", "end_g",
        "page_up_key", "page_down_key", "home_key", "ctrl_end", "end_key", "space_bottom_noop", "editor",
        "multi_focused", "multi_item_up", "multi_item_down", "before_editor_ctrl_end", "editor_scrolled", "editor_ctrl_end", "autohide_visible", "autohide_still_visible", "autohide_hidden",
    ]
    position_matches = {name: positions(upstream[name]) == positions(blood[name]) for name in states}
    row_matches = {name: rows(upstream[name]) == rows(blood[name]) for name in states}
    canonical = {
        name: compare_sgr_lines(upstream[name].splitlines(), blood[name].splitlines(), canonical=True, normalize_placeholders=True)
        for name in states
    }
    canonical_matches = {name: canonical[name]["rows"] == 0 and canonical[name]["cells"] == 0 for name in states}
    cursor_visibility_matches = {
        name: upstream_cursors[name]["visible"] == blood_cursors[name]["visible"]
        for name in states
    }
    artifact = {
        "passed": all(position_matches.values()) and all(row_matches.values()) and all(canonical_matches.values()) and all(cursor_visibility_matches.values()),
        "width": 80,
        "height": 24,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "states": states,
        "position_matches": position_matches,
        "normalized_plain_row_matches": row_matches,
        "canonical_cell_sgr_matches": canonical_matches,
        "canonical_cell_sgr_mismatches": {name: canonical[name] for name in states if not canonical_matches[name]},
        "cursor_visibility_matches": cursor_visibility_matches,
        "upstream_cursors": upstream_cursors,
        "blood_cursors": blood_cursors,
        "upstream_positions": {name: positions(upstream[name]) for name in states},
        "blood_positions": {name: positions(blood[name]) for name in states},
        "upstream_rows_focused": rows(upstream["focused"]),
        "blood_rows_focused": rows(blood["focused"]),
        "capture_dir": str(capture_dir),
        "scope": "physical tmux comparison at 80x24 of mouse click focus routing, right-click no-op, editor return, tab chat-focus, focused assistant paragraph gutter including internal blank rows, hardware-cursor visibility, arrow and j/k keyboard scrolling, item navigation, ctrl scrolling, editor-focus ctrl+End bottom-follow, scrollbar auto-hide timing, and tab return; canonical cell+SGR equality is exact after masking only random editor placeholder text, elapsed seconds, and clock minutes; hidden cursor x/y is not compared because it is not visible",
        "known_gaps": [
            "only simple text-only transcripts at 80x24 are proven (one long turn plus a two-turn short latest item); flattened transcript item recovery is heuristic for multiline user messages, tool cards, repeated item navigation, and complex item boundaries",
            "wide-layout sidebar focus, chat drag selection/copy, double-click word selection, terminal-panel focus, and pixel parity remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-focus-chat-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "positions": position_matches, "rows": row_matches, "canonical": canonical_matches, "cursor_visibility": cursor_visibility_matches}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
