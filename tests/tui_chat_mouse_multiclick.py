#!/usr/bin/env python3
"""Paired upstream/Blood proof for chat mouse double/triple-click copy."""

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
ARTIFACT = ROOT / "docs" / "ux" / "tui-chat-mouse-multiclick-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "chat-mouse-multiclick"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
OSC52 = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x07")
STATES = ["final_press", "release", "copied"]
CLICK_ZERO = (11, 3)  # center of beta in row four: "alpha beta gamma"


def capture(session, path):
    result = bp.tmux("capture-pane", "-t", session, "-p", "-e")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout)
    return result.stdout


def send_mouse(session, sequence):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def mouse_sequence(button, x, y, release=False):
    return f"\x1b[<{button};{x + 1};{y + 1}{'m' if release else 'M'}"


def cursor_state_at(session):
    return cursor_state(session)


def run_case(binary, side, case, clicks, positions, release_gap, root, server):
    project = root / "project"
    if not project.exists():
        project = bp.make_project(root, server.server_port)
    data = root / f"data-{side}"
    data.mkdir()
    cap = root / f"wire-{side}.bin"
    session, _pid = bp.launch(binary, side, project, data, 80, 24, "mm" + case[:5] + side[:2], global_data=root / (side + "-global"))
    snaps = {}
    cursors = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, "words_x")
        bp.wait_token(session, "line005", timeout=8)
        bp.wait_token(session, "synthetic-model", timeout=8)
        time.sleep(0.25)
        subprocess.run(["tmux", "pipe-pane", "-t", session, "-o", f"cat >> {cap}"], check=True)
        for index in range(clicks):
            final = index == clicks - 1
            send_mouse(session, mouse_sequence(0, positions[index][0], positions[index][1]))
            time.sleep(0.10 if final else 0.05)
            if final:
                snaps["final_press"] = capture(session, RAW_DIR / f"{case}-final_press-{side}.sgr.txt")
                cursors["final_press"] = cursor_state_at(session)
            send_mouse(session, mouse_sequence(0, positions[index][0], positions[index][1], release=True))
            time.sleep(0.10 if final else release_gap)
            if final:
                snaps["release"] = capture(session, RAW_DIR / f"{case}-release-{side}.sgr.txt")
                cursors["release"] = cursor_state_at(session)
        time.sleep(0.55)
        snaps["copied"] = capture(session, RAW_DIR / f"{case}-copied-{side}.sgr.txt")
        cursors["copied"] = cursor_state_at(session)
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
        raise SystemExit("usage: tui_chat_mouse_multiclick.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = [
        ("double_word", 2, [CLICK_ZERO, CLICK_ZERO], 0.10, b"beta"),
        ("triple_line", 3, [CLICK_ZERO, CLICK_ZERO, CLICK_ZERO], 0.10, b"alpha beta gamma"),
        ("slow_repeat", 2, [CLICK_ZERO, CLICK_ZERO], 0.45, None),
        ("far_repeat", 2, [CLICK_ZERO, (CLICK_ZERO[0] + 3, CLICK_ZERO[1])], 0.10, None),
    ]
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="chat-mouse-multiclick-proof-"))
    shutil.rmtree(RAW_DIR, ignore_errors=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    errors = []
    comparisons = 0
    case_results = {}
    try:
        for case, clicks, positions, release_gap, expected_bytes in cases:
            case_root = root / case
            case_root.mkdir()
            up = run_case(upstream, "upstream", case, clicks, positions, release_gap, case_root, server)
            candidate = run_case(blood, "blood", case, clicks, positions, release_gap, case_root, server)
            case_errors = []
            expected_payload = base64.b64encode(expected_bytes).decode() if expected_bytes is not None else None
            comparisons += 1
            if up["payloads"] != candidate["payloads"]:
                case_errors.append(f"OSC52 payloads {up['payloads']!r} != {candidate['payloads']!r}")
            comparisons += 1
            expected_payloads = [expected_payload] if expected_payload is not None else []
            if candidate["payloads"] != expected_payloads:
                case_errors.append(f"Blood OSC52 payloads {candidate['payloads']!r} != expected {expected_payloads!r}")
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
            case_results[case] = {
                "pass": not case_errors,
                "click_count": clicks,
                "clicks_zero_based": positions,
                "osc52_payloads_upstream": up["payloads"],
                "osc52_payloads_blood": candidate["payloads"],
                "expected_decoded": expected_bytes.decode() if expected_bytes is not None else "",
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
        "proof": "paired upstream/Blood chat mouse double/triple-click copy lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 80, "rows": 24, "type": "tmux canonical cells+SGR plus pipe-pane OSC52 wire"},
        "upstream_binary": str(upstream),
        "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": case_results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "double-click ASCII word selection and triple-click visual-line selection in one simple assistant paragraph at 80x24, including exact fg231/bg63 inverse rendering, 400ms click-window/coordinate-tolerance negative lifecycle, 400ms delayed automatic OSC52 copy, copied clear state, notice lifecycle, and cursor visibility. UAX#29 Unicode word segmentation breadth, cross-row/multi-item drag, edge auto-scroll, markdown/tool/user-item breadth, wide layout, native clipboard behavior, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:20], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
