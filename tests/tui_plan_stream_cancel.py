#!/usr/bin/env python3
"""Paired physical proof for cancellation of a streaming open plan card."""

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
        lines.append(line)
    while len(lines) < 30:
        lines.append("")
    return lines[:30]


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_one(binary, side, project, root):
    data = root / f"data-plan-cancel-{side}"
    data.mkdir()
    session, pid = bp.launch(binary, side, project, data, 120, 30, f"plancancel{side}", global_data=root / f"global-plan-cancel-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.send(session, "BTab")
        time.sleep(0.8 if side == "upstream" else 0.45)
        bp.type_prompt(session, "planopen")
        time.sleep(1.0)
        bp.send(session, "Escape")
        time.sleep(0.15)
        bp.send(session, "Escape")
        time.sleep(0.8)
        stats = bp.proc_stats(pid) if pid else None
        return bp.capture(session), stats
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_plan_stream_cancel.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="plan-stream-cancel-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream, upstream_stats = run_one(sys.argv[1], "upstream", project, root)
        blood, blood_stats = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()
    upstream_rows = normalize_capture(upstream)
    blood_rows = normalize_capture(blood)
    diffs = [{"row": index + 1, "upstream": upstream_rows[index], "blood": blood_rows[index]} for index in range(30) if upstream_rows[index] != blood_rows[index]]
    structural = {
        "upstream_no_open_card_border": not any(row.startswith("   ╭") or row.startswith("   │") for row in upstream_rows[:20]),
        "blood_no_open_card_border": not any(row.startswith("   ╭") or row.startswith("   │") for row in blood_rows[:20]),
        "upstream_plain_markdown_shape": upstream_rows[3].lstrip().startswith("Plan") and upstream_rows[5].lstrip().startswith("## Critical Files") and upstream_rows[7].lstrip().startswith("• src/example.py"),
        "blood_plain_markdown_shape": blood_rows[3].lstrip().startswith("Plan") and blood_rows[5].lstrip().startswith("## Critical Files") and blood_rows[7].lstrip().startswith("• src/example.py"),
        "upstream_cancel_banner": upstream_rows[9].startswith("   Canceled"),
        "blood_cancel_banner": blood_rows[9].startswith("   Canceled"),
        "upstream_marker_hidden": "CRUSH_PLAN_START" not in upstream,
        "blood_marker_hidden": "CRUSH_PLAN_START" not in blood,
        "upstream_editor_ready": "Let's plan" in upstream,
        "blood_editor_ready": "Let's plan" in blood,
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
        "diffs": diffs,
        "upstream_rows": upstream_rows,
        "blood_rows": blood_rows,
        "process_stats": {"upstream": upstream_stats, "blood": blood_stats},
        "scope": "physical tmux comparison at 120x30 using a loopback provider that streams CRUSH_PLAN_START plus partial plan markdown and keeps the SSE stream open; double-Escape cancels the live stream. Validates removal of the transient open card, plain markdown rendering of the partial response, hidden marker text, exact Canceled banner position, restored plan editor, and absence of child processes after cancellation",
        "known_gaps": [
            "single-Escape arming timing, cancellation before the start marker, cancellation while tool calls are active, cancellation during non-plan markdown, narrow sizes, SGR/pixel parity, exact provider socket close timing, and restored-session rendering of cancelled partial plans remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-plan-stream-cancel-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "visual_rows_match": not diffs, "structural_failed": sorted(k for k, v in structural.items() if not v)}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
