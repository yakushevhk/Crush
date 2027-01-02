#!/usr/bin/env python3
"""Paired upstream/Blood proof for textarea transform/navigation keys.

The measured fixture is the landing editor at 60x30. It covers upstream
bubbles textarea word-case commands, character transpose, and input begin/end
navigation through both alt+</alt+> and ctrl+home/ctrl+end. The proof compares
canonical terminal cells+SGR and hardware cursor positions; it is ASCII-only
and does not claim selection, mouse-selection, pageup/pagedown, Unicode full
case mapping, or pixel parity.
"""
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
ARTIFACT = ROOT / "docs" / "ux" / "tui-editor-transform-keys-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "editor-transform-keys"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"


def literal(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", text], check=True)


def run_case(binary, side, case, root, server):
    project = bp.make_project(root / side, server.server_port)
    data = project / "data"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 60, 30, "xform" + side + case, global_data=root / (side + "-global"))
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} {case} did not reach landing")
        marks = {}

        def mark(name):
            time.sleep(0.14)
            marks[name] = cursor_state(session)

        if case == "uppercase_end_noop":
            literal(session, "foo bar")
            bp.send(session, "M-u")
        elif case == "uppercase_home":
            literal(session, "  foo")
            bp.send(session, "C-a", "M-u")
        elif case == "lowercase_home":
            literal(session, "Foo BAR")
            bp.send(session, "C-a", "M-l")
        elif case == "capitalize_home":
            literal(session, "fOO bar")
            bp.send(session, "C-a", "M-c")
        elif case == "capitalize_middle":
            literal(session, "foo bar")
            bp.send(session, "C-a", "Right", "Right", "M-c")
        elif case == "uppercase_after_newline":
            literal(session, "ab")
            bp.send(session, "C-j")
            literal(session, "cd")
            literal(session, "\x1b<")
            bp.send(session, "M-f")
            mark("after_word_right")
            bp.send(session, "M-u")
        elif case == "transpose_end":
            literal(session, "ab")
            bp.send(session, "C-t")
        elif case == "transpose_middle":
            literal(session, "abc")
            bp.send(session, "Left", "C-t")
        elif case == "transpose_line_start":
            literal(session, "ab")
            bp.send(session, "C-j")
            literal(session, "cd")
            bp.send(session, "C-a", "C-t")
        elif case == "transpose_one_character":
            literal(session, "a")
            bp.send(session, "C-t")
        elif case == "alt_input_begin":
            literal(session, "one")
            bp.send(session, "C-j")
            literal(session, "two")
            literal(session, "\x1b<")
        elif case == "alt_input_end":
            literal(session, "one")
            bp.send(session, "C-j")
            literal(session, "two")
            literal(session, "\x1b<")
            mark("after_begin")
            literal(session, "\x1b>")
        elif case == "ctrl_input_begin":
            literal(session, "one")
            bp.send(session, "C-j")
            literal(session, "two")
            bp.send(session, "C-Home")
        elif case == "ctrl_input_end":
            literal(session, "one")
            bp.send(session, "C-j")
            literal(session, "two")
            bp.send(session, "C-Home")
            mark("after_begin")
            bp.send(session, "C-End")
        else:
            raise RuntimeError(case)
        time.sleep(0.32)
        raw = capture_sgr(session, RAW_DIR / f"{case}-{side}.sgr.txt")
        lines = raw.splitlines()
        rows = [parse_cells(lines[row]) if row < len(lines) else [] for row in range(24, 27)]
        return {"cursor": cursor_state(session), "marks": marks, "rows": rows, "raw": raw}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_transform_keys.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = [
        "uppercase_end_noop",
        "uppercase_home",
        "lowercase_home",
        "capitalize_home",
        "capitalize_middle",
        "uppercase_after_newline",
        "transpose_end",
        "transpose_middle",
        "transpose_line_start",
        "transpose_one_character",
        "alt_input_begin",
        "alt_input_end",
        "ctrl_input_begin",
        "ctrl_input_end",
    ]
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-transform-proof-"))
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
            for key in sorted(set(up["marks"]) | set(candidate["marks"])):
                comparisons += 1
                if up["marks"].get(key) != candidate["marks"].get(key):
                    case_errors.append(f"{key} {up['marks'].get(key)!r} != {candidate['marks'].get(key)!r}")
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
                "marks_upstream": up["marks"],
                "marks_blood": candidate["marks"],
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
        "proof": "paired upstream/Blood textarea transform/navigation key lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 60, "rows": 30, "type": "tmux capture canonical cells+SGR plus hardware cursor"},
        "upstream_binary": str(upstream),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "ASCII alt+u/alt+l/alt+c word-case transforms, ctrl+t transpose, alt+</alt+> and ctrl+home/ctrl+end input begin/end at 60x30; selections, mouse selection, pageup/pagedown softwrap paging, Unicode full case/title mapping, terminal encoder breadth, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:16], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
