#!/usr/bin/env python3
"""Paired upstream/Blood proof for wrapped mouse copy at wide and scrolled positions."""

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
ARTIFACT = ROOT / "docs" / "ux" / "tui-chat-mouse-wrapped-positions-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "chat-mouse-wrapped-positions"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
OSC52 = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x07")
STATES = ["mouse_down", "drag_one", "drag_two", "release", "copied"]


def capture(session, path):
    result = bp.tmux("capture-pane", "-t", session, "-p", "-e")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout)
    return result.stdout


def send_mouse(session, sequence):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def mouse_sequence(button, x, y, release=False):
    return f"\x1b[<{button};{x + 1};{y + 1}{'m' if release else 'M'}"


def wait_idle(session, timeout=5.0):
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
    data = root / f"data-{side}"
    data.mkdir()
    cap = root / f"wire-{side}.bin"
    session, _pid = bp.launch(binary, side, project, data, case["cols"], case["rows"], "wp" + case["name"].replace("_", "")[:5] + side[:2], global_data=root / (side + "-global"))
    snaps = {}
    cursors = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        if case.get("scrollback_prompt"):
            bp.type_prompt(session, case["scrollback_prompt"])
            bp.wait_token(session, case["scrollback_wait"], timeout=8)
            wait_idle(session)
            time.sleep(0.15)
        bp.type_prompt(session, "wrap_alpha")
        bp.wait_token(session, "upsilon", timeout=8)
        wait_idle(session)
        time.sleep(0.2)
        if case.get("wheel_up"):
            for _ in range(case["wheel_up"]):
                send_mouse(session, mouse_sequence(64, 20, 5))
                time.sleep(0.12)
            time.sleep(0.15)
            snaps["scrolled"] = capture(session, RAW_DIR / f"{case['name']}-scrolled-{side}.sgr.txt")
            cursors["scrolled"] = cursor_state(session)
        subprocess.run(["tmux", "pipe-pane", "-t", session, "-o", f"cat >> {cap}"], check=True)
        press, drag1, drag2 = case["press"], case["drag1"], case["drag2"]
        for key, seq, delay in [
            ("mouse_down", mouse_sequence(0, *press), 0.10),
            ("drag_one", mouse_sequence(32, *drag1), 0.10),
            ("drag_two", mouse_sequence(32, *drag2), 0.10),
            ("release", mouse_sequence(0, *drag2, release=True), 0.10),
        ]:
            send_mouse(session, seq)
            time.sleep(delay)
            snaps[key] = capture(session, RAW_DIR / f"{case['name']}-{key}-{side}.sgr.txt")
            cursors[key] = cursor_state(session)
        time.sleep(0.55)
        snaps["copied"] = capture(session, RAW_DIR / f"{case['name']}-copied-{side}.sgr.txt")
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
        return {"snaps": snaps, "cursors": cursors, "payloads": payloads, "decoded": decoded, "wire_len": len(wire)}
    finally:
        subprocess.run(["tmux", "pipe-pane", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_chat_mouse_wrapped_positions.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = [
        {"name": "wide_bottom", "cols": 120, "rows": 30, "press": (5, 3), "drag1": (10, 3), "drag2": (10, 4)},
        {"name": "narrow_scrolled", "cols": 80, "rows": 24, "scrollback_prompt": "lines_30", "scrollback_wait": "line029", "wheel_up": 1, "press": (5, 13), "drag1": (10, 13), "drag2": (10, 14)},
        {"name": "wide_scrolled", "cols": 120, "rows": 30, "scrollback_prompt": "lines_30", "scrollback_wait": "line029", "wheel_up": 1, "press": (5, 19), "drag1": (10, 19), "drag2": (10, 20)},
        {"name": "narrow_reverse", "cols": 80, "rows": 24, "scrollback_prompt": "lines_30", "scrollback_wait": "line029", "wheel_up": 1, "press": (15, 14), "drag1": (10, 13), "drag2": (5, 13)},
        {"name": "wide_reverse", "cols": 120, "rows": 30, "scrollback_prompt": "lines_30", "scrollback_wait": "line029", "wheel_up": 1, "press": (15, 20), "drag1": (10, 19), "drag2": (5, 19)},
        {"name": "wide_two_up", "cols": 120, "rows": 30, "scrollback_prompt": "lines_30", "scrollback_wait": "line029", "wheel_up": 2, "press": (5, 20), "drag1": (10, 20), "drag2": (10, 21)},
    ]
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="chat-mouse-wrapped-positions-"))
    shutil.rmtree(RAW_DIR, ignore_errors=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    errors = []
    comparisons = 0
    case_results = {}
    try:
        for case in cases:
            case_root = root / case["name"]
            up = run_case(upstream, "upstream", case, case_root, server)
            candidate = run_case(blood, "blood", case, case_root, server)
            case_errors = []
            comparisons += 1
            if up["payloads"] != candidate["payloads"]:
                case_errors.append(f"OSC52 payloads {up['decoded']!r} != {candidate['decoded']!r}")
            states = {}
            state_names = (["scrolled"] if case.get("wheel_up") else []) + STATES
            for state in state_names:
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
            case_results[case["name"]] = {"pass": not case_errors, "geometry": {"cols": case["cols"], "rows": case["rows"]}, "gesture_zero_based": {"press": case["press"], "drag1": case["drag1"], "drag2_release": case["drag2"]}, "wheel_up_events": case.get("wheel_up", 0), "osc52_decoded_upstream": up["decoded"], "osc52_decoded_blood": candidate["decoded"], "states": states, "errors": case_errors}
            errors.extend(f"{case['name']}: {x}" for x in case_errors)
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
    passed = not errors
    artifact = {
        "proof": "paired upstream/Blood wrapped mouse hit/copy lifecycle at wide and scrolled transcript positions",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"type": "tmux canonical cells+SGR plus pipe-pane OSC52 wire", "geometries": [[120, 30], [80, 24]]},
        "upstream_binary": str(upstream),
        "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": case_results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "simple ASCII soft-wrapped assistant paragraph in bottom-follow wide layout and after one or two wheel-up scroll steps in narrow/wide layouts, including reverse drags and drags that enter the assistant-info item after edge auto-scroll; exact canonical cells+SGR/cursor/OSC52 in the recorded states. Additional scroll distances/directions, cross-item wrapped breadth, item-aware markdown/tool copy, UAX#29, native clipboard and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:30], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
