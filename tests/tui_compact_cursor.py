#!/usr/bin/env python3
"""Paired physical proof for compact-instructions hardware cursor lifecycle."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state, capture_sgr, editor_row, compare_rows

UPSTREAM_SHA = runtime.UPSTREAM_SHA


def open_compact_dialog(session, side):
    bp.send(session, "/")
    time.sleep(0.15)
    for _ in range(3):
        bp.send(session, "Down")
        time.sleep(0.03)
    bp.send(session, "Enter")
    if not bp.wait_text(session, "tell the checkpoint what to emphasize", timeout=5)[0]:
        raise RuntimeError(f"{side} compact instructions dialog missing")
    time.sleep(0.35)


def run_side(binary, side, project, root, out_dir):
    data = root / f"data-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"compactcursor{side}", global_data=root / f"global-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not reach landing")
        bp.type_prompt(session, "streamsetup")
        if not bp.wait_text(session, "stream-token-setup", timeout=6)[0]:
            raise RuntimeError(f"{side} setup turn missing")
        time.sleep(0.3)
        states = {}
        open_compact_dialog(session, side)
        states["open_empty"] = cursor_state(session)
        empty_raw = capture_sgr(session, out_dir / f"{side}-empty.sgr.txt")
        bp.send(session, "abc")
        time.sleep(0.2)
        states["typed_end"] = cursor_state(session)
        bp.send(session, "Left", "Left")
        time.sleep(0.2)
        states["left_two"] = cursor_state(session)
        bp.send(session, "C-b")
        time.sleep(0.2)
        states["ctrl_b_start"] = cursor_state(session)
        bp.send(session, "C-f")
        time.sleep(0.2)
        states["ctrl_f_middle"] = cursor_state(session)
        bp.send(session, "X")
        time.sleep(0.2)
        states["inserted_middle"] = cursor_state(session)
        inserted_raw = capture_sgr(session, out_dir / f"{side}-inserted.sgr.txt")
        bp.send(session, "Delete")
        time.sleep(0.2)
        states["delete_middle"] = cursor_state(session)
        deleted_raw = capture_sgr(session, out_dir / f"{side}-deleted.sgr.txt")
        bp.send(session, "Home")
        time.sleep(0.2)
        states["home"] = cursor_state(session)
        bp.send(session, "End")
        time.sleep(0.2)
        states["end"] = cursor_state(session)
        bp.send(session, "BSpace")
        time.sleep(0.2)
        states["backspace_end"] = cursor_state(session)
        bp.send(session, "Escape")
        time.sleep(0.35)
        states["editor_after_escape"] = cursor_state(session)
        open_compact_dialog(session, side)
        states["reopen_empty"] = cursor_state(session)
        reopened_raw = capture_sgr(session, out_dir / f"{side}-reopened.sgr.txt")
        return {
            "cursor_states": states,
            "empty_row": editor_row(empty_raw, "e.g. \"focus on the failing tests\""),
            "inserted_row": editor_row(inserted_raw, "aXbc"),
            "deleted_row": editor_row(deleted_raw, "aXc"),
            "reopened_row": editor_row(reopened_raw, "e.g. \"focus on the failing tests\""),
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def row_comparison(name, upstream, blood):
    cmp = compare_rows(upstream[name][0] or [], blood[name][0] or [])
    return cmp, {
        name + "_same_terminal_row": upstream[name][1] == blood[name][1] and upstream[name][1] is not None,
        name + "_canonical_cell_sgr_exact": cmp["cells"] == 0,
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_compact_cursor.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="compact-cursor-proof-"))
    out_dir = pathlib.Path("docs/ux/compact-cursor")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_side(pathlib.Path(sys.argv[1]).resolve(), "upstream", project, root, out_dir)
        blood = run_side(pathlib.Path(sys.argv[2]).resolve(), "blood", project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(root, ignore_errors=True)
    comparisons = {}
    row_reports = {}
    for name in ["empty_row", "inserted_row", "deleted_row", "reopened_row"]:
        cmp, row_compares = row_comparison(name, upstream, blood)
        row_reports[name] = cmp
        comparisons.update(row_compares)
    visible_keys = ["open_empty", "typed_end", "left_two", "ctrl_b_start", "ctrl_f_middle", "inserted_middle", "delete_middle", "home", "end", "backspace_end", "editor_after_escape", "reopen_empty"]
    comparisons["hardware_cursor_states_exact"] = all(upstream["cursor_states"][key] == blood["cursor_states"][key] and upstream["cursor_states"][key].get("visible") for key in visible_keys)
    report = {
        "date": "2026-12-31",
        "purpose": "Prove compact-instructions dialog hardware cursor and ASCII editing lifecycle against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 120x30 with a deterministic local mock provider. Each side first completes the same streamsetup turn, opens Compact Session through the slash palette, and records visible tmux cursor x/y through empty focus, typing, Left, ctrl+b/ctrl+f, insertion, Delete, Home, End, Backspace, Escape, and dialog reopen. Empty, inserted, deleted, and reopened input rows are compared as canonical terminal cells plus SGR state.",
        "scope_limitations": [
            "Only the measured single optional instructions field at 120x30 is proven. Paste, Unicode/grapheme editing, word motion, kill-key semantics, horizontal overflow, mouse placement, broader sizes, exact submitted compaction visual lifecycle, and pixel parity remain open.",
        ],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "upstream": upstream,
        "blood": blood,
        "row_canonical": row_reports,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-compact-cursor-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
