#!/usr/bin/env python3
"""Physical upstream/Blood parity proof for checkpoint commands in the palette."""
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


def central_lines(capture, first_row=4, last_row=25, first_col=25, last_col=95):
    rows = capture.splitlines()
    return [row[first_col:last_col] for row in rows[first_row:last_row + 1]]


def run(binary, label):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"checkpoint-palette-{label}-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = bp.make_project(root, server.server_port)
    data = root / "data"
    data.mkdir()
    session, _pid = bp.launch(binary, label, project, data, 120, 30, f"ckptpal{label}")
    out = {"label": label, "passed": False}
    try:
        checks = {}
        checks["ready"] = bp.wait_text(session, "NORMAL", timeout=5)[0]
        bp.type_prompt(session, "streamsetup")
        checks["stream_seen"] = bp.wait_text(session, "stream-token-setup", timeout=5)[0]
        bp.wait_text(session, "synthetic-model", timeout=3)
        bp.type_prompt(session, "/compact")
        time.sleep(0.15)
        bp.send(session, "Enter")
        checks["compact_seen"] = bp.wait_token(session, "compact-token", timeout=10)[0]
        time.sleep(0.3)
        bp.send(session, "Escape")
        time.sleep(0.15)
        out["collapsed_capture"] = bp.capture(session)
        checks["collapsed_prompt_retained"] = "Keep this checkpoint?" in out["collapsed_capture"]
        checks["collapsed_editor_hidden"] = "Ready for instructions" not in out["collapsed_capture"]
        bp.send(session, "after")
        time.sleep(0.12)
        out["collapsed_typing_capture"] = bp.capture(session)
        checks["collapsed_typing_suppressed"] = "after" not in out["collapsed_typing_capture"]
        bp.send(session, "C-p")
        time.sleep(0.25)
        out["pending_palette"] = bp.capture(session)
        checks["pending_entries_seen"] = "Keep Checkpoint" in out["pending_palette"] and "Discard Checkpoint" in out["pending_palette"] and "Restore Checkpoint" not in out["pending_palette"]
        for _ in range(4):
            bp.send(session, "Down")
            time.sleep(0.04)
        bp.send(session, "Enter")
        time.sleep(0.55)
        bp.send(session, "C-p")
        time.sleep(0.25)
        out["kept_palette"] = bp.capture(session)
        checks["kept_entries_seen"] = "Compact (Preview First)" in out["kept_palette"] and "Restore Checkpoint" in out["kept_palette"] and "Keep Checkpoint" not in out["kept_palette"]
        for _ in range(5):
            bp.send(session, "Down")
            time.sleep(0.04)
        bp.send(session, "Enter")
        time.sleep(0.8)
        out["after_restore"] = bp.capture(session)
        checks["restore_removes_card"] = "Session Summary" not in out["after_restore"] and "compact-token" not in out["after_restore"]
        checks["restore_retains_rows"] = "streamsetup" in out["after_restore"] and "stream-token-setup" in out["after_restore"]
        out["passed"] = all(checks.values())
        out["checks"] = checks
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
        server.shutdown()
    return out


def compare(upstream, blood):
    return {
        "pending_palette_central_equal": central_lines(upstream["pending_palette"]) == central_lines(blood["pending_palette"]),
        "kept_palette_central_equal": central_lines(upstream["kept_palette"]) == central_lines(blood["kept_palette"]),
        "upstream_passed": upstream["passed"],
        "blood_passed": blood["passed"],
    }


def main():
    upstream_bin = sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin"
    blood_bin = sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-current"
    upstream = run(upstream_bin, "upstream")
    blood = run(blood_bin, "blood")
    checks = compare(upstream, blood)
    report = {
        "suite": "tui_checkpoint_palette",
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
