#!/usr/bin/env python3
"""Paired upstream/Blood proof for short-transcript chat mouse hit recovery."""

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
ARTIFACT = ROOT / "docs" / "ux" / "tui-chat-mouse-short-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "chat-mouse-short"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
OSC52 = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x07")
STATES = ["mouse_down", "drag", "release", "copied"]


def capture(session, path):
    result = bp.tmux("capture-pane", "-t", session, "-p", "-e")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout)
    return result.stdout


def mouse_sequence(button, x, y, release=False):
    return f"\x1b[<{button};{x + 1};{y + 1}{'m' if release else 'M'}"


def send_mouse(session, sequence):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def run_case(binary, side, case, prompt, wait_token, press, end, wheel_up_first, root, server):
    project = root / "project"
    if not project.exists():
        project = bp.make_project(root, server.server_port)
    data = root / f"data-{side}"
    data.mkdir()
    cap = root / f"wire-{side}.bin"
    session, _pid = bp.launch(binary, side, project, data, 80, 24, "ms" + case[:2] + side[:2], global_data=root / (side + "-global"))
    snaps = {}
    cursors = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, prompt)
        bp.wait_token(session, wait_token, timeout=8)
        time.sleep(0.45)
        for _ in range(wheel_up_first):
            send_mouse(session, "\x1b[<64;20;5M")
            time.sleep(0.06)
        if wheel_up_first:
            time.sleep(0.15)
        subprocess.run(["tmux", "pipe-pane", "-t", session, "-o", f"cat >> {cap}"], check=True)
        send_mouse(session, mouse_sequence(0, press[0], press[1]))
        time.sleep(0.12)
        snaps["mouse_down"] = capture(session, RAW_DIR / f"{case}-mouse_down-{side}.sgr.txt")
        cursors["mouse_down"] = cursor_state(session)
        send_mouse(session, mouse_sequence(32, end[0], end[1]))
        time.sleep(0.12)
        snaps["drag"] = capture(session, RAW_DIR / f"{case}-drag-{side}.sgr.txt")
        cursors["drag"] = cursor_state(session)
        send_mouse(session, mouse_sequence(0, end[0], end[1], release=True))
        time.sleep(0.12)
        snaps["release"] = capture(session, RAW_DIR / f"{case}-release-{side}.sgr.txt")
        cursors["release"] = cursor_state(session)
        time.sleep(0.55)
        snaps["copied"] = capture(session, RAW_DIR / f"{case}-copied-{side}.sgr.txt")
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
        raise SystemExit("usage: tui_chat_mouse_short.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = [
        ("user_row", "hello", "bench-response-hello", (3, 3), (8, 3), 0, b"hello"),
        ("assistant_row", "hello", "bench-response-hello", (3, 5), (12, 5), 0, b"bench-res"),
        ("scrolled_row", "lines_80", "line079", (3, 4), (10, 4), 1, b"line074"),
        ("scrolled_two_row", "lines_80", "line079", (3, 5), (10, 5), 2, b"line074"),
        ("scrolled_eight_row", "lines_80", "line079", (3, 5), (10, 5), 8, b"line071"),
    ]
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="chat-mouse-short-proof-"))
    shutil.rmtree(RAW_DIR, ignore_errors=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    errors = []
    comparisons = 0
    case_results = {}
    try:
        for case, prompt, wait_token, press, end, wheel_up_first, expected in cases:
            case_root = root / case
            case_root.mkdir()
            up = run_case(upstream, "upstream", case, prompt, wait_token, press, end, wheel_up_first, case_root, server)
            candidate = run_case(blood, "blood", case, prompt, wait_token, press, end, wheel_up_first, case_root, server)
            case_errors = []
            expected_payload = base64.b64encode(expected).decode()
            comparisons += 1
            if up["payloads"] != candidate["payloads"]:
                case_errors.append(f"OSC52 payloads {up['payloads']!r} != {candidate['payloads']!r}")
            comparisons += 1
            if candidate["payloads"] != [expected_payload]:
                case_errors.append(f"Blood OSC52 payloads {candidate['payloads']!r} != expected {[expected_payload]!r}")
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
            case_results[case] = {
                "pass": not case_errors,
                "gesture_zero_based": {"press": press, "drag_release": end, "wheel_up_first": wheel_up_first},
                "osc52_payloads_upstream": up["payloads"],
                "osc52_payloads_blood": candidate["payloads"],
                "expected_decoded": expected.decode(),
                "wire_bytes_upstream": up["wire_len"],
                "wire_bytes_blood": candidate["wire_len"],
                "states": states,
                "errors": case_errors,
            }
            errors.extend(f"{case}: {x}" for x in case_errors)
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
    passed = not errors
    artifact = {
        "proof": "paired upstream/Blood short-transcript chat mouse hit recovery and copy lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 80, "rows": 24, "type": "tmux canonical cells+SGR plus pipe-pane OSC52 wire"},
        "upstream_binary": str(upstream),
        "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": case_results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "short ASCII turns that fit entirely within the 80x24 transcript viewport plus a long numbered transcript after one, two, and eight upstream-shaped wheel-up steps. Exact user-row, assistant-row, and scrolled-row hit recovery, inverse-cell rendering, delayed OSC52 payloads `hello`, `bench-res`, `line074`, and `line071`, notice/copied lifecycle, and cursor visibility are compared. Wide layouts, maximum/top scroll clamping and wrapped rows, complex items, edge auto-scroll, native clipboard behavior, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:20], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
