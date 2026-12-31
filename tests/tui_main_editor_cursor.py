#!/usr/bin/env python3
"""Paired physical proof for main-editor hardware cursor lifecycle."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_agent_subprocess as wirebase
import tui_runtime_block_wire as runtime
from cell_sgr_compare import parse_cells, canonical_cell

UPSTREAM_SHA = runtime.UPSTREAM_SHA

class CursorHandler(BaseHTTPRequestHandler):
    payloads = []

    def log_message(self, *args):
        return

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
        type(self).payloads.append(payload)
        if payload.get("tools"):
            time.sleep(1.2)
        chunks = [
            wirebase.sse_chunk({"role": "assistant"}),
            wirebase.sse_chunk({"content": "bench-response-abc"}),
            wirebase.sse_chunk({}, "stop"),
            wirebase.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}),
            "data: [DONE]\n\n",
        ]
        body = "".join(chunks).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)



def cursor_state(session):
    return runtime.cursor_state(session)


def capture_sgr(session, path):
    result = bp.tmux("capture-pane", "-t", session, "-p", "-e")
    path.write_text(result.stdout)
    return result.stdout


def editor_row(raw, needle):
    lines = raw.splitlines()
    plain_lines = []
    import re
    for line in lines:
        plain_lines.append(re.sub(r"\x1b(?:\[[0-9;:?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))", "", line))
    index = next((i for i, line in enumerate(plain_lines) if needle in line), None)
    if index is None:
        return None, index
    return parse_cells(lines[index]), index


def compare_rows(upstream, blood):
    details = []
    count = 0
    width = max(len(upstream), len(blood))
    for col in range(width):
        a = canonical_cell(upstream[col] if col < len(upstream) else (" ", {}))
        b = canonical_cell(blood[col] if col < len(blood) else (" ", {}))
        if a != b:
            details.append({"col": col, "upstream": repr(a), "blood": repr(b)})
            count += 1
    return {"cells": count, "details": details[:20]}


def run_side(binary, side, project, root, out_dir):
    CursorHandler.payloads = []
    data = root / f"data-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f"maincursor{side}", global_data=root / f"global-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not reach landing")
        time.sleep(0.25)
        states = {"initial": cursor_state(session)}
        bp.send(session, "abc")
        if not bp.wait_text(session, "abc", timeout=3)[0]:
            raise RuntimeError(f"{side} typed text missing")
        states["typed_end"] = cursor_state(session)
        bp.send(session, "Left", "Left")
        time.sleep(0.2)
        states["left_two"] = cursor_state(session)
        typed_raw = capture_sgr(session, out_dir / f"{side}-typed.sgr.txt")
        bp.send(session, "Tab")
        time.sleep(0.25)
        states["tab_while_landing"] = cursor_state(session)
        bp.send(session, "Enter")
        time.sleep(0.45)
        states["while_running"] = cursor_state(session)
        if not bp.wait_text(session, "bench-response-abc", timeout=6)[0]:
            raise RuntimeError(f"{side} response missing")
        time.sleep(0.35)
        states["after_enter_completed"] = cursor_state(session)
        bp.send(session, "Tab")
        time.sleep(0.25)
        states["tab_to_chat"] = cursor_state(session)
        bp.send(session, "Tab")
        time.sleep(0.25)
        states["tab_back_to_editor"] = cursor_state(session)
        final = bp.capture(session)
        (out_dir / f"{side}-final.txt").write_text(final)
        payloads = list(CursorHandler.payloads)
        return {
            "cursor_states": states,
            "typed_row": editor_row(typed_raw, "abc"),
            "completed": "bench-response-abc" in final,
            "payloads": payloads,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_main_editor_cursor.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="main-editor-cursor-proof-"))
    out_dir = pathlib.Path("docs/ux/main-editor-cursor")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), CursorHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_side(pathlib.Path(sys.argv[1]).resolve(), "upstream", project, root, out_dir)
        blood = run_side(pathlib.Path(sys.argv[2]).resolve(), "blood", project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(root, ignore_errors=True)
    row_cmp = compare_rows(upstream["typed_row"][0] or [], blood["typed_row"][0] or [])
    visible_keys = ["initial", "typed_end", "left_two", "tab_while_landing", "while_running", "after_enter_completed", "tab_back_to_editor"]
    comparisons = {
        "visible_hardware_cursor_states_exact": all(upstream["cursor_states"][key] == blood["cursor_states"][key] and upstream["cursor_states"][key].get("visible") for key in visible_keys),
        "chat_focus_hides_cursor_exact": upstream["cursor_states"]["tab_to_chat"].get("visible") is False and blood["cursor_states"]["tab_to_chat"].get("visible") is False,
        "typed_row_same_terminal_row": upstream["typed_row"][1] == blood["typed_row"][1] and upstream["typed_row"][1] is not None,
        "typed_row_canonical_cell_sgr_exact": row_cmp["cells"] == 0,
        "execution_completed_exact": upstream["completed"] and blood["completed"],
        "provider_wires_exact": upstream["payloads"] == blood["payloads"] and len(upstream["payloads"]) >= 2,
    }
    report = {
        "date": "2026-12-31",
        "purpose": "Prove the main editor hardware cursor lifecycle against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 100x30 with a deterministic local mock provider. The proof records tmux cursor x/y/visibility on the empty landing editor, after typing abc, after two Left keys, after Tab while still in landing state, while the provider turn is still streaming, after completing the turn, after Tab to chat focus, and after Tab back to the editor. The typed editor row is compared as canonical terminal cells plus SGR state; provider payloads are compared exactly because both sides use the same synthetic project path and mock server.",
        "scope_limitations": [
            "Only single-line ASCII input at 100x30 is proven. Multiline ctrl+j, wrapping, scrolling, paste, Unicode/grapheme width, mouse placement, frame-level spinner animation timing, dialogs with their own inputs, inline editors, and pixel parity remain open.",
            "The initial placeholder is intentionally not compared because upstream randomizes it; the typed row is deterministic.",
        ],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "upstream": upstream,
        "blood": blood,
        "typed_row_canonical": row_cmp,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-main-editor-cursor-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
