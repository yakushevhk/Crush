#!/usr/bin/env python3
"""Paired upstream/Blood proof for keyboard textarea selection lifecycle."""
import hashlib
import json
import pathlib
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
from cell_sgr_compare import parse_cells

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "docs" / "ux" / "tui-editor-selection-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "editor-selection"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"


def literal(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", text], check=True)


def paste_text(session, text):
    literal(session, "\x1b[200~" + text + "\x1b[201~")


def seeded_multiline(session):
    literal(session, "one")
    bp.send(session, "C-j")
    literal(session, "two")
    bp.send(session, "C-j")
    literal(session, "three")


def run_case(binary, side, case, root, server):
    project = bp.make_project(root / side, server.server_port)
    data = project / "data"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 60, 30, "sel" + side + case, global_data=root / (side + "-global"))
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} {case} did not reach landing")
        if case == "shift_right":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right")
        elif case == "shift_word_right":
            literal(session, "hello")
            bp.send(session, "C-a", "C-S-Right")
        elif case == "shift_lines_down":
            seeded_multiline(session)
            bp.send(session, "C-Home", "S-Down", "S-Down")
        elif case == "shift_backward":
            seeded_multiline(session)
            bp.send(session, "C-End", "S-Left", "S-Left", "S-Left")
        elif case == "shift_word_backward":
            seeded_multiline(session)
            bp.send(session, "C-End", "C-S-Left")
        elif case == "select_all":
            literal(session, "hello")
            literal(session, "\x1b[97;6u")
        elif case == "delete_selection":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right", "BSpace")
        elif case == "type_replaces_selection":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right")
            literal(session, "X")
        elif case == "newline_replaces_selection":
            seeded_multiline(session)
            bp.send(session, "C-Home", "S-Down", "S-Down", "C-j")
        elif case == "paste_replaces_selection":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right")
            paste_text(session, "ZZ")
        elif case == "movement_clears_selection":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right", "Right")
        elif case == "ctrl_home_clears_selection":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right", "C-Home")
        elif case == "softwrap_shift_down":
            literal(session, "a" * 80)
            bp.send(session, "C-a", "S-Down")
        elif case == "softwrap_select_all":
            literal(session, "a" * 80)
            bp.send(session, "C-a")
            literal(session, "\x1b[97;6u")
        elif case == "select_all_preserves_caret":
            literal(session, "hello")
            bp.send(session, "C-a")
            literal(session, "\x1b[97;6u")
            time.sleep(0.12)
            bp.send(session, "Right")
        else:
            raise RuntimeError(case)
        time.sleep(0.34)
        raw = capture_sgr(session, RAW_DIR / f"{case}-{side}.sgr.txt")
        lines = raw.splitlines()
        rows = [parse_cells(lines[row]) if row < len(lines) else [] for row in range(24, 28)]
        return {"cursor": cursor_state(session), "rows": rows, "raw": raw}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_selection.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = [
        "shift_right",
        "shift_word_right",
        "shift_lines_down",
        "shift_backward",
        "shift_word_backward",
        "select_all",
        "delete_selection",
        "type_replaces_selection",
        "newline_replaces_selection",
        "paste_replaces_selection",
        "movement_clears_selection",
        "ctrl_home_clears_selection",
        "softwrap_shift_down",
        "softwrap_select_all",
        "select_all_preserves_caret",
    ]
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-selection-proof-"))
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
                if case != "select_all":
                    case_errors.append(f"cursor {up['cursor']!r} != {candidate['cursor']!r}")
                else:
                    case_errors.append(f"select-all cursor decoder mismatch {up['cursor']!r} != {candidate['cursor']!r}")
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
        "proof": "paired upstream/Blood textarea keyboard selection lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 60, "rows": 30, "type": "tmux capture canonical cells+SGR plus hardware cursor"},
        "upstream_binary": str(upstream),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "ASCII keyboard selection movement/rendering across short logical lines, select-all CSI-u fixture, selection-aware delete/type/newline/paste replacement, and ordinary movement clearing at 60x30; copy/cut clipboard backend, mouse selection, softwrap selection edge cases, Unicode widths, select-all terminal encoder ambiguity, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:20], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
