#!/usr/bin/env python3
"""Paired physical proof for upstream prompt-history recall in the editor."""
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
import tui_runtime_block_wire as runtime
from tui_compaction_cut import launch_continue
from tui_main_editor_cursor import cursor_state, capture_sgr, compare_rows
from cell_sgr_compare import parse_cells

UPSTREAM_SHA = runtime.UPSTREAM_SHA
RAW_DIR = pathlib.Path("docs/ux/editor-history")
ARTIFACT = pathlib.Path("docs/ux/tui-editor-history-proof-2026-12-31.json")

ANSI_RE = re.compile(r"\x1b(?:\[[0-9;:?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")


def plain_lines(raw):
    return [ANSI_RE.sub("", line) for line in raw.splitlines()]


def row_with(raw, needle):
    lines = raw.splitlines()
    plains = plain_lines(raw)
    for index in range(len(plains) - 1, -1, -1):
        if needle in plains[index]:
            return parse_cells(lines[index]), index
    return None, None


def type_text(session, text):
    bp.send(session, *list(text))


def submit_prompt(session, text):
    type_text(session, text)
    bp.send(session, "Enter")
    if not bp.wait_text(session, f"bench-response-{text}", timeout=7)[0]:
        raise RuntimeError(f"response for {text!r} missing")
    time.sleep(0.45)


def snapshot(session, out_dir, side, state, needle):
    raw = capture_sgr(session, out_dir / f"{side}-{state}.sgr.txt")
    row, row_index = row_with(raw, needle)
    return {
        "cursor": cursor_state(session),
        "row": row,
        "row_index": row_index,
        "plain": plain_lines(raw)[row_index] if row_index is not None else None,
    }


def run_side(binary, side, project, root, out_dir):
    data = root / f"data-history-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f"hist{side}", global_data=root / f"global-history-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not reach landing")
        submit_prompt(session, "first prompt")
        # Upstream orders history by creation timestamp. Keep the fixture outside
        # any timestamp-resolution tie while remaining deterministic in order.
        time.sleep(2.1)
        submit_prompt(session, "second prompt")
        time.sleep(0.35)
        # The live submit path has an asynchronous history-reload race in upstream.
        # Restarting with --continue is the deterministic user-visible path that
        # loads the complete persisted newest-first prompt history.
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.25)
        session, _pid = launch_continue(binary, side, project, data, 100, 30, f"histcont{side}", root / f"global-history-{side}")
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not restore with --continue")
        type_text(session, "draft")
        time.sleep(0.25)
        states = {}
        states["draft_end"] = snapshot(session, out_dir, side, "draft-end", "draft")
        bp.send(session, "Up")
        time.sleep(0.2)
        states["up_moves_draft_start"] = snapshot(session, out_dir, side, "draft-start", "draft")
        bp.send(session, "Up")
        time.sleep(0.2)
        states["up_recalls_second_start"] = snapshot(session, out_dir, side, "second-start", "second prompt")
        bp.send(session, "Up")
        time.sleep(0.2)
        states["up_recalls_first_start"] = snapshot(session, out_dir, side, "first-start", "first prompt")
        bp.send(session, "Up")
        time.sleep(0.2)
        states["up_at_oldest_clamped"] = snapshot(session, out_dir, side, "first-clamped", "first prompt")
        bp.send(session, "Down")
        time.sleep(0.2)
        states["down_first_moves_end"] = snapshot(session, out_dir, side, "first-end", "first prompt")
        bp.send(session, "Down")
        time.sleep(0.2)
        states["down_recalls_second_end"] = snapshot(session, out_dir, side, "second-end", "second prompt")
        bp.send(session, "Down")
        time.sleep(0.2)
        states["down_restores_draft_end"] = snapshot(session, out_dir, side, "draft-restored", "draft")
        bp.send(session, "Up")
        time.sleep(0.2)
        states["up_for_escape_start"] = snapshot(session, out_dir, side, "draft-escape-start", "draft")
        bp.send(session, "Up")
        time.sleep(0.2)
        states["second_before_escape"] = snapshot(session, out_dir, side, "second-before-escape", "second prompt")
        bp.send(session, "Escape")
        time.sleep(0.25)
        states["escape_restores_draft_end"] = snapshot(session, out_dir, side, "draft-after-escape", "draft")
        return states
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_history.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-history-proof-"))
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
    for state, up in upstream.items():
        blood_state = blood.get(state, {})
        comparisons[f"{state}_cursor_exact"] = up["cursor"] == blood_state.get("cursor")
        if not comparisons[f"{state}_cursor_exact"]:
            errors.append(f"{state}: cursor {up['cursor']!r} != {blood_state.get('cursor')!r}")
        comparisons[f"{state}_row_index_exact"] = up["row_index"] == blood_state.get("row_index")
        if not comparisons[f"{state}_row_index_exact"]:
            errors.append(f"{state}: row index {up['row_index']!r} != {blood_state.get('row_index')!r}")
        cmp = compare_rows(up["row"] or [], blood_state.get("row") or [])
        comparisons[f"{state}_canonical_cell_sgr_exact"] = cmp["cells"] == 0
        if cmp["cells"] != 0:
            errors.append(f"{state}: canonical row differs by {cmp['cells']} cells: {up['plain']!r} vs {blood_state.get('plain')!r}")
    report = {
        "proof": "paired upstream/Blood prompt-history recall lifecycle in the main editor",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 100, "rows": 30, "type": "tmux canonical cells+SGR for measured editor rows"},
        "method": "Submit two ordinary prompts through the deterministic local provider, restart with --continue so the persisted newest-first history is loaded, type a draft, then physically exercise Up/Up/Up/Up/Down/Down/Down and the Escape draft-restore path. Compare visible hardware cursor x/y/visibility, editor row positions, and canonical cells+SGR exactly for each state.",
        "scope": "Single-line ASCII prompts in one live session at 100x30. Multiline/soft-wrapped recall caret geometry, shell bang entries, history across explicit session switching/new sessions, 200-entry limiting, duplicate/timestamp edge cases, and pixel parity remain open.",
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "states_upstream": upstream,
        "states_blood": blood,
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
