#!/usr/bin/env python3
"""Physical upstream/Blood parity proof for the commands palette."""
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp


def central_lines(capture, first_row, last_row, first_col=25, last_col=95):
    rows = capture.splitlines()
    return [row[first_col:last_col] for row in rows[first_row:last_row + 1]]


def dialog_lines(capture):
    rows = capture.splitlines()
    return [row[33:87] for row in rows[9:21]]


def run(binary, label):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"commands-{label}-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = bp.make_project(root, server.server_port)
    data = root / "data"
    data.mkdir()
    session, _pid = bp.launch(binary, label, project, data, 120, 30, f"cmdpal{label}")
    out = {"label": label, "passed": False}
    try:
        checks = {}
        checks["ready"] = bp.wait_text(session, "NORMAL", timeout=5)[0]
        bp.send(session, "C-p")
        time.sleep(0.2)
        bp.send(session, "C-p")
        time.sleep(0.25)
        out["wrapped_no_session"] = bp.capture(session)
        checks["wrapped_no_session_seen"] = "Quit" in out["wrapped_no_session"] and "Open External Editor" in out["wrapped_no_session"]
        bp.send(session, "Escape")
        time.sleep(0.12)
        bp.send(session, "C-p")
        time.sleep(0.12)
        bp.send(session, "C-n")
        time.sleep(0.25)
        out["after_ctrl_n"] = bp.capture(session)
        checks["ctrl_n_closes_palette"] = "Commands" not in out["after_ctrl_n"]
        checks["ctrl_n_no_transcript_noise"] = "new session" not in out["after_ctrl_n"]
        bp.type_prompt(session, "streamsetup")
        checks["stream_seen"] = bp.wait_text(session, "stream-token-setup", timeout=5)[0]
        bp.wait_text(session, "synthetic-model", timeout=3)
        bp.send(session, "/")
        time.sleep(0.25)
        out["slash"] = bp.capture(session)
        checks["slash_dialog_seen"] = "Commands" in out["slash"] and "Type to filter" in out["slash"]
        bp.send(session, "compact")
        time.sleep(0.25)
        out["typed"] = bp.capture(session)
        typed_rows = "\n".join(central_lines(out["typed"], 4, 25))
        checks["typed_preview_first"] = typed_rows.find("Compact (Preview First)") < typed_rows.find("Compact Session")
        bp.send(session, "Enter")
        time.sleep(0.3)
        out["preview_dialog"] = bp.capture(session)
        checks["preview_dialog_seen"] = "Compact (Preview First)" in out["preview_dialog"] and "applied if you keep it" in out["preview_dialog"]
        bp.send(session, "Escape")
        time.sleep(0.15)
        out["filter_captures"] = {}
        for filter_text in ("session", "clear", "model", "toggle", "xyz"):
            bp.send(session, "/")
            time.sleep(0.12)
            bp.send(session, filter_text)
            time.sleep(0.22)
            out["filter_captures"][filter_text] = bp.capture(session)
            bp.send(session, "Escape")
            time.sleep(0.08)
        bp.send(session, "/")
        time.sleep(0.15)
        for _ in range(3):
            bp.send(session, "Down")
            time.sleep(0.04)
        bp.send(session, "Enter")
        time.sleep(0.25)
        out["direct_dialog"] = bp.capture(session)
        checks["direct_dialog_seen"] = "Compact Session" in out["direct_dialog"] and "Compact (Preview First)" not in out["direct_dialog"]
        checks["direct_description_seen"] = "Empty is fine" in out["direct_dialog"] and "whole session" in out["direct_dialog"]
        bp.send(session, "Enter")
        checks["direct_compact_seen"] = bp.wait_token(session, "compact-token", timeout=10)[0]
        time.sleep(0.6)
        out["direct_final"] = bp.capture(session)
        checks["direct_no_preview_prompt"] = "Keep this checkpoint?" not in out["direct_final"]
        checks["direct_retains_visible_rows"] = "streamsetup" in out["direct_final"] and "stream-token-setup" in out["direct_final"]
        checks["direct_card_seen"] = "Session Summary" in out["direct_final"] and "Replaced " in out["direct_final"]
        out["passed"] = all(checks.values())
        out["checks"] = checks
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
        server.shutdown()
    return out


def compare(upstream, blood):
    checks = {}
    checks["wrapped_no_session_central_equal"] = central_lines(upstream["wrapped_no_session"], 4, 25) == central_lines(blood["wrapped_no_session"], 4, 25)
    checks["slash_central_equal"] = central_lines(upstream["slash"], 4, 25) == central_lines(blood["slash"], 4, 25)
    checks["typed_central_equal"] = central_lines(upstream["typed"], 4, 25) == central_lines(blood["typed"], 4, 25)
    checks["preview_dialog_equal"] = dialog_lines(upstream["preview_dialog"]) == dialog_lines(blood["preview_dialog"])
    checks["direct_dialog_equal"] = dialog_lines(upstream["direct_dialog"]) == dialog_lines(blood["direct_dialog"])
    for filter_text in ("session", "clear", "model", "toggle", "xyz"):
        checks[f"filter_{filter_text}_central_equal"] = central_lines(upstream["filter_captures"][filter_text], 4, 25) == central_lines(blood["filter_captures"][filter_text], 4, 25)
    checks["upstream_passed"] = upstream["passed"]
    checks["blood_passed"] = blood["passed"]
    return checks


def main():
    upstream_bin = sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin"
    blood_bin = sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-current"
    upstream = run(upstream_bin, "upstream")
    blood = run(blood_bin, "blood")
    checks = compare(upstream, blood)
    report = {
        "suite": "tui_commands_palette",
        "upstream_binary": upstream_bin,
        "upstream_binary_sha256": hashlib.sha256(pathlib.Path(upstream_bin).read_bytes()).hexdigest(),
        "blood_binary": blood_bin,
        "blood_binary_sha256": hashlib.sha256(pathlib.Path(blood_bin).read_bytes()).hexdigest(),
        "passed": all(checks.values()),
        "checks": checks,
        "upstream_checks": upstream["checks"],
        "blood_checks": blood["checks"],
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
