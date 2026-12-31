#!/usr/bin/env python3
"""Paired physical proof for API-key dialog hardware cursor lifecycle."""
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
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"keycursor{side}", global_data=root / f"global-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not reach landing")
        states = {}
        bp.send(session, "C-l")
        time.sleep(0.5)
        bp.send(session, "C-e")
        if not bp.wait_text(session, "Enter your local Key", timeout=5)[0]:
            raise RuntimeError(f"{side} API key dialog missing")
        time.sleep(0.5)
        states["open_empty"] = cursor_state(session)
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
        bp.send(session, "Home")
        time.sleep(0.2)
        states["home"] = cursor_state(session)
        bp.send(session, "End")
        time.sleep(0.2)
        states["end"] = cursor_state(session)
        bp.send(session, "BSpace")
        time.sleep(0.2)
        states["backspace_end"] = cursor_state(session)
        bp.send(session, "Enter")
        time.sleep(0.35)
        states["verifying"] = cursor_state(session)
        bp.send(session, "Z", "Escape")
        deadline = time.time() + 4
        error_raw = ""
        while time.time() < deadline:
            error_raw = capture_sgr(session, out_dir / f"{side}-error.sgr.txt")
            if "Invalid" in error_raw:
                break
            time.sleep(0.2)
        if "Invalid" not in error_raw:
            raise RuntimeError(f"{side} invalid-key state missing")
        time.sleep(0.2)
        states["error_refocused"] = cursor_state(session)
        bp.send(session, "Left")
        time.sleep(0.2)
        states["error_left"] = cursor_state(session)
        bp.send(session, "Enter")
        time.sleep(0.35)
        states["reverify"] = cursor_state(session)
        return {
            "cursor_states": states,
            "inserted_row": editor_row(inserted_raw, "aXbc"),
            "error_row": editor_row(error_raw, "aXb"),
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_api_key_cursor.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="api-key-cursor-proof-"))
    out_dir = pathlib.Path("docs/ux/api-key-cursor")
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
    error_cmp = compare_rows(upstream["error_row"][0] or [], blood["error_row"][0] or [])
    visible_keys = ["open_empty", "typed_end", "left_two", "ctrl_b_start", "ctrl_f_middle", "inserted_middle", "home", "end", "backspace_end", "error_refocused", "error_left"]
    hidden_keys = ["verifying", "reverify"]
    comparisons = {
        "visible_hardware_cursor_states_exact": all(upstream["cursor_states"][key] == blood["cursor_states"][key] and upstream["cursor_states"][key].get("visible") for key in visible_keys),
        "verification_hides_cursor_exact": all(upstream["cursor_states"][key].get("visible") is False and blood["cursor_states"][key].get("visible") is False for key in hidden_keys),
        "inserted_row_same_terminal_row": upstream["inserted_row"][1] == blood["inserted_row"][1] and upstream["inserted_row"][1] is not None,
        "inserted_row_canonical_cell_sgr_exact": inserted_cmp["cells"] == 0,
        "error_row_same_terminal_row": upstream["error_row"][1] == blood["error_row"][1] and upstream["error_row"][1] is not None,
        "error_row_canonical_cell_sgr_exact": error_cmp["cells"] == 0,
    }
    report = {
        "date": "2026-12-31",
        "purpose": "Prove API-key dialog hardware cursor, editing, verification blur, and error refocus lifecycle against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 120x30 with a deterministic local mock provider. The proof opens ctrl+e for the configured local provider, records visible tmux cursor x/y through ASCII typing, Left, ctrl+b/ctrl+f, insertion, Home, End, Backspace, invalid-submit verification, error refocus, error Left, and re-verification. During verification the proof injects printable input and Escape, which upstream ignores; verification states are compared for hidden cursor visibility only because hidden cursor coordinates are terminal artifacts. Inserted and error input rows are compared as canonical terminal cells plus SGR state.",
        "scope_limitations": [
            "Only the measured custom-provider invalid-key lifecycle at 120x30 is proven. Paste, Unicode/grapheme editing, word motion, kill keys, horizontal overflow, live validation probes, verified/save-and-continue, OAuth routing, mouse placement, broader sizes, exact spinner frame timing, and pixel parity remain open.",
        ],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "upstream": upstream,
        "blood": blood,
        "inserted_row_canonical": inserted_cmp,
        "error_row_canonical": error_cmp,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-api-key-cursor-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
