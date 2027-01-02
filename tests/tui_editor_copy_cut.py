#!/usr/bin/env python3
"""Paired upstream/Blood proof for editor copy/cut clipboard lifecycle."""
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
from tui_runtime_block_wire import cursor_state
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import parse_cells, blank_dynamic_placeholders

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "docs" / "ux" / "tui-editor-copy-cut-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "editor-copy-cut"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
OSC52 = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x07")


def literal(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", text], check=True)


def multiline(session):
    literal(session, "one")
    bp.send(session, "C-j")
    literal(session, "two")


def run_case(binary, side, case, root, server):
    project = bp.make_project(root / side, server.server_port)
    data = project / "data"
    data.mkdir()
    cap = root / f"wire-{side}.bin"
    extra_env = "DISPLAY= WAYLAND_DISPLAY=" if case == "paste_empty_clipboard" else ""
    session, _pid = bp.launch(binary, side, project, data, 60, 30, "ccp" + side + case, global_data=root / (side + "-global"), extra_env=extra_env)
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} {case} did not reach landing")
        subprocess.run(["tmux", "pipe-pane", "-t", session, "-o", f"cat >> {cap}"], check=True)
        if case == "copy_multiline":
            multiline(session)
            bp.send(session, "C-Home", "S-Down", "S-Right", "S-Right")
            literal(session, "\x1b[99;6u")
        elif case == "copy_selection":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right")
            literal(session, "\x1b[99;6u")
        elif case == "cut_selection":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right")
            literal(session, "\x1b[120;6u")
        elif case == "copy_no_selection":
            literal(session, "hello")
            literal(session, "\x1b[99;6u")
        elif case == "paste_after_copy":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right")
            literal(session, "\x1b[99;6u")
            time.sleep(0.15)
            bp.send(session, "C-u")
            time.sleep(0.1)
            literal(session, "\x1b[118;6u")
        elif case == "paste_replaces_selection":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right")
            literal(session, "\x1b[99;6u")
            time.sleep(0.15)
            bp.send(session, "C-e", "S-Left", "S-Left")
            time.sleep(0.1)
            literal(session, "\x1b[118;6u")
        elif case == "paste_empty_clipboard":
            literal(session, "\x1b[118;6u")
        else:
            raise RuntimeError(case)
        time.sleep(0.55)
        raw = capture_sgr(session, RAW_DIR / f"{case}-{side}.sgr.txt")
        lines = raw.splitlines()
        rows = [blank_dynamic_placeholders(parse_cells(lines[row])) if row < len(lines) else [] for row in range(24, 29)]
        subprocess.run(["tmux", "pipe-pane", "-t", session], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        time.sleep(0.08)
        wire = cap.read_bytes() if cap.exists() else b""
        payloads = [match.group(1).decode("ascii") for match in OSC52.finditer(wire)]
        return {"cursor": cursor_state(session), "rows": rows, "raw": raw, "payloads": payloads, "wire_len": len(wire)}
    finally:
        subprocess.run(["tmux", "pipe-pane", "-t", session], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        subprocess.run(["tmux", "kill-session", "-t", session], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_copy_cut.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = ["copy_selection", "copy_multiline", "cut_selection", "copy_no_selection", "paste_after_copy", "paste_replaces_selection", "paste_empty_clipboard"]
    expected_payloads = {
        "copy_selection": [base64.b64encode(b"he").decode()],
        "copy_multiline": [base64.b64encode(b"one\ntw").decode()],
        "cut_selection": [base64.b64encode(b"he").decode()],
        "copy_no_selection": [],
        "paste_after_copy": [base64.b64encode(b"he").decode()],
        "paste_replaces_selection": [base64.b64encode(b"he").decode()],
        "paste_empty_clipboard": [],
    }
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-copy-cut-proof-"))
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    results = {}
    errors = []
    comparisons = 0
    try:
        for case in cases:
            case_root = root / case
            up = run_case(upstream, "upstream", case, case_root, server)
            candidate = run_case(blood, "blood", case, case_root, server)
            case_errors = []
            comparisons += 1
            if up["cursor"] != candidate["cursor"]:
                case_errors.append(f"cursor {up['cursor']!r} != {candidate['cursor']!r}")
            comparisons += 1
            if up["payloads"] != candidate["payloads"]:
                case_errors.append(f"OSC52 payloads {up['payloads']!r} != {candidate['payloads']!r}")
            comparisons += 1
            if candidate["payloads"] != expected_payloads[case]:
                case_errors.append(f"Blood OSC52 payloads {candidate['payloads']!r} != expected {expected_payloads[case]!r}")
            row_diffs = []
            for index, (a, b) in enumerate(zip(up["rows"], candidate["rows"])):
                comparisons += 1
                diff = compare_rows(a, b)["cells"]
                row_diffs.append(diff)
                if diff != 0:
                    case_errors.append(f"row{24 + index} canonical mismatch ({diff})")
            results[case] = {
                "pass": not case_errors,
                "cursor_upstream": up["cursor"],
                "cursor_blood": candidate["cursor"],
                "osc52_payloads_upstream": up["payloads"],
                "osc52_payloads_blood": candidate["payloads"],
                "wire_bytes_upstream": up["wire_len"],
                "wire_bytes_blood": candidate["wire_len"],
                "row_canonical_cell_diffs": row_diffs,
                "errors": case_errors,
            }
            (RAW_DIR / f"{case}-upstream.txt").write_text(up["raw"])
            (RAW_DIR / f"{case}-blood.txt").write_text(candidate["raw"])
            errors.extend(f"{case}: {x}" for x in case_errors)
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
    passed = not errors
    artifact = {
        "proof": "paired upstream/Blood editor copy/cut OSC52 clipboard lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 60, "rows": 30, "type": "tmux capture canonical cells+SGR plus hardware cursor and pipe-pane output wire"},
        "upstream_binary": str(upstream),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "ctrl+shift+c/x CSI-u copy/cut of ASCII and multiline selections at 60x30, exact OSC52 c payload, visual info notice, editor mutation/no-op behavior, ctrl+shift+v same-process clipboard text paste, selection replacement, and unsupported-empty error notice; native desktop clipboard verification/failure fallback, native desktop clipboard reads/writes across processes, terminal encoder variants, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:20], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
