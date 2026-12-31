#!/usr/bin/env python3
"""Paired physical proof for main-editor 15-row viewport scrolling."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state, capture_sgr, compare_rows
from cell_sgr_compare import parse_cells

UPSTREAM_SHA = runtime.UPSTREAM_SHA


def terminal_row(raw, row):
    lines = raw.splitlines()
    return parse_cells(lines[row]) if row < len(lines) else None


def send_literal(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", text], check=True, stdout=subprocess.DEVNULL)


def run_side(binary, side, project, root, out_dir):
    data = root / f"data-scroll-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 40, f"editscroll{side}", global_data=root / f"global-scroll-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not reach landing")
        send_literal(session, "a")
        for index in range(19):
            bp.send(session, "C-j")
            send_literal(session, chr(ord("b") + index))
        time.sleep(0.3)
        end_state = cursor_state(session)
        end_raw = capture_sgr(session, out_dir / f"{side}-bottom.sgr.txt")
        states = {"end_bottom": end_state}
        for index in range(18):
            bp.send(session, "Up")
            time.sleep(0.06)
            if index + 1 in (1, 5, 10, 14, 15, 18):
                states[f"up_{index + 1}"] = cursor_state(session)
        moved_raw = capture_sgr(session, out_dir / f"{side}-scrolled-up.sgr.txt")
        rows = {}
        for label, raw in (("bottom", end_raw), ("scrolled_up", moved_raw)):
            rows[label] = [terminal_row(raw, row) for row in range(22, 37)]
        return {"cursor_states": states, "rows": rows}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_scroll.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-scroll-proof-"))
    out_dir = pathlib.Path("docs/ux/editor-scroll")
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

    comparisons = {
        "cursor_states_exact": upstream["cursor_states"] == blood["cursor_states"] and all(state.get("visible") for state in upstream["cursor_states"].values()),
    }
    row_reports = {}
    for label in ("bottom", "scrolled_up"):
        for index in range(15):
            cmp = compare_rows(upstream["rows"][label][index] or [], blood["rows"][label][index] or [])
            row_reports[f"{label}_row{index}"] = cmp
            comparisons[f"{label}_row{index}_canonical_cell_sgr_exact"] = cmp["cells"] == 0
    report = {
        "date": "2026-12-31",
        "purpose": "Prove main-editor maximum-height viewport scrolling against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 120x40 with a deterministic local mock provider. Twenty one-character logical lines grow the editor beyond its upstream 15-row maximum. The proof compares rows 22-36 as canonical terminal cells plus SGR state at the bottom scroll position, then presses Up eighteen times and compares exact visible tmux cursor x/y at sampled positions plus the final persistent scroll window.",
        "scope_limitations": [
            "Only ASCII logical-line scrolling at 120x40 in the landing editor is proven. Short-terminal landing compression, mouse wheel interaction with the editor viewport, PageUp/PageDown, resize reflow, horizontal overflow within wrapped rows, Unicode clustered movement, transcript mode, and pixel parity remain open.",
        ],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "upstream": upstream,
        "blood": blood,
        "row_canonical": row_reports,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-editor-scroll-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
