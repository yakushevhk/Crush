#!/usr/bin/env python3
"""Paired physical proof for transcript mouse-wheel filtering and scroll speed."""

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


def wheel_up_burst(session, col, row, count):
    raw(session, f"\x1b[<64;{col};{row}M" * count)


def line_positions(capture):
    out = []
    for row, line in enumerate(capture.splitlines()):
        for index in range(70, 80):
            token = f"line0{index}"
            if token in line:
                out.append((row, token))
    return out


def set_scroll_speed(project, speed):
    path = project / "crush.json"
    cfg = json.loads(path.read_text())
    options = cfg.setdefault("options", {})
    tui = options.setdefault("tui", {})
    if speed is None:
        tui.pop("scroll_speed", None)
    else:
        tui["scroll_speed"] = speed
    path.write_text(json.dumps(cfg))


def run_one(binary, side, project, root, scenario):
    data = root / f"data-{scenario}-{side}"
    data.mkdir()
    global_data = root / f"global-{scenario}-{side}"
    session, _pid = bp.launch(binary, side, project, data, 80, 24, f"wh{scenario[:4]}{side[:2]}", global_data=global_data)
    captures = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, "lines_80")
        bp.wait_token(session, "line079", timeout=8)
        time.sleep(0.45)
        captures["base"] = bp.capture(session)
        if scenario == "default":
            for name, pos in [("up_editor", (20, 20)), ("up_header", (20, 1)), ("up_chat", (20, 5))]:
                wheel_up(session, *pos)
                time.sleep(0.08)
                captures[name] = bp.capture(session)
            for index in range(3):
                wheel_down(session, 20, 5)
                time.sleep(0.08)
                captures[f"down{index + 1}"] = bp.capture(session)
        elif scenario == "fractional":
            for index in range(4):
                wheel_up(session, 20, 5)
                time.sleep(0.08)
                captures[f"up{index + 1}"] = bp.capture(session)
        elif scenario == "double":
            wheel_up(session, 20, 5)
            time.sleep(0.08)
            captures["up1"] = bp.capture(session)
        elif scenario == "direction":
            for index in range(5):
                wheel_up(session, 20, 5)
                time.sleep(0.08)
            captures["up5"] = bp.capture(session)
            wheel_down(session, 20, 5)
            time.sleep(0.08)
            captures["down1"] = bp.capture(session)
            wheel_down(session, 20, 5)
            time.sleep(0.08)
            captures["down2"] = bp.capture(session)
        elif scenario == "single":
            wheel_up(session, 20, 5)
            time.sleep(0.1)
            captures["up1"] = bp.capture(session)
        elif scenario == "coalesced":
            wheel_up_burst(session, 20, 5, 4)
            time.sleep(0.12)
            captures["burst"] = bp.capture(session)
            wheel_up(session, 20, 5)
            time.sleep(0.12)
            captures["trigger"] = bp.capture(session)
        else:
            raise AssertionError(scenario)
        return captures
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def normalize_nondeterministic(line):
    line = re.sub(r"\d\d:\d\d", "<clock>", line.rstrip())
    line = re.sub(r" in \d+s ", " in <elapsed> ", line)
    return re.sub(r"(^\s*> )(?:Ready|Working).*?$", r"\1<placeholder>", line)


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


