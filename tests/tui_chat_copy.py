#!/usr/bin/env python3
"""Paired upstream/Blood proof for selected chat message copy lifecycle."""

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
ARTIFACT = ROOT / "docs" / "ux" / "tui-chat-copy-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "chat-copy"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
OSC52 = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x07")
ASSISTANT_TEXT = b"line000\n\nline001\n\nline002\n\nline003\n\nline004\n\nline005\n\n"


def capture(session, path):
    result = bp.tmux("capture-pane", "-t", session, "-p", "-e")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout)
    return result.stdout


def run_case(binary, side, case, key, select_user, root, server):
    project = root / "project"
    if not project.exists():
        project = bp.make_project(root, server.server_port)
    data = root / f"data-{side}"
    data.mkdir()
    cap = root / f"wire-{side}.bin"
    session, _pid = bp.launch(binary, side, project, data, 80, 24, "chatcopy" + side[:2] + case, global_data=root / (side + "-global"))
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, "lines_6")
        bp.wait_token(session, "line005", timeout=8)
        bp.wait_token(session, "synthetic-model", timeout=8)
        time.sleep(0.25)
        subprocess.run(["tmux", "pipe-pane", "-t", session, "-o", f"cat >> {cap}"], check=True)
        bp.send(session, "Tab")
        time.sleep(0.18)
        if select_user:
            bp.send(session, "K")
            time.sleep(0.18)
        subprocess.run(["tmux", "send-keys", "-t", session, "-l", key], check=True)
        time.sleep(0.55)
        raw = capture(session, RAW_DIR / f"{case}-{side}.sgr.txt")
        cursor = cursor_state(session)
        subprocess.run(["tmux", "pipe-pane", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.08)
        wire = cap.read_bytes() if cap.exists() else b""
        payloads = [match.group(1).decode("ascii") for match in OSC52.finditer(wire)]
        return {"raw": raw, "cursor": cursor, "payloads": payloads, "wire_len": len(wire)}
    finally:
        subprocess.run(["tmux", "pipe-pane", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_chat_copy.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = [
        ("assistant_c", "c", False, base64.b64encode(ASSISTANT_TEXT).decode()),
        ("assistant_y", "y", False, base64.b64encode(ASSISTANT_TEXT).decode()),
        ("user_c", "c", True, base64.b64encode(b"lines_6").decode()),
        ("assistant_upper_c", "C", False, None),
        ("user_upper_y", "Y", True, None),
    ]
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="chat-copy-proof-"))
    shutil.rmtree(RAW_DIR, ignore_errors=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    results = {}
    errors = []
    comparisons = 0
    try:
        for case, key, select_user, expected in cases:
            case_root = root / case
            up = run_case(upstream, "upstream", case, key, select_user, case_root, server)
            candidate = run_case(blood, "blood", case, key, select_user, case_root, server)
            case_errors = []
            comparisons += 1
            if up["payloads"] != candidate["payloads"]:
                case_errors.append(f"OSC52 payloads {up['payloads']!r} != {candidate['payloads']!r}")
            comparisons += 1
            expected_payloads = [] if expected is None else [expected]
            if candidate["payloads"] != expected_payloads:
                case_errors.append(f"Blood OSC52 payloads {candidate['payloads']!r} != expected {expected_payloads!r}")
            comparisons += 1
            if up["cursor"]["visible"] != candidate["cursor"]["visible"]:
                case_errors.append(f"cursor visibility {up['cursor']!r} != {candidate['cursor']!r}")
            comparisons += 1
            canonical = compare_sgr_lines(up["raw"].splitlines(), candidate["raw"].splitlines(), canonical=True, normalize_placeholders=True)
            if canonical["rows"] != 0 or canonical["cells"] != 0:
                case_errors.append(f"canonical mismatch rows={canonical['rows']} cells={canonical['cells']}")
            results[case] = {
                "pass": not case_errors,
                "osc52_payloads_upstream": up["payloads"],
                "osc52_payloads_blood": candidate["payloads"],
                "expected_decoded": "" if expected is None else base64.b64decode(expected).decode(),
                "wire_bytes_upstream": up["wire_len"],
                "wire_bytes_blood": candidate["wire_len"],
                "cursor_upstream": up["cursor"],
                "cursor_blood": candidate["cursor"],
                "canonical_cell_sgr": canonical,
                "errors": case_errors,
            }
            errors.extend(f"{case}: {x}" for x in case_errors)
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
    passed = not errors
    artifact = {
        "proof": "paired upstream/Blood selected chat message copy lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 80, "rows": 24, "type": "tmux canonical cells+SGR plus pipe-pane OSC52 wire"},
        "upstream_binary": str(upstream),
        "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "chat-focused lowercase c/y copies of the selected simple text assistant item and K-selected user prompt at 80x24; exact OSC52 payload bytes, copied-message info notice visual lifecycle, and cursor visibility. Markdown structure beyond blank-separated plain paragraphs, tool/subagent copy formatting, uppercase bindings, mouse highlight copy, native cross-process clipboard verification/failure, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:20], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
