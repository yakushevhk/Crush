#!/usr/bin/env python3
"""Paired physical proof for dialog paste routing and textinput sanitization."""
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
from tui_editor_paste import paste_text
from tui_main_editor_cursor import cursor_state, capture_sgr, editor_row, compare_rows

UPSTREAM_SHA = runtime.UPSTREAM_SHA
RAW_DIR = pathlib.Path("docs/ux/dialog-paste")
ARTIFACT = pathlib.Path("docs/ux/tui-dialog-paste-proof-2026-12-31.json")
MIXED = "ab\tc\nd\r\ne\x01f\x1b[31mg☃�h"
EXPECTED_MIXED = "ab c d efg☃h"


def capture_stage(session, out_dir, side, stage, needle):
    raw = capture_sgr(session, out_dir / f"{side}-{stage}.sgr.txt")
    return {"cursor": cursor_state(session), "row": editor_row(raw, needle), "raw": raw}


def open_compact(session, side):
    bp.send(session, "/")
    time.sleep(0.15)
    for _ in range(3):
        bp.send(session, "Down")
        time.sleep(0.03)
    bp.send(session, "Enter")
    if not bp.wait_text(session, "tell the checkpoint what to emphasize", timeout=5)[0]:
        raise RuntimeError(f"{side} compact instructions dialog missing")
    time.sleep(0.3)


def run_side(binary, side, project, root, out_dir):
    data = root / f"data-dialog-paste-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"dialogpaste{side}", global_data=root / f"global-dialog-paste-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not reach landing")
        bp.type_prompt(session, "hello")
        if not bp.wait_token(session, "bench-response-hello", timeout=8)[0]:
            raise RuntimeError(f"{side} setup prompt did not finish")
        time.sleep(0.35)
        states = {}

        bp.send(session, "C-p")
        if not bp.wait_text(session, "Commands", timeout=4)[0]:
            raise RuntimeError(f"{side} commands dialog missing")
        time.sleep(0.25)
        paste_text(session, "zz")
        time.sleep(0.25)
        states["commands_filter_paste_ignored"] = capture_stage(session, out_dir, side, "commands-filter", "Type to filter")
        bp.send(session, "Escape")
        time.sleep(0.3)

        bp.send(session, "C-l")
        if not bp.wait_text(session, "Switch Model", timeout=4)[0]:
            raise RuntimeError(f"{side} models dialog missing")
        time.sleep(0.25)
        paste_text(session, "zz")
        time.sleep(0.25)
        states["models_filter_paste_ignored"] = capture_stage(session, out_dir, side, "models-filter", "Choose a model for large")
        bp.send(session, "Escape")
        time.sleep(0.3)

        open_compact(session, side)
        paste_text(session, MIXED)
        time.sleep(0.25)
        states["compact_instructions_paste_inserted"] = capture_stage(session, out_dir, side, "compact-instructions", EXPECTED_MIXED)
        bp.send(session, "Escape")
        time.sleep(0.3)

        bp.send(session, "C-s")
        if not bp.wait_text(session, "Sessions", timeout=5)[0]:
            raise RuntimeError(f"{side} sessions dialog missing")
        time.sleep(0.25)
        paste_text(session, "zz")
        time.sleep(0.25)
        states["sessions_filter_paste_ignored"] = capture_stage(session, out_dir, side, "sessions-filter", "Enter session name")
        bp.send(session, "C-r")
        time.sleep(0.3)
        paste_text(session, MIXED)
        time.sleep(0.3)
        states["sessions_rename_paste_inserted"] = capture_stage(session, out_dir, side, "sessions-rename", EXPECTED_MIXED)
        bp.send(session, "Escape")
        time.sleep(0.2)
        bp.send(session, "Escape")
        time.sleep(0.3)

        bp.send(session, "C-l")
        time.sleep(0.4)
        bp.send(session, "C-e")
        if not bp.wait_text(session, "Enter your local Key", timeout=5)[0]:
            raise RuntimeError(f"{side} API key dialog missing")
        time.sleep(0.3)
        paste_text(session, MIXED)
        time.sleep(0.3)
        states["api_key_paste_inserted"] = capture_stage(session, out_dir, side, "api-key", EXPECTED_MIXED)
        return states
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_dialog_paste.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="dialog-paste-proof-"))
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
    rows = {}
    errors = []
    for stage in upstream:
        up = upstream[stage]
        bl = blood.get(stage, {})
        comparisons[f"{stage}_cursor_exact"] = up["cursor"] == bl.get("cursor")
        if not comparisons[f"{stage}_cursor_exact"]:
            errors.append(f"{stage}: cursor {up['cursor']!r} != {bl.get('cursor')!r}")
        cmp = compare_rows(up["row"][0] or [], bl.get("row", (None, None))[0] or [])
        rows[stage] = cmp
        comparisons[f"{stage}_same_terminal_row"] = up["row"][1] == bl.get("row", (None, None))[1] and up["row"][1] is not None
        comparisons[f"{stage}_canonical_cell_sgr_exact"] = cmp["cells"] == 0
        if cmp["cells"] != 0:
            errors.append(f"{stage}: row differs by {cmp['cells']} cells")
    for stage in ["commands_filter_paste_ignored", "models_filter_paste_ignored", "sessions_filter_paste_ignored"]:
        comparisons[f"{stage}_zz_absent_upstream"] = "zz" not in upstream[stage]["raw"]
        comparisons[f"{stage}_zz_absent_blood"] = "zz" not in blood[stage]["raw"]
    for stage in ["compact_instructions_paste_inserted", "sessions_rename_paste_inserted", "api_key_paste_inserted"]:
        comparisons[f"{stage}_sanitized_content_upstream"] = EXPECTED_MIXED in upstream[stage]["raw"]
        comparisons[f"{stage}_sanitized_content_blood"] = EXPECTED_MIXED in blood[stage]["raw"]
    for key, value in comparisons.items():
        if not value and key not in errors:
            errors.append(key)
    report = {
        "proof": "paired upstream/Blood dialog paste routing and textinput sanitization",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 120, "rows": 30, "type": "tmux canonical cells+SGR rows plus visible hardware cursor"},
        "method": "In one paired lifecycle per side, submit one synthetic prompt, then paste `zz` into commands filter, models filter, and sessions filter where upstream consumes but does not insert paste; paste a mixed LF/CR/tab/control/CSI/snowman/replacement-scalar payload into the compact instructions argument input, sessions inline rename, and local-provider API-key dialog where upstream does insert paste. Compare exact tmux cursor x/y/visibility and canonical cells+SGR for the input rows.",
        "scope": "Measured paste routing at 120x30 only. It proves single-space LF/CR/tab textinput sanitization, measured control/CSI removal, snowman insertion and replacement-scalar removal, compact instructions/sessions rename/API-key routing, and negative routing for commands/models/sessions-filter. Broader MCP argument paste shapes, Unicode caret movement after insertion, word/kill editing, streaming chunks, invalid UTF-8 split across chunks, paste while busy/chat-focused, OAuth/SSH/pinentry/terminal inputs, and pixel parity remain open.",
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "upstream_cursors": {k: v["cursor"] for k, v in upstream.items()},
        "blood_cursors": {k: v["cursor"] for k, v in blood.items()},
        "row_comparisons": rows,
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
