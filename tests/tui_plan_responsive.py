#!/usr/bin/env python3
"""Paired responsive proof for completed plan cards, metadata separators, and handoff layout."""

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

SIZES = [(60, 20), (80, 24), (120, 30), (160, 40)]


def normalize_capture(text, height):
    lines = []
    for line in text.splitlines():
        line = re.sub(r"\d\d:\d\d", "TIME", line)
        line = re.sub(r"0% \(\d+\)", "0% (N)", line)
        lines.append(line)
    while len(lines) < height:
        lines.append("")
    return lines[:height]


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_one(binary, side, project, root, width, height):
    data = root / f"data-responsive-{side}-{width}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, width, height, f"planresp{width}{side}", global_data=root / f"global-responsive-{side}-{width}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.send(session, "BTab")
        time.sleep(0.8 if side == "upstream" else 0.45)
        bp.type_prompt(session, "planready")
        time.sleep(3.0)
        return bp.capture(session)
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_plan_responsive.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="plan-responsive-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    size_results = []
    try:
        project = bp.make_project(root, server.server_port)
        for width, height in SIZES:
            upstream = run_one(sys.argv[1], "upstream", project, root, width, height)
            blood = run_one(sys.argv[2], "blood", project, root, width, height)
            upstream_rows = normalize_capture(upstream, height)
            blood_rows = normalize_capture(blood, height)
            diffs = [{"row": index + 1, "upstream": upstream_rows[index], "blood": blood_rows[index]} for index in range(height) if upstream_rows[index] != blood_rows[index]]
            structural = {
                "upstream_metadata_separator": any("synthetic-model via local" in row and "─" in row for row in upstream_rows),
                "blood_metadata_separator": any("synthetic-model via local" in row and "─" in row for row in blood_rows),
                "upstream_handoff_question": any("Ready to start coding?" in row for row in upstream_rows),
                "blood_handoff_question": any("Ready to start coding?" in row for row in blood_rows),
                "upstream_closed_card": any(row.lstrip().startswith("╰") for row in upstream_rows),
                "blood_closed_card": any(row.lstrip().startswith("╰") for row in blood_rows),
            }
            size_results.append({
                "width": width,
                "height": height,
                "passed": not diffs and all(structural.values()),
                "visual_rows_match": not diffs,
                "structural": structural,
                "diffs": diffs,
                "upstream_rows": upstream_rows,
                "blood_rows": blood_rows,
            })
    finally:
        server.shutdown()
        server.server_close()
    passed = all(result["passed"] for result in size_results)
    artifact = {
        "passed": passed,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "sizes": size_results,
        "scope": "physical tmux comparison at 60x20, 80x24, 120x30, and 160x40 using the deterministic planready loopback response; validates complete normalized rows for closed responsive plan cards, metadata separator visibility and position, blank-row allocation between transcript and inline handoff, handoff question/buttons, sidebar/header presence where applicable, and stacked narrow buttons",
        "known_gaps": [
            "keyboard/mouse interaction is proven separately at 120x30; multi-line wrapped plans, SGR/pixel parity, resizing while the handoff is open, scrolled transcript positions, and handoff feedback mode at non-120 sizes remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-plan-responsive-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "sizes": {f"{r['width']}x{r['height']}": {"visual_rows_match": r["visual_rows_match"], "structural_failed": sorted(k for k, v in r["structural"].items() if not v)} for r in size_results}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
