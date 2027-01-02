#!/usr/bin/env python3
"""Paired upstream/Blood proof for completed bash-tool mouse drag copy."""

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
ARTIFACT = ROOT / "docs" / "ux" / "tui-chat-tool-mouse-copy-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "chat-tool-mouse-copy"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
OSC52 = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x07")
STATES = ["mouse_down", "drag", "release", "copied"]
CASES = [
    ("forward", (5, 7), (20, 9), "printf tool-complete-0\n\n   tool-complete-".encode()),
    ("reverse", (20, 9), (5, 7), "printf tool-complete-0\n\n   tool-complete-".encode()),
    ("output_partial", (6, 9), (20, 9), b"tool-complete-"),
    ("command_partial", (8, 7), (18, 7), b"ntf tool-c"),
    ("cross_assistant", (5, 7), (10, 11), "printf tool-complete-0\n\n   tool-complete-0\n\ntool-fi".encode()),
    ("reverse_cross_assistant", (10, 11), (5, 7), "printf tool-complete-0\n\n   tool-complete-0\n\ntool-fi".encode()),
    ("header_to_command", (3, 5), (11, 7), "✓ Bash benchmark permission tool\n\n  printf".encode()),
    ("wide_forward", (5, 5), (20, 7), "printf tool-complete-0\n\n   tool-complete-".encode(), 120, 30),
    ("wide_reverse", (20, 7), (5, 5), "printf tool-complete-0\n\n   tool-complete-".encode(), 120, 30),
]


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def capture(session, path):
    result = bp.tmux("capture-pane", "-t", session, "-p", "-e")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout)
    return result.stdout


def send_mouse(session, sequence):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def send_key(session, key):
    subprocess.run(["tmux", "send-keys", "-t", session, key], check=True)


def mouse_sequence(button, x, y, release=False):
    return f"\x1b[<{button};{x + 1};{y + 1}{'m' if release else 'M'}"


def run_case(binary, side, case, press, drag, cols, rows, root, server):
    project = root / "project"
    if not project.exists():
        project = bp.make_project(root, server.server_port)
    data = root / f"data-{side}"
    data.mkdir()
    cap = root / f"wire-{side}.bin"
    session, _pid = bp.launch(binary, side, project, data, cols, rows, "tm" + case.replace("_", "")[:5] + side[:2], global_data=root / (side + "-global"))
    snaps = {}
    cursors = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, "tool0")
        time.sleep(1.0)
        send_key(session, "a")
        bp.wait_token(session, "synthetic-model", timeout=8)
        time.sleep(0.5)
        subprocess.run(["tmux", "pipe-pane", "-t", session, "-o", f"cat >> {cap}"], check=True)
        for key, seq, delay in [
            ("mouse_down", mouse_sequence(0, *press), 0.10),
            ("drag", mouse_sequence(32, *drag), 0.10),
            ("release", mouse_sequence(0, *drag, release=True), 0.10),
        ]:
            send_mouse(session, seq)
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
        return {"snaps": snaps, "cursors": cursors, "payloads": payloads, "decoded": decoded, "wire_len": len(wire)}
    finally:
        subprocess.run(["tmux", "pipe-pane", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_chat_tool_mouse_copy.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="chat-tool-mouse-copy-"))
    shutil.rmtree(RAW_DIR, ignore_errors=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    errors = []
    comparisons = 0
    case_results = {}
    try:
        for case, press, drag, expected_bytes, *rest in CASES:
            cols = rest[0] if rest else 80
            rows = rest[1] if rest else 24
            case_root = root / case
            up = run_case(upstream, "upstream", case, press, drag, cols, rows, case_root, server)
            candidate = run_case(blood, "blood", case, press, drag, cols, rows, case_root, server)
            case_errors = []
            comparisons += 1
            if up["payloads"] != candidate["payloads"]:
                case_errors.append(f"OSC52 payloads {up['decoded']!r} != {candidate['decoded']!r}")
            expected_text = expected_bytes.decode()
            if up["decoded"] != [expected_text]:
                case_errors.append(f"upstream payload {up['decoded']!r} != exact expected {expected_text!r}")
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
            case_results[case] = {"pass": not case_errors, "geometry": {"cols": cols, "rows": rows}, "gesture_zero_based": {"press": press, "drag_release": drag}, "osc52_decoded_upstream": up["decoded"], "osc52_decoded_blood": candidate["decoded"], "states": states, "errors": case_errors}
            errors.extend(f"{case}: {error}" for error in case_errors)
    finally:
        server.shutdown()
        shutil.rmtree(root, ignore_errors=True)
    artifact = {
        "suite": "tui_chat_tool_mouse_copy",
        "upstream_sha": UPSTREAM_SHA,
        "upstream_binary_sha256": sha256(upstream),
        "blood_binary_sha256": sha256(blood),
        "geometry": "80x24 plus bottom-follow 120x30",
        "pass": not errors,
        "comparisons": comparisons,
        "cases": len(CASES),
        "case_results": case_results,
        "errors": errors,
        "scope": "completed foreground bash tool cards in bottom-follow 80x24 and 120x30 transcripts after one approved deterministic synthetic tool turn; exact rendered header/command/output copy, forward/reverse same-card drags, partial rows, cross-item drags into the following assistant item, focus gutters, inverse-cell visuals, delayed OSC52, notice/copied clear lifecycle, and cursor visibility. Other tools, wrapped/scrolled/wide tool cards, running/canceled/error/parallel/nested cards, multiclick, native clipboard behavior, and pixel parity remain open",
    }
    ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
    ARTIFACT.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"pass": not errors, "comparisons": comparisons, "cases": len(CASES), "errors": errors, "artifact": str(ARTIFACT)}, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
