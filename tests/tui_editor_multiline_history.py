#!/usr/bin/env python3
"""Paired physical proof for multiline prompt-history recall geometry."""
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
import tui_runtime_block_wire as runtime
from tui_compaction_cut import launch_continue
from tui_editor_history import type_text
from tui_editor_paste import paste_text
from tui_main_editor_cursor import cursor_state, capture_sgr, compare_rows
from cell_sgr_compare import parse_cells

UPSTREAM_SHA = runtime.UPSTREAM_SHA
RAW_DIR = pathlib.Path("docs/ux/editor-multiline-history")
ARTIFACT = pathlib.Path("docs/ux/tui-editor-multiline-history-proof-2026-12-31.json")


def submit_multiline(session, text):
    paste_text(session, text)
    time.sleep(0.2)
    bp.send(session, "Enter")
    first = text.split("\n", 1)[0]
    if not bp.wait_text(session, f"bench-response-{first}", timeout=7)[0]:
        raise RuntimeError(f"response for {first!r} missing")
    time.sleep(0.45)


def run_side(binary, side, project, root, out_dir):
    data = root / f"data-multiline-history-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f"mhist{side}", global_data=root / f"global-mhist-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not reach landing")
        submit_multiline(session, "old one\nold two")
        time.sleep(2.1)
        submit_multiline(session, "new one\nnew two")
        time.sleep(0.35)
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.25)
        session, _pid = launch_continue(binary, side, project, data, 100, 30, f"mhistc{side}", root / f"global-mhistc-{side}")
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not restore with --continue")
        type_text(session, "draft")
        time.sleep(0.25)
        sequence = [
            ("up_moves_draft_start", "Up"),
            ("up_recalls_new_start", "Up"),
            ("up_recalls_old_start", "Up"),
            ("up_at_oldest_clamped", "Up"),
            ("down_moves_second_line", "Down"),
            ("down_moves_old_end", "Down"),
            ("down_recalls_new_end", "Down"),
            ("down_restores_draft_end", "Down"),
            ("escape_keeps_draft", "Escape"),
        ]
        states = {}
        states["draft_end"] = {"cursor": cursor_state(session), "raw": capture_sgr(session, out_dir / f"{side}-draft-end.sgr.txt")}
        for name, key in sequence:
            bp.send(session, key)
            time.sleep(0.22)
            states[name] = {"cursor": cursor_state(session), "raw": capture_sgr(session, out_dir / f"{side}-{name.replace('_', '-')}.sgr.txt")}
        return states
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def fixed_rows(raw):
    lines = raw.splitlines()
    return [parse_cells(lines[row]) if row < len(lines) else [] for row in range(24, 27)]


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_multiline_history.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-multiline-history-proof-"))
    shutil.rmtree(RAW_DIR, ignore_errors=True)
    RAW_DIR.mkdir(parents=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_side(pathlib.Path(sys.argv[1]).resolve(), "upstream", project, root, RAW_DIR)
        blood = run_side(pathlib.Path(sys.argv[2]).resolve(), "blood", project, root, RAW_DIR)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(root, ignore_errors=True)

    comparisons = {}
    errors = []
    row_details = {}
    for state, up in upstream.items():
        blood_state = blood.get(state, {})
        comparisons[f"{state}_cursor_exact"] = up["cursor"] == blood_state.get("cursor")
        if not comparisons[f"{state}_cursor_exact"]:
            errors.append(f"{state}: cursor {up['cursor']!r} != {blood_state.get('cursor')!r}")
        up_rows = fixed_rows(up["raw"])
        blood_rows = fixed_rows(blood_state.get("raw", ""))
        row_details[state] = []
        for row_index in range(3):
            cmp = compare_rows(up_rows[row_index], blood_rows[row_index])
            row_details[state].append(cmp)
            key = f"{state}_editor_row{row_index}_canonical_cell_sgr_exact"
            comparisons[key] = cmp["cells"] == 0
            if cmp["cells"] != 0:
                errors.append(f"{state}: editor row {row_index} differs by {cmp['cells']} cells")
    report = {
        "proof": "paired upstream/Blood multiline prompt-history recall geometry",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 100, "rows": 30, "type": "tmux canonical cells+SGR for fixed editor rows 24-26"},
        "method": "Paste and submit two two-line prompts in one session, restart with --continue, type a single-line draft, then exercise Up/Up/Up/Up/Down/Down/Down/Down/Escape. Compare visible hardware cursor x/y/visibility and canonical cells+SGR exactly for fixed editor rows 24-26 after every state.",
        "scope": "Two-line ASCII history entries in one restored session at 100x30, without soft wrapping or viewport scrolling. Long soft-wrapped recall geometry, horizontal overflow, resize reflow, shell bang entries, hidden/generated messages, and pixel parity remain open.",
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "cursor_states_upstream": {k: v["cursor"] for k, v in upstream.items()},
        "cursor_states_blood": {k: v["cursor"] for k, v in blood.items()},
        "row_comparisons": row_details,
        "comparisons": comparisons,
        "comparison_count": len(comparisons),
        "errors": errors,
        "pass": all(comparisons.values()),
    }
    ARTIFACT.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"pass": report["pass"], "comparisons": len(comparisons), "errors": errors[:20], "artifact": str(ARTIFACT)}, indent=2))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
