#!/usr/bin/env python3
"""Paired physical proof for sessions-picker filter and rename hardware cursor lifecycle."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state, capture_sgr, editor_row, compare_rows

UPSTREAM_SHA = runtime.UPSTREAM_SHA


def run_side(binary, side, project, root, out_dir):
    data = root / f"data-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f"sesscursor{side}", global_data=root / f"global-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not reach landing")
        bp.type_prompt(session, "hello")
        if not bp.wait_token(session, "bench-response-hello", timeout=8)[0]:
            raise RuntimeError(f"{side} initial prompt did not complete")
        time.sleep(0.5)
        states = {}
        bp.send(session, "C-s")
        if not bp.wait_text(session, "Sessions", timeout=5)[0]:
            raise RuntimeError(f"{side} sessions dialog missing")
        time.sleep(0.3)
        states["open_empty"] = cursor_state(session)
        bp.send(session, "abc")
        time.sleep(0.25)
        states["filter_typed_end"] = cursor_state(session)
        bp.send(session, "Left", "Left")
        time.sleep(0.2)
        states["filter_left_two"] = cursor_state(session)
        bp.send(session, "C-b")
        time.sleep(0.2)
        states["filter_ctrl_b_start"] = cursor_state(session)
        bp.send(session, "C-f")
        time.sleep(0.2)
        states["filter_ctrl_f_middle"] = cursor_state(session)
        bp.send(session, "X")
        time.sleep(0.2)
        states["filter_inserted_middle"] = cursor_state(session)
        filter_inserted_raw = capture_sgr(session, out_dir / f"{side}-filter-inserted.sgr.txt")
        bp.send(session, "End")
        time.sleep(0.2)
        states["filter_end"] = cursor_state(session)
        bp.send(session, "BSpace")
        time.sleep(0.2)
        states["filter_backspace_end"] = cursor_state(session)
        filter_final_raw = capture_sgr(session, out_dir / f"{side}-filter-final.sgr.txt")
        bp.send(session, "Escape")
        time.sleep(0.3)
        states["after_escape_editor"] = cursor_state(session)

        bp.send(session, "C-s")
        time.sleep(0.4)
        states["reopened_empty"] = cursor_state(session)
        bp.send(session, "C-r")
        time.sleep(0.35)
        states["rename_initial_end"] = cursor_state(session)
        bp.send(session, "Left", "Left")
        time.sleep(0.2)
        states["rename_left_two"] = cursor_state(session)
        bp.send(session, "X")
        time.sleep(0.2)
        states["rename_inserted_middle"] = cursor_state(session)
        rename_inserted_raw = capture_sgr(session, out_dir / f"{side}-rename-inserted.sgr.txt")
        bp.send(session, "Home")
        time.sleep(0.2)
        states["rename_home"] = cursor_state(session)
        bp.send(session, "End")
        time.sleep(0.2)
        states["rename_end"] = cursor_state(session)
        bp.send(session, "BSpace")
        time.sleep(0.2)
        states["rename_backspace_end"] = cursor_state(session)
        rename_final_raw = capture_sgr(session, out_dir / f"{side}-rename-final.sgr.txt")
        bp.send(session, "Escape")
        time.sleep(0.3)
        states["rename_cancel_returns_filter"] = cursor_state(session)
        return {
            "cursor_states": states,
            "filter_inserted_row": editor_row(filter_inserted_raw, "aXbc"),
            "filter_final_row": editor_row(filter_final_raw, "aXb"),
            "rename_inserted_row": editor_row(rename_inserted_raw, "synthetic-titXle"),
            "rename_final_row": editor_row(rename_final_raw, "synthetic-titXl"),
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_sessions_cursor.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="sessions-cursor-proof-"))
    out_dir = pathlib.Path("docs/ux/sessions-cursor")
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
    row_comparisons = {}
    comparisons = {
        "hardware_cursor_states_exact": upstream["cursor_states"] == blood["cursor_states"] and all(state.get("visible") for state in upstream["cursor_states"].values()),
    }
    for name in ["filter_inserted", "filter_final", "rename_inserted", "rename_final"]:
        key = name + "_row"
        cmp = compare_rows(upstream[key][0] or [], blood[key][0] or [])
        row_comparisons[name] = cmp
        comparisons[name + "_same_terminal_row"] = upstream[key][1] == blood[key][1] and upstream[key][1] is not None
        comparisons[name + "_canonical_cell_sgr_exact"] = cmp["cells"] == 0
    report = {
        "date": "2026-12-31",
        "purpose": "Prove sessions-picker filter and inline rename hardware cursor lifecycle against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 100x30 with a deterministic local mock provider and one synthetic session. The proof records tmux cursor x/y/visibility through ASCII filter typing, Left, ctrl+b/ctrl+f movement, insertion, End, Backspace, dialog close/reopen, ctrl+r inline rename at end-of-title, Left, insertion, Home, End, Backspace, and rename cancellation. Inserted/final filter and rename rows are compared as canonical terminal cells plus SGR state.",
        "scope_limitations": [
            "Only ASCII single-line editing at 100x30 with one session is proven. Unicode/grapheme editing, paste, word motion, kill-key semantics, horizontal overflow, multiple sessions/scrolling/rename-row width interaction, mouse placement, rename confirmation persistence outcomes, broader sizes, and pixel parity remain open.",
        ],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "upstream": upstream,
        "blood": blood,
        "row_comparisons": row_comparisons,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-sessions-cursor-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
