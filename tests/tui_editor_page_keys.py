#!/usr/bin/env python3
"""Paired upstream/Blood proof for textarea PageUp/PageDown behavior.

At 60x30 the editor reaches bubbles textarea's bounded 15-row viewport. The
proof covers logical-line and soft-wrapped documents, including the upstream
first-key snap to the current viewport edge followed by full-page movement.
It compares hardware cursor positions and canonical terminal cells+SGR after
every key. Unicode width edge cases, mouse wheel, resize reflow, selections,
and pixel parity remain outside this slice.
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
ARTIFACT = ROOT / "docs" / "ux" / "tui-editor-page-keys-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "editor-page-keys"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
ROWS = list(range(12, 27))


def literal(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", text], check=True)


def snapshot(session, out_dir, case, side, state):
    raw = capture_sgr(session, out_dir / f"{case}-{side}-{state}.sgr.txt")
    lines = raw.splitlines()
    rows = [parse_cells(lines[row]) if row < len(lines) else [] for row in ROWS]
    return {"cursor": cursor_state(session), "rows": rows, "raw": raw}


def type_logical_lines(session):
    keys = []
    for ch in "abcdefghijklmnopqrs":
        keys.extend([ch, "C-j"])
    keys.append("t")
    bp.send(session, *keys)


def run_case(binary, side, case, root, server):
    project = bp.make_project(root / side, server.server_port)
    data = project / "data"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 60, 30, "page" + side + case, global_data=root / (side + "-global"))
    out_dir = RAW_DIR / case
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} {case} did not reach landing")
        if case.endswith("logical"):
            type_logical_lines(session)
        else:
            for _ in range(18):
                literal(session, "x" * 50)
                time.sleep(0.035)
        time.sleep(0.65)
        states = {"initial": snapshot(session, out_dir, case, side, "initial")}
        key = "PageUp" if case.startswith("up") else "PageDown"
        if key == "PageDown":
            bp.send(session, "C-Home")
            time.sleep(0.22)
            states["home"] = snapshot(session, out_dir, case, side, "home")
        for index in range(1, 4):
            bp.send(session, key)
            time.sleep(0.22)
            states[f"page{index}"] = snapshot(session, out_dir, case, side, f"page{index}")
        return states
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_page_keys.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = ["up_logical", "down_logical", "up_softwrap", "down_softwrap"]
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-page-proof-"))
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
            state_results = {}
            for state in sorted(set(up) | set(candidate)):
                comparisons += 1
                state_errors = []
                if up.get(state, {}).get("cursor") != candidate.get(state, {}).get("cursor"):
                    state_errors.append(f"cursor {up.get(state, {}).get('cursor')!r} != {candidate.get(state, {}).get('cursor')!r}")
                row_diffs = []
                for row_index, (a, b) in enumerate(zip(up.get(state, {}).get("rows", []), candidate.get(state, {}).get("rows", []))):
                    comparisons += 1
                    diff = compare_rows(a, b)["cells"]
                    row_diffs.append(diff)
                    if diff != 0:
                        state_errors.append(f"row{ROWS[row_index]} canonical mismatch ({diff})")
                state_results[state] = {
                    "pass": not state_errors,
                    "cursor_upstream": up.get(state, {}).get("cursor"),
                    "cursor_blood": candidate.get(state, {}).get("cursor"),
                    "row_canonical_cell_diffs": row_diffs,
                    "errors": state_errors,
                }
                case_errors.extend(f"{state}: {x}" for x in state_errors)
            results[case] = {"pass": not case_errors, "states": state_results, "errors": case_errors}
            errors.extend(f"{case}: {x}" for x in case_errors)
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
    passed = not errors
    artifact = {
        "proof": "paired upstream/Blood textarea PageUp/PageDown lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 60, "rows": 30, "type": "tmux capture canonical cells+SGR plus hardware cursor"},
        "upstream_binary": str(upstream),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "ASCII PageUp/PageDown viewport-edge snap and full-page movement in 20 logical lines and one 900-character soft-wrapped line at 60x30; Unicode widths, mouse wheel, resize reflow, selections, terminal encoder variants, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:16], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