def pos(captures, state):
    return line_positions(captures[state])


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_mouse_wheel.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="mouse-wheel-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    speeds = {"default": None, "fractional": 0.5, "double": 2.0, "direction": 0.5, "single": None, "coalesced": None}
    upstream = {}
    blood = {}
    try:
        project = bp.make_project(root, server.server_port)
        for scenario, speed in speeds.items():
            set_scroll_speed(project, speed)
            upstream[scenario] = run_one(sys.argv[1], "upstream", project, root, scenario)
            blood[scenario] = run_one(sys.argv[2], "blood", project, root, scenario)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)

    scenario_states = {
        "default": ["base", "up_editor", "up_header", "up_chat", "down1", "down2", "down3"],
        "fractional": ["base", "up1", "up2", "up3", "up4"],
        "double": ["base", "up1"],
        "direction": ["base", "up5", "down1", "down2"],
        "single": ["base", "up1"],
        "coalesced": ["base", "burst", "trigger"],
    }
    positions = {}
    for scenario, states in scenario_states.items():
        for state in states:
            positions[f"{scenario}_{state}"] = pos(upstream[scenario], state) == pos(blood[scenario], state)

    final_restored = pos(blood["default"], "down3") == pos(blood["default"], "base")
    raw_final_row_mismatches = row_mismatches(upstream["default"]["down3"], blood["default"]["down3"])
    final_full_rows_match_normalized = normalized_rows(upstream["default"]["down3"]) == normalized_rows(blood["default"]["down3"])
    comparisons = {
        **positions,
        "fractional_first_upstream_unchanged": pos(upstream["fractional"], "up1") == pos(upstream["fractional"], "base"),
        "fractional_first_blood_unchanged": pos(blood["fractional"], "up1") == pos(blood["fractional"], "base"),
        "fractional_second_upstream_scrolled": pos(upstream["fractional"], "up2") != pos(upstream["fractional"], "base"),
        "fractional_second_blood_scrolled": pos(blood["fractional"], "up2") != pos(blood["fractional"], "base"),
        "double_first_upstream_scrolled": pos(upstream["double"], "up1") != pos(upstream["double"], "base"),
        "double_first_blood_scrolled": pos(blood["double"], "up1") != pos(blood["double"], "base"),
        "direction_upstream_first_reverse_unchanged": pos(upstream["direction"], "down1") == pos(upstream["direction"], "up5"),
        "direction_blood_first_reverse_unchanged": pos(blood["direction"], "down1") == pos(blood["direction"], "up5"),
        "direction_upstream_second_reverse_scrolls": pos(upstream["direction"], "down2") != pos(upstream["direction"], "down1"),
        "direction_blood_second_reverse_scrolls": pos(blood["direction"], "down2") != pos(blood["direction"], "down1"),
        "coalesced_upstream_burst_behaves_like_single_event": pos(upstream["coalesced"], "burst") == pos(upstream["single"], "up1"),
        "coalesced_blood_burst_behaves_like_single_event": pos(blood["coalesced"], "burst") == pos(blood["single"], "up1"),
        "coalesced_upstream_trigger_scrolled_beyond_burst": pos(upstream["coalesced"], "trigger") != pos(upstream["coalesced"], "burst"),
        "coalesced_blood_trigger_scrolled_beyond_burst": pos(blood["coalesced"], "trigger") != pos(blood["coalesced"], "burst"),
        "final_restored_to_bottom_positions": final_restored,
        "final_full_rows_match_after_documented_dynamic_masks": final_full_rows_match_normalized,
    }
    artifact = {
        "passed": all(comparisons.values()),
        "comparisons": comparisons,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "width": 80,
        "height": 24,
        "scenario_states": scenario_states,
        "final_restored_to_bottom_positions": final_restored,
        "upstream_positions": {scenario: {state: pos(upstream[scenario], state) for state in states} for scenario, states in scenario_states.items()},
        "blood_positions": {scenario: {state: pos(blood[scenario], state) for state in states} for scenario, states in scenario_states.items()},
        "raw_final_row_mismatches": raw_final_row_mismatches,
        "upstream_final_rows": upstream["default"]["down3"].splitlines(),
        "blood_final_rows": blood["default"]["down3"].splitlines(),
        "dynamic_masks": ["clock minutes are normalized because paired sessions can cross a minute boundary", "elapsed-second digits are normalized because paired sessions can cross a second boundary", "the editor Ready/Working placeholder suffix is normalized because animation phase is wall-clock dependent"],
        "known_gaps": [
            "scrollbar persistence/geometry and assistant metadata visibility are reproduced only for the measured narrow transcript fixture",
            "chat click/drag selection, double-click word selection, sidebar wheel routing, horizontal shell scrolling, and pixel parity remain open",
        ],
        "scope": "physical tmux comparison of numbered transcript row positions for location-independent vertical wheel scrolling, configured 0.5/2.0 scroll speeds with fractional remainder and direction-reset remainder, plus upstream 16ms wheel coalescing at 80x24; PASS is scoped to semantic scroll positions plus masked final rows, not full pixel parity",
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-mouse-wheel-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": artifact["passed"], "failed": [k for k, v in comparisons.items() if not v], "raw_final_row_mismatches": raw_final_row_mismatches}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
