#!/usr/bin/env python3
"""Paired physical proof for soft-wrapped main-editor rendering and movement."""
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
    if row >= len(lines):
        return None
    return parse_cells(lines[row])


def send_literal(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", text], check=True, stdout=subprocess.DEVNULL)


def launch_side(binary, side, tag, project, root):
    data = root / f"data-{tag}-{side}"
    data.mkdir()
    return bp.launch(binary, side, project, data, 60, 30, f"editwrap{tag}{side}", global_data=root / f"global-{tag}-{side}")


def run_static_case(binary, side, case, text, project, root, out_dir):
    session, _pid = launch_side(binary, side, case, project, root)
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side}/{case} did not reach landing")
        send_literal(session, text)
        time.sleep(0.25)
        raw = capture_sgr(session, out_dir / f"{side}-{case}.sgr.txt")
        return {
            "cursor": cursor_state(session),
            "rows": [terminal_row(raw, row) for row in (24, 25, 26)],
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_movement_case(binary, side, project, root, out_dir):
    session, _pid = launch_side(binary, side, "movement", project, root)
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side}/movement did not reach landing")
        send_literal(session, "x" * 80)
        bp.send(session, "C-j")
        send_literal(session, "z")
        time.sleep(0.2)
        states = {"initial_end": cursor_state(session)}
        for index, key in enumerate(["Up", "Up", "Down", "Down", "Up", "Down"]):
            bp.send(session, key)
            time.sleep(0.18)
            states[f"{key.lower()}_{index}"] = cursor_state(session)
        raw = capture_sgr(session, out_dir / f"{side}-movement.sgr.txt")
        return {
            "cursor_states": states,
            "rows": [terminal_row(raw, row) for row in (24, 25, 26)],
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def compare_case(comparisons, row_reports, name, upstream, blood, row_count=3):
    comparisons[f"{name}_cursor_exact"] = upstream["cursor"] == blood["cursor"] and upstream["cursor"].get("visible")
    for row in range(row_count):
        cmp = compare_rows(upstream["rows"][row] or [], blood["rows"][row] or [])
        row_reports[f"{name}_row{row}"] = cmp
        comparisons[f"{name}_row{row}_canonical_cell_sgr_exact"] = cmp["cells"] == 0


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_softwrap.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-softwrap-proof-"))
    out_dir = pathlib.Path("docs/ux/editor-softwrap")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = bp.make_project(root, server.server_port)
        cases = {
            "unbroken80": "x" * 80,
            "boundary54": "x" * 54,
            "words": "alpha beta gamma delta epsilon zeta eta theta iota kappa",
        }
        upstream_cases = {}
        blood_cases = {}
        for name, text in cases.items():
            upstream_cases[name] = run_static_case(pathlib.Path(sys.argv[1]).resolve(), "upstream", name, text, project, root, out_dir)
            blood_cases[name] = run_static_case(pathlib.Path(sys.argv[2]).resolve(), "blood", name, text, project, root, out_dir)
        upstream_movement = run_movement_case(pathlib.Path(sys.argv[1]).resolve(), "upstream", project, root, out_dir)
        blood_movement = run_movement_case(pathlib.Path(sys.argv[2]).resolve(), "blood", project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(root, ignore_errors=True)

    comparisons = {}
    row_reports = {}
    for name in cases:
        compare_case(comparisons, row_reports, name, upstream_cases[name], blood_cases[name])
    comparisons["movement_cursor_states_exact"] = upstream_movement["cursor_states"] == blood_movement["cursor_states"] and all(state.get("visible") for state in upstream_movement["cursor_states"].values())
    for row in range(3):
        cmp = compare_rows(upstream_movement["rows"][row] or [], blood_movement["rows"][row] or [])
        row_reports[f"movement_row{row}"] = cmp
        comparisons[f"movement_row{row}_canonical_cell_sgr_exact"] = cmp["cells"] == 0

    report = {
        "date": "2026-12-31",
        "purpose": "Prove soft-wrapped main-editor rendering and vertical cursor movement against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 60x30 with a deterministic local mock provider. Static cases type an 80-character unbroken line, an exact 54-cell boundary line, and a word-wrapped sentence. Rows 24-26 are compared as canonical terminal cells plus SGR state. The movement case uses an 80-character first logical line plus a second logical line, then records visible tmux cursor x/y through Up/Up/Down/Down/Up/Down, including Crush's first-line/last-line history guard behavior and bubbles textarea soft-wrap movement in the middle.",
        "scope_limitations": [
            "Only ASCII soft wrapping at 60x30 in the landing editor is proven. Unicode/double-width wrap points, tabs and unusual whitespace, vertical scrolling past the 15-row maximum, resize reflow, paste bulk input, prompt history recall, selection/mouse placement, wide-chat sidebar geometry, transcript mode, and pixel parity remain open.",
        ],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "upstream": {"cases": upstream_cases, "movement": upstream_movement},
        "blood": {"cases": blood_cases, "movement": blood_movement},
        "row_canonical": row_reports,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-editor-softwrap-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
