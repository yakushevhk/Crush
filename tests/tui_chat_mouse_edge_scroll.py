#!/usr/bin/env python3
"""Paired upstream/Blood proof for cross-item drag edge auto-scroll copy lifecycle."""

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
ARTIFACT = ROOT / "docs/ux/tui-chat-mouse-edge-scroll-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs/ux/chat-mouse-edge-scroll"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
OSC52 = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x07")
STATES = ["mouse_down", "drag_one", "drag_two", "release", "copied"]
EXPECTED = b"a000\n\naaa001\n\naaa002\n\nmulti_b\n\nbbb00"



def wait_capture_count(session, text, count, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = bp.tmux("capture-pane", "-t", session, "-p")
        if result.stdout.count(text) >= count:
            return
        time.sleep(0.05)
    raise RuntimeError(f"timed out waiting for {count} occurrences of {text!r}")

def capture(session, path):
    result = bp.tmux("capture-pane", "-t", session, "-p", "-e")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout)
    return result.stdout


def send_mouse(session, sequence):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def mouse_sequence(button, x, y, release=False):
    return f"\x1b[<{button};{x + 1};{y + 1}{'m' if release else 'M'}"


def run_case(binary, side, case, root, server):
    press, drag1, drag2 = case["press"], case["drag1"], case["drag2"]
    project = root / "project"
    if not project.exists():
        project = bp.make_project(root, server.server_port)
    data = root / f"data-{side}"
    data.mkdir()
    cap = root / f"wire-{side}.bin"
    session, _pid = bp.launch(binary, side, project, data, 80, 24, "mi" + case["name"].replace("_", "")[:5] + side[:2], global_data=root / (side + "-global"))
    snaps = {}
    cursors = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, "lines_5")
        bp.wait_token(session, "line004", timeout=8)
        time.sleep(0.25)
        bp.type_prompt(session, case["first_prompt"])
        bp.wait_token(session, case["first_wait"], timeout=8)
        bp.wait_token(session, "synthetic-model", timeout=8)
        time.sleep(0.15)
        bp.type_prompt(session, "multi_b")
        bp.wait_token(session, "bbb000", timeout=8)
        wait_capture_count(session, "synthetic-model", 2, timeout=8)
        time.sleep(0.20)
        for _ in range(2):
            send_mouse(session, mouse_sequence(64, 20, 5))
            time.sleep(0.15)
        time.sleep(0.15)
        subprocess.run(["tmux", "pipe-pane", "-t", session, "-o", f"cat >> {cap}"], check=True)
        send_mouse(session, mouse_sequence(0, press[0], press[1]))
        time.sleep(0.12)
        snaps["mouse_down"] = capture(session, RAW_DIR / f"{case['name']}-mouse_down-{side}.sgr.txt")
        cursors["mouse_down"] = cursor_state(session)
        send_mouse(session, mouse_sequence(32, drag1[0], drag1[1]))
        time.sleep(0.12)
        snaps["drag_one"] = capture(session, RAW_DIR / f"{case['name']}-drag_one-{side}.sgr.txt")
        cursors["drag_one"] = cursor_state(session)
        send_mouse(session, mouse_sequence(32, drag2[0], drag2[1]))
        time.sleep(0.12)
        snaps["drag_two"] = capture(session, RAW_DIR / f"{case['name']}-drag_two-{side}.sgr.txt")
        cursors["drag_two"] = cursor_state(session)
        send_mouse(session, mouse_sequence(0, drag2[0], drag2[1], release=True))
        time.sleep(0.12)
        snaps["release"] = capture(session, RAW_DIR / f"{case['name']}-release-{side}.sgr.txt")
        cursors["release"] = cursor_state(session)
        time.sleep(0.55)
        snaps["copied"] = capture(session, RAW_DIR / f"{case['name']}-copied-{side}.sgr.txt")
        cursors["copied"] = cursor_state(session)
        subprocess.run(["tmux", "pipe-pane", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.08)
        wire = cap.read_bytes() if cap.exists() else b""
        payloads = [match.group(1).decode("ascii") for match in OSC52.finditer(wire)]
        return {"snaps": snaps, "cursors": cursors, "payloads": payloads, "wire_len": len(wire)}
    finally:
        subprocess.run(["tmux", "pipe-pane", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_chat_mouse_edge_scroll.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = [
        {"name": "edge_user", "first_prompt": "multi_a", "first_wait": "aaa002", "press": (5, 5), "drag1": (8, 11), "drag2": (5, 13), "expected": b""},
        {"name": "edge_assistant", "first_prompt": "multi_a", "first_wait": "aaa002", "press": (5, 5), "drag1": (8, 11), "drag2": (5, 15), "expected": b""},
    ]
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="chat-mouse-multiitem-proof-"))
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
            expected_payload = base64.b64encode(case["expected"]).decode()
            comparisons += 1
            if up["payloads"] != candidate["payloads"]:
                case_errors.append(f"OSC52 payloads {up['payloads']!r} != {candidate['payloads']!r}")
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
                states[state] = {
                    "pass": not state_errors,
                    "canonical_cell_sgr": canonical,
                    "cursor_upstream": up["cursors"][state],
                    "cursor_blood": candidate["cursors"][state],
                    "errors": state_errors,
                }
                case_errors.extend(f"{state}: {x}" for x in state_errors)
            case_results[case["name"]] = {
                "pass": not case_errors,
                "gesture_zero_based": {"press": case["press"], "drag1": case["drag1"], "drag2_release": case["drag2"]},
                "osc52_payloads_upstream": up["payloads"],
                "osc52_payloads_blood": candidate["payloads"],
                "expected_decoded": case["expected"].decode(),
                "wire_bytes_upstream": up["wire_len"],
                "wire_bytes_blood": candidate["wire_len"],
                "states": states,
                "errors": case_errors,
            }
            errors.extend(f"{case['name']}: {x}" for x in case_errors)
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
    passed = not errors
    artifact = {
        "proof": "paired upstream/Blood cross-item drag edge auto-scroll copy lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 80, "rows": 24, "type": "tmux canonical cells+SGR plus pipe-pane OSC52 wire"},
        "upstream_binary": str(upstream),
        "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": case_results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "forward cross-item drags from a simple ASCII assistant item through assistant metadata and a following assistant item while the bottom terminal row triggers item-aware edge auto-scroll at 80x24. Exact item-aware gap consumption, inverse-cell persistence when upstream's item-relative HasHighlight coordinate quirk suppresses copying, empty OSC52 payload lifecycle, and cursor visibility are compared. Reverse edge drags, wider layouts, markdown/tool breadth, native clipboard behavior, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:20], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
