#!/usr/bin/env python3
"""Paired proof that provider retry honors retry-after-ms instead of fixed backoff."""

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
        line = re.sub(r"in \d+s", "in Ns", line)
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
    data = root / f"data-retry-after-{side}"
    data.mkdir()
    session, pid = bp.launch(binary, side, project, data, 120, 30, f"retryafter{side}", global_data=root / f"global-retry-after-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        with bp.BenchHandler.lock:
            bp.BenchHandler.retry_attempt_times.clear()
        bp.type_prompt(session, "retryafter")
        deadline = time.time() + 4
        while time.time() < deadline and "retry after ok" not in bp.capture(session):
            time.sleep(0.04)
        capture = bp.capture(session)
        with bp.BenchHandler.lock:
            times = list(bp.BenchHandler.retry_attempt_times.get("retryafter", []))
        stats = bp.proc_stats(pid) if pid else None
        return capture, times, stats
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: provider_retry_after.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="retry-after-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream, upstream_times, upstream_stats = run_one(sys.argv[1], "upstream", project, root)
        blood, blood_times, blood_stats = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()
    upstream_rows = normalize_capture(upstream)
    blood_rows = normalize_capture(blood)
    diffs = [{"row": index + 1, "upstream": upstream_rows[index], "blood": blood_rows[index]} for index in range(30) if upstream_rows[index] != blood_rows[index]]
    upstream_delta = upstream_times[1] - upstream_times[0] if len(upstream_times) >= 2 else None
    blood_delta = blood_times[1] - blood_times[0] if len(blood_times) >= 2 else None
    structural = {
        "upstream_two_attempts": len(upstream_times) == 2,
        "blood_two_attempts": len(blood_times) == 2,
        "upstream_retry_after_ms_honored": upstream_delta is not None and 0.075 <= upstream_delta <= 0.5,
        "blood_retry_after_ms_honored": blood_delta is not None and 0.075 <= blood_delta <= 0.5,
        "retry_delay_close": upstream_delta is not None and blood_delta is not None and abs(upstream_delta - blood_delta) <= 0.08,
        "upstream_result_visible": "retry after ok" in upstream,
        "blood_result_visible": "retry after ok" in blood,
        "upstream_no_child_processes": upstream_stats is not None and upstream_stats.get("children") == 0,
        "blood_no_child_processes": blood_stats is not None and blood_stats.get("children") == 0,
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
        "structural": structural,
        "retry_attempt_deltas_ms": {"upstream": None if upstream_delta is None else upstream_delta * 1000, "blood": None if blood_delta is None else blood_delta * 1000},
        "retry_attempt_counts": {"upstream": len(upstream_times), "blood": len(blood_times)},
        "diffs": diffs,
        "upstream_rows": upstream_rows,
        "blood_rows": blood_rows,
        "process_stats": {"upstream": upstream_stats, "blood": blood_stats},
        "scope": "physical paired loopback proof at 120x30: first OpenAI-compatible streaming request receives HTTP 503 with retry-after-ms: 120, then the retried request succeeds. Validates exact two-attempt behavior, subsecond header-driven retry delay within paired tolerance, identical final normalized rows, visible final content, and no child processes. Wall-clock elapsed-second rounding in the metadata row is normalized as nondeterministic; fixed five-second exponential backoff would fail the server-side timing bound.",
        "known_gaps": [
            "HTTP-date Retry-After wall-clock timing, auth-refresh retry reset, retry notification progress rows, retry-after values above one second, all providers, narrow sizes, and byte/SGR/pixel parity remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "provider-retry-after-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "visual_rows_match": not diffs, "retry_attempt_deltas_ms": artifact["retry_attempt_deltas_ms"], "structural_failed": sorted(k for k, v in structural.items() if not v)}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
