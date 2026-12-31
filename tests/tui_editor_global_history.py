#!/usr/bin/env python3
"""Paired physical proof for global prompt history in a fresh landing session."""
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
from tui_editor_history import submit_prompt, snapshot, type_text
from tui_main_editor_cursor import compare_rows

UPSTREAM_SHA = runtime.UPSTREAM_SHA
RAW_DIR = pathlib.Path("docs/ux/editor-global-history")
ARTIFACT = pathlib.Path("docs/ux/tui-editor-global-history-proof-2026-12-31.json")


def submit_in_fresh_process(binary, side, project, data, root, prompt, tag):
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f"globalhist{side}{tag}", global_data=root / f"global-history-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} {tag} did not reach landing")
        submit_prompt(session, prompt)
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.35)


def run_side(binary, side, project, root, out_dir):
    data = root / f"data-global-history-{side}"
    data.mkdir()
    submit_in_fresh_process(binary, side, project, data, root, "old prompt", "old")
    time.sleep(1.1)
    submit_in_fresh_process(binary, side, project, data, root, "new prompt", "new")

    session, _pid = bp.launch(binary, side, project, data, 100, 30, f"globalhist{side}final", global_data=root / f"global-history-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} final landing did not start")
        type_text(session, "draft")
        time.sleep(0.25)
        states = {}
        states["draft_end"] = snapshot(session, out_dir, side, "draft-end", "draft")
        bp.send(session, "Up")
        time.sleep(0.2)
        states["up_moves_draft_start"] = snapshot(session, out_dir, side, "draft-start", "draft")
        bp.send(session, "Up")
        time.sleep(0.2)
        states["up_recalls_new_start"] = snapshot(session, out_dir, side, "new-start", "new prompt")
        bp.send(session, "Up")
        time.sleep(0.2)
        states["up_recalls_old_start"] = snapshot(session, out_dir, side, "old-start", "old prompt")
        bp.send(session, "Up")
        time.sleep(0.2)
        states["up_at_oldest_clamped"] = snapshot(session, out_dir, side, "old-clamped", "old prompt")
        bp.send(session, "Down")
        time.sleep(0.2)
        states["down_old_moves_end"] = snapshot(session, out_dir, side, "old-end", "old prompt")
        bp.send(session, "Down")
        time.sleep(0.2)
        states["down_recalls_new_end"] = snapshot(session, out_dir, side, "new-end", "new prompt")
        bp.send(session, "Down")
        time.sleep(0.2)
        states["down_restores_draft_end"] = snapshot(session, out_dir, side, "draft-restored", "draft")
        return states
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_global_history.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-global-history-proof-"))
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
        "proof": "paired upstream/Blood cross-session prompt-history recall in a fresh landing editor",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 100, "rows": 30, "type": "tmux canonical cells+SGR for measured editor rows"},
        "method": "In two separate fresh processes submit one prompt each without --continue, creating two persisted sessions in the same data directory. Start a third fresh process without --continue, type a draft, then physically exercise Up/Up/Up/Up/Down/Down/Down. Compare visible hardware cursor x/y/visibility, editor row positions, and canonical cells+SGR exactly for each state.",
        "scope": "Single-line ASCII prompts in two same-project sessions at 100x30 with distinct creation times. Shell bang entries, hidden/generated messages, timestamp ties, exact SQL tie ordering, 200-entry limiting, explicit session switching, multiline recall geometry, and pixel parity remain open.",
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
