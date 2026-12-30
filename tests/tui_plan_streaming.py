#!/usr/bin/env python3
"""Paired physical proof for streaming open plan cards and pending-turn spinners."""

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
        line = re.sub(r"^   \S+ \d+s$", "   <SCRAMBLE> <ELAPSED>", line)
        line = re.sub(r"^  ⏸  .*$", "  ⏸  <WORKING>", line)
        lines.append(line)
    while len(lines) < 30:
        lines.append("")
    return lines[:30]


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_one(binary, side, project, root):
    data = root / f"data-stream-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"planstream{side}", global_data=root / f"global-stream-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.send(session, "BTab")
        time.sleep(0.8 if side == "upstream" else 0.45)
        bp.type_prompt(session, "planopen")
        time.sleep(1.0)
        return bp.capture(session)
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def compare(upstream, blood):
    up = normalize_capture(upstream)
    down = normalize_capture(blood)
    return up == down, [{"row": index + 1, "upstream": up[index], "blood": down[index]} for index in range(30) if up[index] != down[index]]


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_plan_streaming.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="plan-streaming-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_one(sys.argv[1], "upstream", project, root)
        blood = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()
    same, diffs = compare(upstream, blood)
    upstream_rows = normalize_capture(upstream)
    blood_rows = normalize_capture(blood)
    structural = {
        "upstream_open_card_top": upstream_rows[3].startswith("   ╭"),
        "blood_open_card_top": blood_rows[3].startswith("   ╭"),
        "upstream_no_bottom_border": not any(row.startswith("   ╰") for row in upstream_rows[:20]),
        "blood_no_bottom_border": not any(row.startswith("   ╰") for row in blood_rows[:20]),
        "upstream_spinner_shape": upstream_rows[12].startswith("   <SCRAMBLE> "),
        "blood_spinner_shape": blood_rows[12].startswith("   <SCRAMBLE> "),
        "upstream_marker_hidden": "CRUSH_PLAN_START" not in upstream,
        "blood_marker_hidden": "CRUSH_PLAN_START" not in blood,
    }
    passed = same and all(structural.values())
    artifact = {
        "passed": passed,
        "width": 120,
        "height": 30,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "visual_rows_match": same,
        "structural": structural,
        "diffs": diffs,
        "upstream_rows": upstream_rows,
        "blood_rows": blood_rows,
        "scope": "physical tmux comparison at 120x30 using a loopback provider that streams CRUSH_PLAN_START plus partial plan markdown and then keeps the SSE stream open; validates exact-line marker hiding, open card top/side borders without bottom border, streamed markdown rows, pending-turn spinner position/shape/elapsed-seconds presence, and editor busy row. Scrambled spinner glyphs, exact elapsed-second phase, and random working-placeholder wording are masked as explicitly nondeterministic.",
        "known_gaps": [
            "exact xxh3/Go-PCG scramble glyphs, gradient colors, birth/fade lifecycle, multi-chunk partial markdown wrapping, narrow sizes, SGR/pixel parity, and cancellation while the stream remains open remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-plan-streaming-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "visual_rows_match": same, "structural_failed": sorted(k for k, v in structural.items() if not v)}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
