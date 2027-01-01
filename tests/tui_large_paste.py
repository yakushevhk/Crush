#!/usr/bin/env python3
"""Paired physical proof for upstream large-paste attachment lifecycle."""
import hashlib, json, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_runtime_block_wire as runtime
from tui_main_editor_cursor import cursor_state, capture_sgr, compare_rows
from cell_sgr_compare import parse_cells

UPSTREAM_SHA = runtime.UPSTREAM_SHA
PASTE_11 = "\n".join(f"line{i}" for i in range(1, 12))
PASTE_11_B = "\n".join(f"other{i}" for i in range(1, 12))
EXPECTED_WIRE = "\n<system_info>The files below have been attached by the user, consider them in your response</system_info>\n<file path='paste_1.txt'>\n\n" + PASTE_11 + "\n</file>\n"


def paste_text(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", "\x1b[200~" + text + "\x1b[201~"], check=True, stdout=subprocess.DEVNULL)


def terminal_rows(raw, rows):
    lines = raw.splitlines()
    return [parse_cells(lines[row]) if row < len(lines) else [] for row in rows]


def mask_digits(cells):
    return [("0" if ch.isdigit() else ch, style) for ch, style in cells]


def run_editor_case(binary, side, project, root, out_dir, case, paste_payloads, type_after="z"):
    data = root / f"data-large-{case}-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 60, 30, f"large{case[:7]}{side}", global_data=root / f"global-large-{case}-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} {case} did not reach landing")
        for payload in paste_payloads:
            paste_text(session, payload)
            time.sleep(0.2)
        if type_after:
            bp.send(session, type_after)
            time.sleep(0.2)
        state = cursor_state(session)
        raw = capture_sgr(session, out_dir / f"{side}-{case}.sgr.txt")
        rows = terminal_rows(raw, [23, 24, 25, 26])
        return {"cursor": state, "rows": rows, "has_paste_chip": "paste_1.txt" in raw, "has_second_paste_chip": "paste_2.txt" in raw}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_submit(binary, side, project, root, out_dir):
    data = root / f"data-large-submit-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 60, 30, f"largesub{side}", global_data=root / f"global-large-submit-{side}")
    with bp.BenchHandler.lock:
        payload_start = len(bp.BenchHandler.chat_payloads)
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} submit did not reach landing")
        paste_text(session, PASTE_11)
        time.sleep(0.25)
        bp.send(session, "Enter")
        if not bp.wait_text(session, "line10 line11", timeout=6)[0]:
            raise RuntimeError(f"{side} submit response did not render")
        time.sleep(0.6)
        final_cursor = cursor_state(session)
        raw = capture_sgr(session, out_dir / f"{side}-submit-final.sgr.txt")
        rows = terminal_rows(raw, list(range(1, 13)))
        with bp.BenchHandler.lock:
            payloads = list(bp.BenchHandler.chat_payloads[payload_start:])
        bp.send(session, "y")
        time.sleep(0.25)
        cleared_raw = capture_sgr(session, out_dir / f"{side}-submit-cleared.sgr.txt")
        cleared_rows = terminal_rows(cleared_raw, [23, 24, 25, 26])
        cleared_cursor = cursor_state(session)
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.2)
        restored_session, _restored_pid = bp.launch(binary, side, project, data, 60, 30, f"largeres{side}", global_data=root / f"global-large-submit-{side}", extra_args="--continue")
        restored_payloads = []
        try:
            if not bp.wait_text(restored_session, "line10 line11", timeout=6)[0]:
                raise RuntimeError(f"{side} restored transcript did not render")
            time.sleep(0.3)
            restored_cursor = cursor_state(restored_session)
            restored_raw = capture_sgr(restored_session, out_dir / f"{side}-submit-restored.sgr.txt")
            restored_rows = terminal_rows(restored_raw, list(range(1, 13)))
            with bp.BenchHandler.lock:
                restart_payload_start = len(bp.BenchHandler.chat_payloads)
            bp.type_prompt(restored_session, "after restart")
            deadline = time.time() + 6
            while time.time() < deadline:
                with bp.BenchHandler.lock:
                    restored_payloads = [payload for payload in bp.BenchHandler.chat_payloads[restart_payload_start:] if payload.get("tools")]
                if restored_payloads:
                    break
                time.sleep(0.03)
            if not restored_payloads:
                raise RuntimeError(f"{side} restored followup provider request missing")
            time.sleep(0.3)
            with bp.BenchHandler.lock:
                restored_payloads = [payload for payload in bp.BenchHandler.chat_payloads[restart_payload_start:] if payload.get("tools")]
        finally:
            subprocess.run(["tmux", "kill-session", "-t", restored_session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {
            "cursor": final_cursor,
            "rows": rows,
            "payloads": payloads,
            "expected_wire": EXPECTED_WIRE,
            "cleared_rows": cleared_rows,
            "cleared_cursor": cleared_cursor,
            "cleared_has_paste_chip": any("paste_1.txt" in "".join(ch for ch, _style in row) for row in cleared_rows),
            "restored_rows": restored_rows,
            "restored_cursor": restored_cursor,
            "restored_payloads": restored_payloads,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)



def payload_contains_user_wire(payload, wire):
    for message in payload.get("messages", []):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str) and wire in content:
            return True
        if isinstance(content, list) and any(isinstance(part, dict) and wire in part.get("text", "") for part in content):
            return True
    return False

def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_large_paste.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="large-paste-proof-"))
    out_dir = pathlib.Path("docs/ux/large-paste")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    cases = {
        "lines11": [PASTE_11],
        "cols1001": ["x" * 1001],
        "lines10": ["\n".join(f"small{i}" for i in range(1, 11))],
        "cols1000": ["x" * 1000],
        "twice": [PASTE_11, PASTE_11_B],
    }
    try:
        project = bp.make_project(root, server.server_port)
        upstream_cases = {case: run_editor_case(upstream_bin, "upstream", project, root, out_dir, case, payloads) for case, payloads in cases.items()}
        blood_cases = {case: run_editor_case(blood_bin, "blood", project, root, out_dir, case, payloads) for case, payloads in cases.items()}
        upstream_submit = run_submit(upstream_bin, "upstream", project, root, out_dir)
        blood_submit = run_submit(blood_bin, "blood", project, root, out_dir)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(root, ignore_errors=True)

    comparisons = {
        "cursor_states_exact": all(upstream_cases[case]["cursor"] == blood_cases[case]["cursor"] and upstream_cases[case]["cursor"].get("visible") for case in cases),
        "lines11_chip_present": upstream_cases["lines11"]["has_paste_chip"] and blood_cases["lines11"]["has_paste_chip"],
        "cols1001_chip_present": upstream_cases["cols1001"]["has_paste_chip"] and blood_cases["cols1001"]["has_paste_chip"],
        "lines10_not_attachment": not upstream_cases["lines10"]["has_paste_chip"] and not blood_cases["lines10"]["has_paste_chip"],
        "cols1000_not_attachment": not upstream_cases["cols1000"]["has_paste_chip"] and not blood_cases["cols1000"]["has_paste_chip"],
        "second_chip_numbered": upstream_cases["twice"]["has_second_paste_chip"] and blood_cases["twice"]["has_second_paste_chip"],
        "exactly_one_provider_request_each": len(upstream_submit["payloads"]) == 1 and len(blood_submit["payloads"]) == 1,
        "provider_payloads_exact": len(upstream_submit["payloads"]) == 1 and len(blood_submit["payloads"]) == 1 and upstream_submit["payloads"][0] == blood_submit["payloads"][0],
        "provider_user_wire_exact": len(upstream_submit["payloads"]) == 1 and upstream_submit["payloads"][0].get("messages", [{}])[-1].get("content") == EXPECTED_WIRE,
        "exactly_one_restart_agent_payload_each": len(upstream_submit["restored_payloads"]) == 1 and len(blood_submit["restored_payloads"]) == 1,
        "restart_provider_payloads_exact": len(upstream_submit["restored_payloads"]) == 1 and len(blood_submit["restored_payloads"]) == 1 and upstream_submit["restored_payloads"][0] == blood_submit["restored_payloads"][0],
        "restart_user_wire_replays_attachment_upstream": len(upstream_submit["restored_payloads"]) == 1 and payload_contains_user_wire(upstream_submit["restored_payloads"][0], EXPECTED_WIRE),
        "restart_user_wire_replays_attachment_blood": len(blood_submit["restored_payloads"]) == 1 and payload_contains_user_wire(blood_submit["restored_payloads"][0], EXPECTED_WIRE),
        "attachments_cleared_after_submit": not upstream_submit["cleared_has_paste_chip"] and not blood_submit["cleared_has_paste_chip"],
        "final_cursor_exact": upstream_submit["cursor"] == blood_submit["cursor"],
        "cleared_cursor_exact": upstream_submit["cleared_cursor"] == blood_submit["cleared_cursor"],
        "restored_cursor_exact": upstream_submit["restored_cursor"] == blood_submit["restored_cursor"],
    }
    row_reports = {}
    for case in cases:
        for row in range(4):
            cmp = compare_rows(upstream_cases[case]["rows"][row], blood_cases[case]["rows"][row])
            row_reports[f"{case}_editor_row{row}"] = cmp
            comparisons[f"{case}_editor_row{row}_canonical_cell_sgr_exact"] = cmp["cells"] == 0
    for row in range(12):
        up = upstream_submit["rows"][row]
        blood = blood_submit["rows"][row]
        # The upstream footer contains wall-clock duration/time digits. Mask
        # only digit glyphs in that single row; terminal cells and SGR styles
        # still have to line up exactly.
        if row == 11:
            up = mask_digits(up)
            blood = mask_digits(blood)
        cmp = compare_rows(up, blood)
        row_reports[f"submit_final_row{row + 1}"] = cmp
        comparisons[f"submit_final_row{row + 1}_canonical_cell_sgr_exact"] = cmp["cells"] == 0
    for row in range(4):
        cmp = compare_rows(upstream_submit["cleared_rows"][row], blood_submit["cleared_rows"][row])
        row_reports[f"submit_cleared_editor_row{row}"] = cmp
        comparisons[f"submit_cleared_editor_row{row}_canonical_cell_sgr_exact"] = cmp["cells"] == 0
    for row in range(12):
        up = upstream_submit["restored_rows"][row]
        blood = blood_submit["restored_rows"][row]
        if row == 11:
            up = mask_digits(up)
            blood = mask_digits(blood)
        cmp = compare_rows(up, blood)
        row_reports[f"submit_restored_row{row + 1}"] = cmp
        comparisons[f"submit_restored_row{row + 1}_canonical_cell_sgr_exact"] = cmp["cells"] == 0

    report = {
        "date": "2026-12-31",
        "purpose": "Prove upstream-shaped large-paste attachments against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 60x30 with a deterministic local mock provider. Literal bracketed paste bytes exercise the upstream thresholds: 11 lines attach, 1001 bytes in one line attach, exactly 10 lines and exactly 1000 bytes remain editor text, and a second large paste is numbered paste_2.txt. Editor chip rows and cursor x/y/visibility are compared as canonical terminal cells plus SGR state. A paste-only submission is then executed; transcript rows 1-12 are compared after masking only wall-clock digits in the metadata row, the complete provider payload is compared after JSON decoding, a typed character after completion proves the editor attachment chips were cleared, and both processes are restarted with --continue to compare the persisted transcript plus a follow-up tool-bearing agent payload proving attachment-content replay.",
        "scope_limitations": [
            "Only text large-paste attachments are proven. Binary image/audio pasted file paths, attachment removal/focus/mouse hit-testing, attachment truncation and N-more behavior, over-5MiB warnings, full Go http.DetectContentType classification, structured binary persistence, and pixel parity remain open. The transcript proof is a measured 60x30 dark-theme canonical cell+SGR proof, not a pixel proof.",
        ],
        "upstream_sha256": sha256(upstream_bin),
        "blood_sha256": sha256(blood_bin),
        "upstream_cases": upstream_cases,
        "blood_cases": blood_cases,
        "upstream_submit": upstream_submit,
        "blood_submit": blood_submit,
        "row_canonical": row_reports,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-large-paste-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
