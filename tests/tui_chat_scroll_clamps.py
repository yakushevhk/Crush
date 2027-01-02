#!/usr/bin/env python3
"""Paired upstream/Blood proof for transcript wheel scroll clamping."""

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
ARTIFACT = ROOT / "docs" / "ux" / "tui-chat-scroll-clamps-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "chat-scroll-clamps"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
STATES = ["base", "top", "top_extra", "down_one", "bottom", "bottom_extra"]


def capture(session, path):
    result = bp.tmux("capture-pane", "-t", session, "-p", "-e")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout)
    return result.stdout


def send_mouse(session, sequence):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def wheel_event(button, x=20, y=5):
    return f"\x1b[<{button};{x + 1};{y + 1}M"


def wheel_steps(session, button, count):
    # Keep events outside upstream's 16ms wheel-coalescing window so each one
    # is a real scroll step rather than a single coalesced event.
    for _ in range(count):
        send_mouse(session, wheel_event(button))
        time.sleep(0.035)


def wait_idle(session, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", bp.tmux("capture-pane", "-t", session, "-p").stdout)
        if re.search(r"(?:^|\n)\s*(?:>|:::) Ready", text):
            return
        time.sleep(0.05)
    raise AssertionError("idle editor prompt did not settle")


def run_case(binary, side, case, root, server):
    project = root / "project"
    if not project.exists():
        project = bp.make_project(root, server.server_port)
    data = root / f"data-{case['name']}-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, case["cols"], case["rows"], "sc" + case["name"][:2] + side[:2], global_data=root / f"global-{case['name']}-{side}")
    snaps = {}
    cursors = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, "lines_80")
        bp.wait_token(session, "line079", timeout=8)
        wait_idle(session)
        time.sleep(0.2)
        snaps["base"] = capture(session, RAW_DIR / f"{case['name']}-base-{side}.sgr.txt")
        cursors["base"] = cursor_state(session)
        wheel_steps(session, 64, 25)
        time.sleep(0.15)
        snaps["top"] = capture(session, RAW_DIR / f"{case['name']}-top-{side}.sgr.txt")
        cursors["top"] = cursor_state(session)
        wheel_steps(session, 64, 1)
        time.sleep(0.12)
        snaps["top_extra"] = capture(session, RAW_DIR / f"{case['name']}-top_extra-{side}.sgr.txt")
        cursors["top_extra"] = cursor_state(session)
        wheel_steps(session, 65, 1)
        time.sleep(0.12)
        snaps["down_one"] = capture(session, RAW_DIR / f"{case['name']}-down_one-{side}.sgr.txt")
        cursors["down_one"] = cursor_state(session)
        wheel_steps(session, 65, 25)
        time.sleep(0.15)
        snaps["bottom"] = capture(session, RAW_DIR / f"{case['name']}-bottom-{side}.sgr.txt")
        cursors["bottom"] = cursor_state(session)
        wheel_steps(session, 65, 1)
        time.sleep(0.12)
        snaps["bottom_extra"] = capture(session, RAW_DIR / f"{case['name']}-bottom_extra-{side}.sgr.txt")
        cursors["bottom_extra"] = cursor_state(session)
        return {"snaps": snaps, "cursors": cursors}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_chat_scroll_clamps.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = [
        {"name": "narrow", "cols": 80, "rows": 24},
        {"name": "wide", "cols": 120, "rows": 30},
    ]
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="chat-scroll-clamps-"))
    shutil.rmtree(RAW_DIR, ignore_errors=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    errors = []
    comparisons = 0
    case_results = {}
    try:
        for case in cases:
            case_root = root / case["name"]
            case_root.mkdir()
            up = run_case(upstream, "upstream", case, case_root, server)
            candidate = run_case(blood, "blood", case, case_root, server)
            case_errors = []
            states = {}
            for state in STATES:
                state_errors = []
                comparisons += 1
                if up["cursors"][state]["visible"] != candidate["cursors"][state]["visible"]:
                    state_errors.append(f"cursor visibility {up['cursors'][state]!r} != {candidate['cursors'][state]!r}")
                comparisons += 1
                canonical = compare_sgr_lines(up["snaps"][state].splitlines(), candidate["snaps"][state].splitlines(), canonical=True, normalize_placeholders=True)
                if canonical["rows"] != 0 or canonical["cells"] != 0:
                    state_errors.append(f"canonical mismatch rows={canonical['rows']} cells={canonical['cells']}")
                states[state] = {"pass": not state_errors, "canonical_cell_sgr": canonical, "cursor_upstream": up["cursors"][state], "cursor_blood": candidate["cursors"][state], "errors": state_errors}
                case_errors.extend(f"{state}: {x}" for x in state_errors)
            case_results[case["name"]] = {"pass": not case_errors, "geometry": {"cols": case["cols"], "rows": case["rows"]}, "overscroll_events_each_direction": 26, "states": states, "errors": case_errors}
            errors.extend(f"{case['name']}: {x}" for x in case_errors)
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
    passed = not errors
    artifact = {
        "proof": "paired upstream/Blood transcript wheel maximum/top/bottom scroll clamping lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"type": "tmux canonical cells+SGR", "geometries": [[80, 24], [120, 30]]},
        "upstream_binary": str(upstream),
        "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": case_results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "simple numbered `lines_80` transcript at bottom, then 25 uncoalesced wheel-up events, one extra top overscroll event, one wheel-down step, 25 uncoalesced wheel-down events, and one extra bottom overscroll event at narrow 80x24 and wide 120x30. Exact canonical cells+SGR and cursor visibility are compared. Keyboard scrolling, resize reflow, item-aware partial-item boundary breadth, fractional scroll speeds, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:30], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
