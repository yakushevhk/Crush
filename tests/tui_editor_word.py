#!/usr/bin/env python3
"""Paired upstream/Blood proof for editor word movement and kill keys.

The measured fixture is the landing editor at 60x30. It covers upstream's
whitespace-only word movement across punctuation, ctrl+w/ctrl+u/ctrl+k line
merge behavior, and alt/ctrl delete-word-forward chords. It is deliberately
ASCII-only: Unicode word/cursor behavior and ambiguous terminal ctrl+backspace
encodings are separate open parity work.
"""
import hashlib
import json
import pathlib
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
ARTIFACT = ROOT / "docs" / "ux" / "tui-editor-word-proof-2026-12-31.json"
RAW_DIR = ROOT / "docs" / "ux" / "editor-word"
UPSTREAM = pathlib.Path("/tmp/crush-upstream-bin")
BLOOD = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path("/tmp/crush-blood-editorword2")


def literal(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", text], check=True)


def run_case(binary, side, case, root, server):
    project = bp.make_project(root / side, server.server_port)
    data = project / "data"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 60, 30, "wordproof" + side + case, global_data=root / (side + "-global"))
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        marks = {}

        def mark(name):
            time.sleep(0.14)
            marks[name] = cursor_state(session)

        if case == "ctrlw_end":
            literal(session, "alpha beta")
            bp.send(session, "C-w")
        elif case == "ctrlw_spaces":
            literal(session, "alpha beta   ")
            bp.send(session, "C-w")
        elif case == "ctrlw_start":
            literal(session, "alpha beta")
            bp.send(session, "Left", "Left", "Left", "Left")
            bp.send(session, "C-w")
        elif case == "ctrlu_middle":
            literal(session, "alpha beta")
            bp.send(session, "Left", "Left", "Left", "Left")
            bp.send(session, "C-u")
        elif case == "ctrlu_start_second":
            literal(session, "first")
            bp.send(session, "C-j")
            literal(session, "second")
            bp.send(session, "C-a")
            bp.send(session, "C-u")
        elif case == "ctrlk_middle":
            literal(session, "alpha beta")
            bp.send(session, "Left", "Left", "Left", "Left")
            bp.send(session, "C-k")
        elif case == "ctrlk_end_first":
            literal(session, "first")
            bp.send(session, "C-j")
            literal(session, "second")
            bp.send(session, "Up")
            bp.send(session, "C-e")
            bp.send(session, "C-k")
        elif case == "ctrlh_end":
            literal(session, "abc")
            bp.send(session, "C-h")
        elif case == "ctrlh_start_second":
            literal(session, "first")
            bp.send(session, "C-j")
            literal(session, "second")
            bp.send(session, "C-a")
            bp.send(session, "C-h")
        elif case == "ctrld_middle":
            literal(session, "abc")
            bp.send(session, "Left")
            bp.send(session, "C-d")
        elif case == "ctrld_end_first":
            literal(session, "first")
            bp.send(session, "C-j")
            literal(session, "second")
            bp.send(session, "Up")
            bp.send(session, "C-e")
            bp.send(session, "C-d")
        elif case == "word_punct":
            literal(session, "foo-bar baz")
            bp.send(session, "C-Left")
            mark("left1")
            bp.send(session, "C-Left")
            mark("left2")
            bp.send(session, "C-Right")
        elif case == "word_spaces":
            literal(session, "alpha beta  gamma")
            bp.send(session, "C-Left")
            mark("left1")
            bp.send(session, "C-Left")
            mark("left2")
            bp.send(session, "C-Right")
        elif case == "altd_start":
            literal(session, "alpha beta gamma")
            bp.send(session, "C-a")
            bp.send(session, "M-d")
        elif case == "altback_end":
            literal(session, "alpha beta gamma")
            bp.send(session, "M-BSpace")
        elif case == "ctrldelete_start":
            literal(session, "alpha beta gamma")
            bp.send(session, "C-a")
            bp.send(session, "C-DC")
        elif case == "altdelete_start":
            literal(session, "alpha beta gamma")
            bp.send(session, "C-a")
            bp.send(session, "M-DC")
        else:
            raise RuntimeError(case)
        time.sleep(0.35)
        raw = capture_sgr(session, RAW_DIR / f"{case}-{side}.sgr.txt")
        lines = raw.splitlines()
        rows = [parse_cells(lines[row]) if row < len(lines) else [] for row in range(24, 27)]
        return {
            "cursor": cursor_state(session),
            "marks": marks,
            "rows": rows,
            "raw": raw,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


def main():
    cases = [
        "ctrlw_end",
        "ctrlw_spaces",
        "ctrlw_start",
        "ctrlu_middle",
        "ctrlu_start_second",
        "ctrlk_middle",
        "ctrlk_end_first",
        "ctrlh_end",
        "ctrlh_start_second",
        "ctrld_middle",
        "ctrld_end_first",
        "word_punct",
        "word_spaces",
        "altd_start",
        "altback_end",
        "ctrldelete_start",
        "altdelete_start",
    ]
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-word-proof-"))
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    results = {}
    errors = []
    comparisons = 0
    try:
        for case in cases:
            case_root = root / case
            up = run_case(UPSTREAM, "upstream", case, case_root, server)
            blood = run_case(BLOOD, "blood", case, case_root, server)
            case_errors = []
            if up["cursor"] != blood["cursor"]:
                case_errors.append(f"cursor {up['cursor']!r} != {blood['cursor']!r}")
            comparisons += 1
            for key in sorted(set(up["marks"]) | set(blood["marks"])):
                comparisons += 1
                if up["marks"].get(key) != blood["marks"].get(key):
                    case_errors.append(f"{key} {up['marks'].get(key)!r} != {blood['marks'].get(key)!r}")
            row_diffs = []
            for index, (a, b) in enumerate(zip(up["rows"], blood["rows"])):
                comparisons += 1
                diff = compare_rows(a, b)["cells"]
                row_diffs.append(diff)
                if diff != 0:
                    case_errors.append(f"row{24 + index} canonical mismatch ({diff})")
            results[case] = {
                "pass": not case_errors,
                "cursor_upstream": up["cursor"],
                "cursor_blood": blood["cursor"],
                "marks_upstream": up["marks"],
                "marks_blood": blood["marks"],
                "row_canonical_cell_diffs": row_diffs,
                "errors": case_errors,
            }
            (RAW_DIR / f"{case}-upstream.txt").write_text(up["raw"])
            (RAW_DIR / f"{case}-blood.txt").write_text(blood["raw"])
            errors.extend(f"{case}: {x}" for x in case_errors)
    finally:
        server.shutdown()
    passed = not errors
    artifact = {
        "proof": "paired upstream/Blood editor word movement and kill-key lifecycle",
        "upstream_revision": "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9",
        "terminal": {"cols": 60, "rows": 30, "type": "tmux capture canonical cells+SGR"},
        "blood_binary": str(BLOOD),
        "blood_binary_sha256": hashlib.sha256(BLOOD.read_bytes()).hexdigest(),
        "cases": results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "ASCII word movement, delete-word backward/forward, ctrl+u/ctrl+k line merge behavior at 60x30; Unicode grapheme words, selections, transpose/case commands, ctrl+backspace terminal encoding ambiguity, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:12], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
