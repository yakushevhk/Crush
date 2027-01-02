#!/usr/bin/env python3
"""Paired upstream/Blood proof for rendered-markdown mouse highlight copy."""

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
ARTIFACT = ROOT / "docs" / "ux" / "tui-chat-markdown-mouse-copy-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "chat-markdown-mouse-copy"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
OSC52 = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x07")
STATES = ["mouse_down", "drag", "release", "copied"]
CASES = [
    ("bold", "markdown_mouse", "quote line", (12, 5), (16, 5), b"bol"),
    ("codepad", "markdown_mouse", "quote line", (21, 5), (28, 5), b"`code`"),
    ("codeinner", "markdown_mouse", "quote line", (22, 5), (26, 5), b"`cod"),
    ("link", "markdown_mouse", "quote line", (33, 5), (37, 5), b"lin"),
    ("list", "markdown_mouse", "quote line", (2, 7), (11, 7), "• item o".encode()),
    ("quote", "markdown_mouse", "quote line", (3, 10), (14, 10), "│ quote lin".encode()),
    ("cross", "markdown_mouse", "quote line", (12, 5), (11, 7), b"bold and `code` plus link https://example.com.\n\n\xe2\x80\xa2 item o"),
    ("list_cross", "markdown_mouse", "quote line", (3, 7), (10, 8), "\u2022 item one\n\u2022 item".encode()),
    ("wrap_short_forward", "markdown_wrap_mouse", "upsilon", (66, 5), (10, 6), b"delta\nepsilon"),
    ("wrap_short_reverse", "markdown_wrap_mouse", "upsilon", (10, 6), (66, 5), b"delta\nepsilon"),
    ("wrap_long_forward", "markdown_wrap_mouse", "upsilon", (5, 5), (10, 6), b"pha bold and `code` plus link https://example.com then gamma delta epsilon"),
    ("wrap_long_reverse", "markdown_wrap_mouse", "upsilon", (10, 6), (5, 5), b"pha bold and `code` plus link https://example.com then gamma delta epsilon"),
    ("wrap_edge44", "markdown_wrap_mouse", "upsilon", (27, 5), (10, 6), b"us link https://example.com then gamma delta\nepsilon"),
    ("wrap_edge45", "markdown_wrap_mouse", "upsilon", (26, 5), (10, 6), b"lus link https://example.com then gamma delta epsilon"),
    ("scroll_short_forward", "markdown_scroll_mouse", "synthetic-model", (66, 8), (10, 9), b"delta\nepsilon", 1),
    ("scroll_short_reverse", "markdown_scroll_mouse", "synthetic-model", (10, 9), (66, 8), b"delta\nepsilon", 1),
]


def mouse_sequence(button, x, y, release=False):
    return f"\x1b[<{button};{x + 1};{y + 1}{'m' if release else 'M'}"


def send_mouse(session, sequence):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def capture(session, path):
    result = bp.tmux("capture-pane", "-t", session, "-p", "-e")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout)
    return result.stdout


def run_case(binary, side, case, prompt, wait_for, press, drag, wheel_up, root, server):
    project = root / "project"
    if not project.exists():
        project = bp.make_project(root, server.server_port)
    data = root / f"data-{side}"
    data.mkdir()
    cap = root / f"wire-{side}.bin"
    session, _pid = bp.launch(binary, side, project, data, 80, 24, "md" + case[:3] + side[:2], global_data=root / (side + "-global"))
    snaps = {}
    cursors = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, prompt)
        bp.wait_token(session, wait_for, timeout=8)
        bp.wait_token(session, "synthetic-model", timeout=8)
        time.sleep(0.45)
        for _ in range(wheel_up):
            send_mouse(session, mouse_sequence(64, 20, 5))
            time.sleep(0.12)
        if wheel_up:
            time.sleep(0.15)
            snaps["scrolled"] = capture(session, RAW_DIR / f"{case}-scrolled-{side}.sgr.txt")
            cursors["scrolled"] = cursor_state(session)
        subprocess.run(["tmux", "pipe-pane", "-t", session, "-o", f"cat >> {cap}"], check=True)
        send_mouse(session, mouse_sequence(0, press[0], press[1]))
        time.sleep(0.10)
        snaps["mouse_down"] = capture(session, RAW_DIR / f"{case}-mouse_down-{side}.sgr.txt")
        cursors["mouse_down"] = cursor_state(session)
        send_mouse(session, mouse_sequence(32, drag[0], drag[1]))
        time.sleep(0.10)
        snaps["drag"] = capture(session, RAW_DIR / f"{case}-drag-{side}.sgr.txt")
        cursors["drag"] = cursor_state(session)
        send_mouse(session, mouse_sequence(0, drag[0], drag[1], release=True))
        time.sleep(0.10)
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
        raise SystemExit("usage: tui_chat_markdown_mouse_copy.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="chat-markdown-mouse-copy-"))
    shutil.rmtree(RAW_DIR, ignore_errors=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    errors = []
    comparisons = 0
    case_results = {}
    try:
        for case, prompt, wait_for, press, drag, expected_bytes, *rest in CASES:
            wheel_up = rest[0] if rest else 0
            case_root = root / case
            up = run_case(upstream, "upstream", case, prompt, wait_for, press, drag, wheel_up, case_root, server)
            candidate = run_case(blood, "blood", case, prompt, wait_for, press, drag, wheel_up, case_root, server)
            case_errors = []
            expected_payload = base64.b64encode(expected_bytes).decode()
            comparisons += 1
            if up["payloads"] != candidate["payloads"]:
                case_errors.append(f"OSC52 payloads {up['payloads']!r} != {candidate['payloads']!r}")
            comparisons += 1
            if candidate["payloads"] != [expected_payload]:
                case_errors.append(f"Blood OSC52 payloads {candidate['payloads']!r} != expected {[expected_payload]!r}")
            states = {}
            for state in (["scrolled"] if wheel_up else []) + STATES:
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
                "gesture_zero_based": {"press": press, "drag_release": drag},
                "wheel_up_events": wheel_up,
                "osc52_payloads_upstream": up["payloads"],
                "osc52_payloads_blood": candidate["payloads"],
                "expected_decoded": expected_bytes.decode(),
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
        "proof": "paired upstream/Blood rendered-markdown mouse highlight copy lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 80, "rows": 24, "type": "tmux canonical cells+SGR plus pipe-pane OSC52 wire"},
        "upstream_binary": str(upstream),
        "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": case_results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "unwrapped ASCII markdown assistant rows at bottom-follow 80x24: bold marker removal, code-span padding sentinel copying back as backticks, flattened links, list bullet and quote bar transformation, cross-block paragraph/list copy with paragraph separation, adjacent-list hard-break joining, and upstream 45-cell-threshold word-wrap joining and one-step scrolled hit recovery, focused assistant-item gutter, exact fg231/bg63 inverse highlight, delayed OSC52 copy, notice, and cursor visibility. Additional scroll distances/directions, wrapped list/quote blocks, Unicode cell widths, tool cards, native clipboard behavior, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(CASES), "errors": errors[:20], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
