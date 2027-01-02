#!/usr/bin/env python3
"""Paired proof for scrolled completed bash-tool mouse drag copy.

The fixture intentionally crosses upstream list-item boundaries. One and two
wheel-up events put the drag endpoint at different item-gap/content rows, and
terminal-row edge auto-scroll exposes upstream's item-aware endpoint behavior.
"""

import base64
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
from cell_sgr_compare import compare_sgr_lines
from tui_main_editor_cursor import cursor_state

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "docs" / "ux" / "tui-chat-tool-mouse-scroll-copy-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "chat-tool-mouse-scroll-copy"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
OSC52 = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x07")
STATES = ["mouse_down", "drag", "release", "copied"]
CASES = [
    ("bottom", 0, "forward", ["printf tool-complete-0\n\n   tool-complete-"]),
    ("one_wheel_gap_endpoint", 1, "forward", []),
    ("two_wheel_final_endpoint", 2, "forward", ["printf tool-complete-0\n\n   tool-complete-0\n\ntool-final-0"]),
    ("three_wheel_edge_no_copy", 3, "forward", []),
    ("four_wheel_edge_no_copy", 4, "forward", []),
    ("reverse_bottom", 0, "reverse", ["printf tool-complete-0\n\n   tool-complete-"]),
    ("reverse_one_wheel", 1, "reverse", ["printf tool-complete-0\n\n   tool-complete-"]),
    ("reverse_two_wheel", 2, "reverse", ["printf tool-complete-0\n\n   tool-complete-"]),
    ("reverse_three_wheel_edge", 3, "reverse", ["tool-complete-"]),
    ("reverse_four_wheel_edge", 4, "reverse", ["tool-complete-"]),
]


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def capture(session, path):
    result = bp.tmux("capture-pane", "-t", session, "-p", "-e")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout)
    return result.stdout


def plain_lines(text):
    return [re.sub(r"\x1b\[[0-9;]*m", "", line) for line in text.splitlines()]


def send_literal(session, sequence):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def send_key(session, key):
    subprocess.run(["tmux", "send-keys", "-t", session, key], check=True)


def mouse_sequence(button, x, y, release=False):
    return f"\x1b[<{button};{x + 1};{y + 1}{'m' if release else 'M'}"


def wait_second_info(session):
    for _ in range(100):
        text = bp.tmux("capture-pane", "-t", session, "-p", "-e").stdout
        if text.count("via local") >= 2:
            return text
        time.sleep(0.1)
    raise RuntimeError("second assistant-info row did not become visible")


