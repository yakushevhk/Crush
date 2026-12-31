#!/usr/bin/env python3
"""Paired physical proof for models-picker filter hardware cursor lifecycle."""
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
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"modelcursor{side}", global_data=root / f"global-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not reach landing")
        states = {}
        bp.send(session, "C-l")
        if not bp.wait_text(session, "Switch Model", timeout=4)[0]:
            raise RuntimeError(f"{side} models dialog missing")
        time.sleep(0.3)
        states["open_empty"] = cursor_state(session)
        bp.send(session, "prism")
        time.sleep(0.3)
        states["typed_end"] = cursor_state(session)
        bp.send(session, "Left", "Left")
        time.sleep(0.25)
        states["left_two"] = cursor_state(session)
        bp.send(session, "X")
        time.sleep(0.25)
        states["inserted_middle"] = cursor_state(session)
        inserted_raw = capture_sgr(session, out_dir / f"{side}-inserted.sgr.txt")
        bp.send(session, "Home")
        time.sleep(0.2)
        states["home"] = cursor_state(session)
        bp.send(session, "End")
        time.sleep(0.2)
        states["end"] = cursor_state(session)
        bp.send(session, "Tab")
        time.sleep(0.3)
        states["small_tab_retained_cursor"] = cursor_state(session)
        bp.send(session, "Tab")
        time.sleep(0.25)
        states["large_tab_retained_cursor"] = cursor_state(session)
        bp.send(session, "BSpace")
        time.sleep(0.25)
        states["backspace_end"] = cursor_state(session)
        final_filter_raw = capture_sgr(session, out_dir / f"{side}-final-filter.sgr.txt")
        bp.send(session, "Escape")
        time.sleep(0.3)
        states["after_escape_editor"] = cursor_state(session)
        bp.send(session, "C-l")
        time.sleep(0.4)
        states["reopened_empty"] = cursor_state(session)
        return {
            "cursor_states": states,
            "inserted_row": editor_row(inserted_raw, "priXsm"),
            "final_filter_row": editor_row(final_filter_raw, "priXs"),
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_models_cursor.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="models-cursor-proof-"))
    out_dir = pathlib.Path("docs/ux/models-cursor")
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
    inserted_cmp = compare_rows(upstream["inserted_row"][0] or [], blood["inserted_row"][0] or [])
    final_cmp = compare_rows(upstream["final_filter_row"][0] or [], blood["final_filter_row"][0] or [])
    comparisons = {
        "hardware_cursor_states_exact": upstream["cursor_states"] == blood["cursor_states"] and all(state.get("visible") for state in upstream["cursor_states"].values()),
        "inserted_row_same_terminal_row": upstream["inserted_row"][1] == blood["inserted_row"][1] and upstream["inserted_row"][1] is not None,
        "inserted_row_canonical_cell_sgr_exact": inserted_cmp["cells"] == 0,
        "final_filter_row_same_terminal_row": upstream["final_filter_row"][1] == blood["final_filter_row"][1] and upstream["final_filter_row"][1] is not None,
        "final_filter_row_canonical_cell_sgr_exact": final_cmp["cells"] == 0,
    }
    report = {
        "date": "2026-12-31",
        "purpose": "Prove models-picker filter hardware cursor and editing lifecycle against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 120x30 with a deterministic local mock provider. The proof opens the large-model picker, records tmux cursor x/y/visibility for the empty filter, typed prism, two Left keys, middle insertion of X, Home, End, Large/Small Tab round trip with retained filter cursor, Backspace, Escape back to the main editor, and reopening with reset cursor. The middle-inserted and final filter input rows are compared as canonical terminal cells plus SGR state.",
        "scope_limitations": [
            "Only ASCII single-line filter editing at 120x30 is proven. Unicode/grapheme editing, paste, word motion, ctrl+a/ctrl+u/ctrl+w kill semantics, horizontal overflow, onboarding layout, mouse placement, model-list filtering side effects, broader sizes, and pixel parity remain open.",
        ],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "upstream": upstream,
        "blood": blood,
        "inserted_row_canonical": inserted_cmp,
        "final_filter_row_canonical": final_cmp,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-models-cursor-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
