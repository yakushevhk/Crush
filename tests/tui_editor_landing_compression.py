#!/usr/bin/env python3
"""Paired proof for upstream short-terminal landing compression.

Measures the landing editor as it grows at 120x30. The proof focuses on the
compression lifecycle itself: outer padding removal, full-to-short landing
switch, skills truncateRows behavior, editor bottom allocation, cursor
visibility, and exact canonical cells+SGR for status-section and editor rows.
The pre-existing responsive logo/model-title mismatches are deliberately not
counted as compression evidence and remain documented open work.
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
ARTIFACT = ROOT / "docs" / "ux" / "tui-editor-landing-compression-proof-2026-12-31.json"
RAW_DIR = ROOT / "docs" / "ux" / "editor-landing-compression"
UPSTREAM = pathlib.Path("/tmp/crush-upstream-bin")
BLOOD = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path("/tmp/crush-blood-landing3")

CASES = {
    "full10": 10,
    "boundary13": 13,
    "short_two_items14": 14,
    "short_one_item15": 15,
    "scrolled20": 20,
}


def send_logical_lines(session, count):
    for index in range(count):
        subprocess.run(["tmux", "send-keys", "-t", session, "-l", chr(ord("a") + index)], check=True)
        if index + 1 < count:
            bp.send(session, "C-j")


def row_plain(lines, needle):
    for index, line in enumerate(lines):
        if needle in line:
            return index
    return None


def terminal_row(raw, row):
    lines = raw.splitlines()
    return parse_cells(lines[row]) if row < len(lines) else []


def run_case(binary, side, case, count, project, root):
    data = root / f"data-{case}-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"landcmp{case[:4]}{side}", global_data=root / f"global-{case}-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} {case} did not reach landing")
        send_logical_lines(session, count)
        time.sleep(0.35)
        plain = bp.capture(session)
        raw = capture_sgr(session, RAW_DIR / f"{case}-{side}.sgr.txt")
        lines = plain.splitlines()
        editor_rows = []
        for index, line in enumerate(lines):
            if line.startswith("   >") or line.startswith(" :::"):
                editor_rows.append((index, line))
        structure = {
            "logo_row": row_plain(lines, "Charm™"),
            "cwd_row": next((i for i, line in enumerate(lines) if "/project" in line), None),
            "model_row": row_plain(lines, "via local"),
            "section_title_row": row_plain(lines, "LSPs"),
            "summary3_row": row_plain(lines, "…and 3 more"),
            "summary2_row": row_plain(lines, "…and 2 more"),
            "editor_first_row": editor_rows[0][0] if editor_rows else None,
            "editor_last_row": editor_rows[-1][0] if editor_rows else None,
            "editor_first_text": editor_rows[0][1].strip() if editor_rows else None,
            "editor_last_text": editor_rows[-1][1].strip() if editor_rows else None,
        }
        return {"cursor": cursor_state(session), "structure": structure, "plain": plain, "raw": raw}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def compare_case(case, up, blood):
    errors = []
    comparisons = 0
    if up["cursor"] != blood["cursor"]:
        errors.append(f"cursor {up['cursor']!r} != {blood['cursor']!r}")
    comparisons += 1
    for key, value in up["structure"].items():
        comparisons += 1
        if blood["structure"].get(key) != value:
            errors.append(f"structure {key}: {value!r} != {blood['structure'].get(key)!r}")

    lines_up = up["plain"].splitlines()
    lines_bl = blood["plain"].splitlines()
    section_rows = {x for x in [up["structure"]["section_title_row"], up["structure"]["summary2_row"], up["structure"]["summary3_row"]] if x is not None}
    if up["structure"]["section_title_row"] is not None:
        section_rows.add(up["structure"]["section_title_row"] + 1)
    if up["structure"]["editor_first_row"] is not None:
        first = up["structure"]["editor_first_row"]
        last = up["structure"]["editor_last_row"]
        editor_compare_rows = sorted({first, min(first + 1, last), last})
    else:
        editor_compare_rows = []
    row_diffs = {}
    for row in sorted(section_rows.union(editor_compare_rows)):
        diff = compare_rows(terminal_row(up["raw"], row), terminal_row(blood["raw"], row))["cells"]
        row_diffs[str(row)] = diff
        comparisons += 1
        if diff != 0:
            errors.append(f"canonical row {row} differs by {diff} cells: {lines_up[row][:50]!r} vs {lines_bl[row][:50]!r}")
    return {"pass": not errors, "errors": errors, "structure_upstream": up["structure"], "structure_blood": blood["structure"], "row_cell_diffs": row_diffs}, comparisons


def main():
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="landing-compression-proof-"))
    results = {}
    errors = []
    comparisons = 0
    try:
        project = bp.make_project(root, server.server_port)
        for case, count in CASES.items():
            up = run_case(UPSTREAM, "upstream", case, count, project, root)
            blood = run_case(BLOOD, "blood", case, count, project, root)
            result, count_cmp = compare_case(case, up, blood)
            comparisons += count_cmp
            results[case] = result
            errors.extend(f"{case}: {x}" for x in result["errors"])
            (RAW_DIR / f"{case}-upstream.txt").write_text(up["plain"])
            (RAW_DIR / f"{case}-blood.txt").write_text(blood["plain"])
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
    passed = not errors
    artifact = {
        "proof": "paired upstream/Blood short-terminal landing compression lifecycle",
        "upstream_revision": "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9",
        "terminal": {"cols": 120, "rows": 30, "type": "tmux canonical cells+SGR for measured rows"},
        "blood_binary": str(BLOOD),
        "blood_binary_sha256": hashlib.sha256(BLOOD.read_bytes()).hexdigest(),
        "cases": results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "Landing compression structure, truncation, editor allocation, cursor visibility, and exact canonical section/editor rows at 120x30 for 10/13/14/15/20 logical lines. Responsive logo artwork, pre-existing model-title/provider display mismatch, random placeholder text, narrower terminal geometry, resize transitions, and pixel parity remain open.",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "errors": errors[:12], "artifact": str(ARTIFACT)}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