def run_case(binary, side, case, wheels, direction, root, server):
    project = root / "project"
    if not project.exists():
        project = bp.make_project(root, server.server_port)
    data = root / f"data-{side}"
    data.mkdir()
    cap = root / f"wire-{side}.bin"
    session, _pid = bp.launch(binary, side, project, data, 80, 24, "ts" + str(wheels) + side[:2], global_data=root / (side + "-global"))
    snaps = {}
    cursors = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, "lines_30")
        bp.wait_token(session, "synthetic-model", timeout=8)
        time.sleep(0.2)
        bp.type_prompt(session, "tool0")
        time.sleep(1.0)
        send_key(session, "a")
        bp.wait_token(session, "tool-final-0", timeout=8)
        wait_second_info(session)
        time.sleep(0.2)
        for _ in range(wheels):
            send_literal(session, mouse_sequence(64, 20, 5))
            time.sleep(0.1)
        time.sleep(0.2)
        scrolled = capture(session, RAW_DIR / f"{case}-scrolled-{side}.sgr.txt")
        rows = plain_lines(scrolled)
        command_row = next((index for index, line in enumerate(rows) if "printf tool-complete-0" in line), -1)
        output_row = next((index for index, line in enumerate(rows) if "tool-complete-0" in line and "printf" not in line), -1)
        if command_row < 0 or output_row < 0:
            raise RuntimeError(f"{side} wheel{wheels}: command/output rows not visible: {command_row}/{output_row}")
        subprocess.run(["tmux", "pipe-pane", "-t", session, "-o", f"cat >> {cap}"], check=True)
        if direction == "reverse":
            press = (20, output_row)
            drag = (5, command_row)
        else:
            press = (5, command_row)
            drag = (20, output_row)
        for key, seq, delay in [
            ("mouse_down", mouse_sequence(0, *press), 0.10),
            ("drag", mouse_sequence(32, *drag), 0.10),
            ("release", mouse_sequence(0, *drag, release=True), 0.10),
        ]:
            send_literal(session, seq)
            time.sleep(delay)
            snaps[key] = capture(session, RAW_DIR / f"{case}-{key}-{side}.sgr.txt")
            cursors[key] = cursor_state(session)
        time.sleep(0.55)
        snaps["copied"] = capture(session, RAW_DIR / f"{case}-copied-{side}.sgr.txt")
        cursors["copied"] = cursor_state(session)
        subprocess.run(["tmux", "pipe-pane", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.08)
        wire = cap.read_bytes() if cap.exists() else b""
        payloads = [match.group(1).decode("ascii") for match in OSC52.finditer(wire)]
        decoded = []
        for payload in payloads:
            try:
                decoded.append(base64.b64decode(payload).decode())
            except Exception:
                decoded.append("<invalid base64>")
        return {"snaps": snaps, "cursors": cursors, "payloads": payloads, "decoded": decoded, "rows": (command_row, output_row)}
    finally:
        subprocess.run(["tmux", "pipe-pane", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_chat_tool_mouse_scroll_copy.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="chat-tool-mouse-scroll-copy-"))
    shutil.rmtree(RAW_DIR, ignore_errors=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    errors = []
    comparisons = 0
    case_results = {}
    try:
        for case, wheels, direction, expected_decoded in CASES:
            case_root = root / case
            up = run_case(upstream, "upstream", case, wheels, direction, case_root, server)
            candidate = run_case(blood, "blood", case, wheels, direction, case_root, server)
            case_errors = []
            comparisons += 1
            if up["payloads"] != candidate["payloads"]:
                case_errors.append(f"OSC52 payloads {up['decoded']!r} != {candidate['decoded']!r}")
            if up["decoded"] != expected_decoded:
                case_errors.append(f"upstream payload {up['decoded']!r} != exact expected {expected_decoded!r}")
            if up["rows"] != candidate["rows"]:
                case_errors.append(f"scrolled hit rows {up['rows']!r} != {candidate['rows']!r}")
            states = {}
            for state in STATES:
                state_errors = []
                comparisons += 1
                if up["cursors"][state]["visible"] != candidate["cursors"][state]["visible"]:
                    state_errors.append(f"cursor visibility {up['cursors'][state]!r} != {candidate['cursors'][state]!r}")
                comparison = compare_sgr_lines(up["snaps"][state].splitlines(), candidate["snaps"][state].splitlines(), canonical=True, normalize_placeholders=True)
                if comparison["rows"] or comparison["cells"]:
                    state_errors.append(f"canonical cell+SGR diff rows={comparison['rows']} cells={comparison['cells']} details={comparison['details'][:3]}")
                states[state] = {"pass": not state_errors, "errors": state_errors, "canonical_rows": comparison["rows"], "canonical_cells": comparison["cells"]}
                case_errors.extend(f"{state}: {error}" for error in state_errors)
            case_results[case] = {"pass": not case_errors, "wheel_up_events": wheels, "direction": direction, "hit_rows_zero_based": {"upstream": up["rows"], "blood": candidate["rows"]}, "osc52_decoded_upstream": up["decoded"], "osc52_decoded_blood": candidate["decoded"], "states": states, "errors": case_errors}
            errors.extend(f"{case}: {error}" for error in case_errors)
    finally:
        server.shutdown()
        shutil.rmtree(root, ignore_errors=True)
    artifact = {
        "suite": "tui_chat_tool_mouse_scroll_copy",
        "upstream_sha": UPSTREAM_SHA,
        "upstream_binary_sha256": sha256(upstream),
        "blood_binary_sha256": sha256(blood),
        "geometry": "80x24",
        "pass": not errors,
        "comparisons": comparisons,
        "cases": len(CASES),
        "case_results": case_results,
        "errors": errors,
        "scope": "completed foreground bash cards inside a multi-item scrolled transcript at 80x24; bottom, one-wheel item-gap endpoint, two-wheel final-item endpoint, reverse drags through four wheel-up distances, and forward three/four-wheel edge no-copy cases; exact OSC52 payloads, focus gutters, inverse-cell visuals, terminal-row edge auto-scroll, and cursor visibility. Five-wheel/offscreen and additional geometries, other tools/card states, native clipboard behavior, and pixel parity remain open",
    }
    ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
    ARTIFACT.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"pass": not errors, "comparisons": comparisons, "cases": len(CASES), "errors": errors, "artifact": str(ARTIFACT)}, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
