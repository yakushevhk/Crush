#!/usr/bin/env python3
"""Paired physical proof for main-editor multiline hardware cursor lifecycle."""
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
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"editorml{side}", global_data=root / f"global-{side}")
    with bp.BenchHandler.lock:
        payload_start = len(bp.BenchHandler.chat_payloads)
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not reach landing")
        states = {}
        states["open_empty"] = cursor_state(session)
        bp.send(session, "abc")
        time.sleep(0.15)
        states["typed_first"] = cursor_state(session)
        bp.send(session, "C-j")
        time.sleep(0.2)
        states["newline_second"] = cursor_state(session)
        bp.send(session, "def")
        time.sleep(0.15)
        states["typed_second"] = cursor_state(session)
        bp.send(session, "Up")
        time.sleep(0.15)
        states["up_first"] = cursor_state(session)
        bp.send(session, "Home")
        time.sleep(0.15)
        states["home_first"] = cursor_state(session)
        bp.send(session, "End")
        time.sleep(0.15)
        states["end_first"] = cursor_state(session)
        bp.send(session, "Down")
        time.sleep(0.15)
        states["down_second"] = cursor_state(session)
        bp.send(session, "C-j")
        time.sleep(0.15)
        states["newline_third"] = cursor_state(session)
        bp.send(session, "ghi")
        time.sleep(0.15)
        states["typed_third"] = cursor_state(session)
        bp.send(session, "C-j")
        time.sleep(0.15)
        states["newline_fourth_growth"] = cursor_state(session)
        bp.send(session, "jkl")
        time.sleep(0.15)
        states["typed_fourth"] = cursor_state(session)
        final_raw = capture_sgr(session, out_dir / f"{side}-final.sgr.txt")
        bp.send(session, "Up", "Left", "Left")
        time.sleep(0.2)
        states["middle_third"] = cursor_state(session)
        bp.send(session, "X")
        time.sleep(0.2)
        states["inserted_third"] = cursor_state(session)
        inserted_raw = capture_sgr(session, out_dir / f"{side}-inserted.sgr.txt")
        bp.send(session, "C-a")
        time.sleep(0.15)
        states["ctrl_a_line_start"] = cursor_state(session)
        bp.send(session, "C-e")
        time.sleep(0.15)
        states["ctrl_e_line_end"] = cursor_state(session)
        bp.send(session, "Down")
        time.sleep(0.15)
        states["down_fourth_after_edit"] = cursor_state(session)
        rows = {}
        for name, needle in [
            ("final_first", "> abc"),
            ("final_second", "::: def"),
            ("final_third", "::: ghi"),
            ("final_fourth", "::: jkl"),
        ]:
            rows[name] = editor_row(final_raw, needle)
        rows["inserted_third"] = editor_row(inserted_raw, "::: gXhi")
        bp.send(session, "Enter")
        bp.wait_text(session, "gXhi", timeout=5)
        time.sleep(0.5)
        expected = "abc\ndef\ngXhi\njkl"
        submitted_payloads = []
        with bp.BenchHandler.lock:
            candidates = list(bp.BenchHandler.chat_payloads[payload_start:])
        for payload in candidates:
            messages = payload.get("messages", [])
            if not messages:
                continue
            content = messages[-1].get("content", "") if isinstance(messages[-1], dict) else ""
            if content == expected:
                submitted_payloads.append(payload)
        return {"cursor_states": states, "rows": rows, "submitted_payloads": submitted_payloads, "expected_submitted_content": expected}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_multiline.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-multiline-proof-"))
    out_dir = pathlib.Path("docs/ux/editor-multiline")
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
    cursor_keys = ["open_empty", "typed_first", "newline_second", "typed_second", "up_first", "home_first", "end_first", "down_second", "newline_third", "typed_third", "newline_fourth_growth", "typed_fourth", "middle_third", "inserted_third", "ctrl_a_line_start", "ctrl_e_line_end", "down_fourth_after_edit"]
    comparisons = {
        "hardware_cursor_states_exact": all(upstream["cursor_states"][key] == blood["cursor_states"][key] and upstream["cursor_states"][key].get("visible") for key in cursor_keys),
        "exactly_one_multiline_submission_each": len(upstream["submitted_payloads"]) == 1 and len(blood["submitted_payloads"]) == 1,
        "submitted_payloads_exact": len(upstream["submitted_payloads"]) == 1 and len(blood["submitted_payloads"]) == 1 and upstream["submitted_payloads"][0] == blood["submitted_payloads"][0],
    }
    row_reports = {}
    for name in ["final_first", "final_second", "final_third", "final_fourth", "inserted_third"]:
        cmp = compare_rows(upstream["rows"][name][0] or [], blood["rows"][name][0] or [])
        row_reports[name] = cmp
        comparisons[name + "_same_terminal_row"] = upstream["rows"][name][1] == blood["rows"][name][1] and upstream["rows"][name][1] is not None
        comparisons[name + "_canonical_cell_sgr_exact"] = cmp["cells"] == 0
    report = {
        "date": "2026-12-31",
        "purpose": "Prove main-editor multiline input, hardware cursor movement, line insertion, and upward editor growth against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 120x30 with a deterministic local mock provider. The proof records visible tmux cursor x/y through ASCII typing, ctrl+j newlines, Up/Down line movement, Home/End, ctrl+a/ctrl+e, middle-line insertion, and growth from the minimum three-row editor into a fourth row, then submits the multiline prompt and compares the exact provider chat-completion payload containing it. Final four-line and middle-inserted rows are compared as canonical terminal cells plus SGR state.",
        "scope_limitations": [
            "Only ASCII multiline editing at 120x30 in the landing editor is proven. Unicode/grapheme width, soft wrapping, horizontal scrolling, paste, undo/redo, kill keys, selection/mouse placement, paste wire variants, maximum-height scrolling, transcript mode, broad terminal sizes, and pixel parity remain open.",
        ],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "upstream": upstream,
        "blood": blood,
        "row_canonical": row_reports,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-editor-multiline-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
