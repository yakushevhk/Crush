#!/usr/bin/env python3
"""Paired upstream/Blood proof for textarea mouse placement/selection."""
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
ARTIFACT = ROOT / "docs" / "ux" / "tui-editor-mouse-selection-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "editor-mouse-selection"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"


def literal(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", text], check=True)


def mouse(session, kind, x, y):
    if kind == "release":
        # tmux injection of the lowercase-SGR release form is not decoded by
        # either binary in this fixture; both understand the legacy release
        # button-3 press-form used by tmux/xterm mouse reporting.
        literal(session, f"\x1b[<3;{x + 1};{y + 1}M")
    else:
        literal(session, f"\x1b[<{kind};{x + 1};{y + 1}M")


def multiline(session):
    literal(session, "one")
    bp.send(session, "C-j")
    literal(session, "two")
    bp.send(session, "C-j")
    literal(session, "three")


def run_case(binary, side, case, root, server):
    project = bp.make_project(root / side, server.server_port)
    data = project / "data"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 60, 30, "msl" + side + case, global_data=root / (side + "-global"))
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} {case} did not reach landing")
        if case == "multiline_drag":
            multiline(session)
        elif case == "softwrap_drag":
            literal(session, "a" * 80)
        else:
            literal(session, "hello")
        if case == "click_middle":
            mouse(session, 0, 8, 24)
            mouse(session, "release", 8, 24)
        elif case == "drag_forward":
            mouse(session, 0, 5, 24)
            mouse(session, 32, 7, 24)
            mouse(session, "release", 7, 24)
        elif case == "drag_backward":
            mouse(session, 0, 7, 24)
            mouse(session, 32, 5, 24)
            mouse(session, "release", 5, 24)
        elif case == "click_gutter":
            mouse(session, 0, 2, 24)
            mouse(session, "release", 2, 24)
        elif case == "click_past_end":
            mouse(session, 0, 20, 24)
            mouse(session, "release", 20, 24)
        elif case == "multiline_drag":
            mouse(session, 0, 5, 24)
            mouse(session, 32, 7, 25)
            mouse(session, "release", 7, 25)
        elif case == "click_no_selection":
            mouse(session, 0, 7, 24)
            mouse(session, "release", 7, 24)
        elif case == "softwrap_drag":
            mouse(session, 0, 5, 24)
            mouse(session, 32, 10, 25)
            mouse(session, "release", 10, 25)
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
        raise SystemExit("usage: tui_editor_mouse_selection.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = ["click_middle", "drag_forward", "drag_backward", "click_gutter", "click_past_end", "multiline_drag", "click_no_selection", "softwrap_drag"]
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-mouse-selection-proof-"))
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
        "proof": "paired upstream/Blood textarea mouse placement and selection lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 60, "rows": 30, "type": "tmux capture canonical cells+SGR plus hardware cursor; injected legacy mouse release form"},
        "upstream_binary": str(upstream),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "ASCII mouse click placement, forward/backward drag selection, multiline drag, gutter/past-end clamping, and zero-width release at 60x30; scrolling/trailing-space drag edge cases, Unicode widths, real terminal mouse encoder variants, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:20], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
