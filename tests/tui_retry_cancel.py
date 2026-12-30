#!/usr/bin/env python3
"""Paired physical proof for cancellation while a provider retry is pending."""

import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp


def normalize_capture(text):
    lines = []
    for line in text.splitlines():
        line = re.sub(r"\d\d:\d\d", "TIME", line)
        line = re.sub(r"0% \(\d+\)", "0% (N)", line)
        for value in ("Ready!", "Ready...", "Ready?", "Ready for instructions"):
            line = line.replace("> " + value, "> READY")
        lines.append(line)
    while len(lines) < 30:
        lines.append("")
    return lines[:30]


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_one(binary, side, project, root):
    data = root / f"data-retry-cancel-{side}"
    data.mkdir()
    session, pid = bp.launch(binary, side, project, data, 120, 30, f"retrycancel{side}", global_data=root / f"global-retry-cancel-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.type_prompt(session, "retryhang")
        time.sleep(0.65)
        bp.send(session, "Escape")
        time.sleep(0.12)
        bp.send(session, "Escape")
        started = time.perf_counter()
        cancel_seen = None
        while time.perf_counter() - started < 4.0:
            text = bp.capture(session)
            if "Canceled" in text or "cancelled" in text:
                cancel_seen = (time.perf_counter() - started) * 1000.0
                break
            time.sleep(0.05)
        time.sleep(0.25)
        stats = bp.proc_stats(pid) if pid else None
        return bp.capture(session), stats, cancel_seen
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_retry_cancel.py UPSTREAM_BIN BLOOD_BIN")
    bp.BenchHandler.drop_attempts = {}
    root = pathlib.Path(tempfile.mkdtemp(prefix="retry-cancel-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream, upstream_stats, upstream_ms = run_one(sys.argv[1], "upstream", project, root)
        blood, blood_stats, blood_ms = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()
    upstream_rows = normalize_capture(upstream)
    blood_rows = normalize_capture(blood)
    diffs = [{"row": index + 1, "upstream": upstream_rows[index], "blood": blood_rows[index]} for index in range(30) if upstream_rows[index] != blood_rows[index]]
    structural = {
        "upstream_cancel_visible": upstream_ms is not None,
        "blood_cancel_visible": blood_ms is not None,
        "upstream_no_child_processes": upstream_stats is not None and upstream_stats.get("children") == 0,
        "blood_no_child_processes": blood_stats is not None and blood_stats.get("children") == 0,
        "upstream_no_retry_error": "retry budget exhausted" not in upstream and "provider returned HTTP" not in upstream,
        "blood_no_retry_error": "retry budget exhausted" not in blood and "provider returned HTTP" not in blood,
    }
    passed = not diffs and all(structural.values())
    artifact = {
        "passed": passed,
        "width": 120,
        "height": 30,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "visual_rows_match": not diffs,
        "cancel_visible_ms_after_second_escape": {"upstream": upstream_ms, "blood": blood_ms},
        "structural": structural,
        "diffs": diffs,
        "upstream_rows": upstream_rows,
        "blood_rows": blood_rows,
        "process_stats": {"upstream": upstream_stats, "blood": blood_stats},
        "scope": "physical tmux comparison at 120x30 using a loopback provider whose first agent response is retryable HTTP 503 and whose retry would hold the SSE stream open. Double-Escape occurs while the client is in the retry lifecycle. Validates visible cancellation, no retry-budget error leakage, matched final rows, and zero child processes",
        "known_gaps": [
            "exact upstream retry backoff timing, cancellation before the first response, retry-after header handling, all retryable statuses, narrow sizes, SGR/pixel parity, and exact socket close timing remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-retry-cancel-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "visual_rows_match": not diffs, "cancel_ms": {"upstream": upstream_ms, "blood": blood_ms}, "structural_failed": sorted(k for k, v in structural.items() if not v)}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
