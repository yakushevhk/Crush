#!/usr/bin/env python3
"""Paired physical proof for main-editor bracketed paste lifecycle."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state, capture_sgr, compare_rows
from cell_sgr_compare import parse_cells

UPSTREAM_SHA = runtime.UPSTREAM_SHA

CASES = {
    "simple": {"paste": "abc"},
    "lf": {"paste": "one\ntwo"},
    "crlf": {"paste": "a\r\nb"},
    "cr": {"paste": "a\rb"},
    "tab_control_ansi": {"paste": "a\tb\x01c\x1b[31md"},
    "snow60": {"paste": "☃" * 60},
    "wide30": {"paste": "🙂" * 30},
    "middle_insert": {"paste": "b", "type_first": "ac", "left_before_paste": True},
    "chunk_ascii": {"chunks": ["\x1b[200~one\nsn", "ow", "man☃\x1b[201~"]},
    "chunk_crlf": {"chunks": ["\x1b[200~a\r", "\nb\x1b[201~"]},
    "chunk_invalid_utf8": {"chunk_hex": ["1b5b3230307e61e2", "98", "8380621b5b3230317e"]},
}


def terminal_row(raw, row):
    lines = raw.splitlines()
    return parse_cells(lines[row]) if row < len(lines) else None


def paste_text(session, text):
    payload = "\x1b[200~" + text + "\x1b[201~"
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", payload], check=True, stdout=subprocess.DEVNULL)


def paste_chunks(session, chunks):
    for chunk in chunks:
        subprocess.run(["tmux", "send-keys", "-t", session, "-l", chunk], check=True, stdout=subprocess.DEVNULL)
        time.sleep(0.08)


def paste_chunk_bytes(session, chunks):
    for chunk in chunks:
        subprocess.run([b"tmux", b"send-keys", b"-t", session.encode(), b"-l", chunk], check=True, stdout=subprocess.DEVNULL)
        time.sleep(0.08)


def run_case(binary, side, project, root, out_dir, case, spec):
    data = root / f"data-paste-{case}-{side}"
    data.mkdir()
    safe_case = case.replace("_", "-")
    session, _pid = bp.launch(binary, side, project, data, 60, 30, f"paste{safe_case[:8]}{side}", global_data=root / f"global-paste-{case}-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} {case} did not reach landing")
        if spec.get("type_first"):
            bp.send(session, *list(spec["type_first"]))
        if spec.get("left_before_paste"):
            bp.send(session, "Left")
        if "chunks" in spec:
            paste_chunks(session, spec["chunks"])
        elif "chunk_hex" in spec:
            paste_chunk_bytes(session, [bytes.fromhex(chunk) for chunk in spec["chunk_hex"]])
        else:
            paste_text(session, spec["paste"])
        time.sleep(0.3)
        state = cursor_state(session)
        raw = capture_sgr(session, out_dir / f"{side}-{case}.sgr.txt")
        rows = [terminal_row(raw, row) for row in range(24, 27)]
        return {"cursor": state, "rows": rows}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_submit(binary, side, project, root):
    data = root / f"data-paste-submit-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 60, 30, f"pastesub{side}", global_data=root / f"global-paste-submit-{side}")
    with bp.BenchHandler.lock:
        payload_start = len(bp.BenchHandler.chat_payloads)
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} submit did not reach landing")
        paste_text(session, "one\ntwo")
        time.sleep(0.2)
        bp.send(session, "Enter")
        bp.wait_text(session, "one", timeout=5)
        time.sleep(0.5)
        expected = "one\ntwo"
        submitted = []
        with bp.BenchHandler.lock:
            candidates = list(bp.BenchHandler.chat_payloads[payload_start:])
        for payload in candidates:
            messages = payload.get("messages", [])
            if messages and isinstance(messages[-1], dict) and messages[-1].get("content") == expected:
                submitted.append(payload)
        return {"submitted_payloads": submitted, "expected_submitted_content": expected}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_paste.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-paste-proof-"))
    out_dir = pathlib.Path("docs/ux/editor-paste")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream_cases = {}
        blood_cases = {}
        for case, spec in CASES.items():
            upstream_cases[case] = run_case(pathlib.Path(sys.argv[1]).resolve(), "upstream", project, root, out_dir, case, spec)
            blood_cases[case] = run_case(pathlib.Path(sys.argv[2]).resolve(), "blood", project, root, out_dir, case, spec)
        upstream_submit = run_submit(pathlib.Path(sys.argv[1]).resolve(), "upstream", project, root)
        blood_submit = run_submit(pathlib.Path(sys.argv[2]).resolve(), "blood", project, root)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(root, ignore_errors=True)

    comparisons = {
        "cursor_states_exact": all(upstream_cases[case]["cursor"] == blood_cases[case]["cursor"] and upstream_cases[case]["cursor"].get("visible") for case in CASES),
        "exactly_one_multiline_paste_submission_each": len(upstream_submit["submitted_payloads"]) == 1 and len(blood_submit["submitted_payloads"]) == 1,
        "submitted_payloads_exact": len(upstream_submit["submitted_payloads"]) == 1 and len(blood_submit["submitted_payloads"]) == 1 and upstream_submit["submitted_payloads"][0] == blood_submit["submitted_payloads"][0],
    }
    row_reports = {}
    for case in CASES:
        for row in range(3):
            cmp = compare_rows(upstream_cases[case]["rows"][row] or [], blood_cases[case]["rows"][row] or [])
            row_reports[f"{case}_row{row}"] = cmp
            comparisons[f"{case}_row{row}_canonical_cell_sgr_exact"] = cmp["cells"] == 0
    report = {
        "date": "2026-12-31",
        "purpose": "Prove main-editor bracketed paste insertion and upstream paste sanitization against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 60x30 with a deterministic local mock provider. Literal bracketed-paste bytes are injected into the pane. Static cases cover simple ASCII, LF, CRLF, bare CR, tabs plus C0 and CSI control input, sixty snowmen, thirty wide emoji, and insertion in the middle of existing text. Streaming cases send the bracketed payload as separate tmux writes with sleeps, covering ASCII continuation, a CRLF split across writes, and a snowman UTF-8 sequence split across writes plus a stray continuation byte. Rows 24-26 are compared as canonical terminal cells plus SGR state and visible tmux cursor x/y/visibility is compared exactly. A final multiline paste is submitted and the complete provider chat-completion payload containing `one\\ntwo` is compared byte-for-byte after JSON decoding.",
        "scope_limitations": [
            "Only the measured bounded and streaming paste shapes are proven. Other chunk boundaries, EOF-terminated paste, OSC/DCS paste variants, maximum-content limits, paste while dialogs/completions/chat focus/agent busy are open. Zero-width-joiner grapheme rendering is a known open mismatch, undo/redo interaction, mouse placement and pixel parity remain open.",
        ],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "upstream_cases": upstream_cases,
        "blood_cases": blood_cases,
        "upstream_submit": upstream_submit,
        "blood_submit": blood_submit,
        "row_canonical": row_reports,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-editor-paste-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
