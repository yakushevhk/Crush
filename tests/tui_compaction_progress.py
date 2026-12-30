#!/usr/bin/env python3
"""Paired proof for the in-flight compaction progress pill."""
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
from cell_sgr_compare import compare_sgr_lines

SPINNER_CHARS = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def normalize_capture(text):
    lines = []
    for line in text.splitlines():
        line = re.sub(r"^   \S{15} Summarizing \d+s", "   <SCRAMBLE> Summarizing Ns", line)
        line = re.sub(r"^   \S{15} \d+s", "   <SCRAMBLE> Ns", line)
        line = re.sub(r"in \d+s", "in Ns", line)
        line = re.sub(r"\d\d:\d\d", "TIME", line)
        for char in SPINNER_CHARS:
            line = line.replace(char, "<spin>")
        lines.append(line)
    while len(lines) < 30:
        lines.append("")
    return lines[:30]


def capture_raw(session):
    return subprocess.run(["tmux", "capture-pane", "-p", "-e", "-t", session], capture_output=True, text=True).stdout


def normalize_raw_spinner(text):
    for char in SPINNER_CHARS:
        text = text.replace(char, "⠋")
    return text


def normalize_final_card(capture):
    lines = capture.splitlines()
    start = next((index for index, line in enumerate(lines) if ">8" in line), None)
    if start is None:
        return []
    card = lines[start:start + 11]
    while len(card) < 11:
        card.append("")
    out = []
    for line in card:
        line = re.sub(r"in \d+s", "in Ns", line)
        line = re.sub(r"\d\d:\d\d", "TIME", line)
        line = re.sub(r"/tmp/compaction-progress-proof-[^/\s]+", lambda m: "R" * len(m.group(0)), line)
        line = re.sub(r"data-progress-(?:upstream|blood)", "SIDE", line)
        line = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", lambda m: "0" * len(m.group(0)), line)
        line = re.sub(r"\d{10}-[0-9a-f]{12}\.txt", lambda m: "0" * len(m.group(0)), line)
        out.append(line)
    return out


def run_one(binary, side, project, root):
    data = root / f"data-progress-{side}"
    data.mkdir()
    session, pid = bp.launch(binary, side, project, data, 120, 30, f"compactprogress{side}", global_data=root / f"global-progress-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=7)
        bp.type_prompt(session, "streamsetup")
        bp.wait_text(session, "stream-token-setup", timeout=6)
        bp.wait_text(session, "synthetic-model", timeout=3)
        bp.send(session, "/")
        time.sleep(0.15)
        for _ in range(3):
            bp.send(session, "Down")
            time.sleep(0.03)
        bp.send(session, "Enter")
        time.sleep(0.25)
        dialog = bp.capture(session)
        bp.send(session, "slowcompact")
        bp.send(session, "Enter")
        time.sleep(0.7)
        initial = bp.capture(session)
        initial_raw = capture_raw(session)
        time.sleep(0.8)
        mid = bp.capture(session)
        mid_raw = capture_raw(session)
        deadline = time.time() + 8
        while time.time() < deadline and "Replaced " not in bp.capture(session):
            time.sleep(0.05)
        final = bp.capture(session)
        stats = bp.proc_stats(pid) if pid else None
        return {"dialog": dialog, "initial": initial, "initial_raw": initial_raw, "mid": mid, "mid_raw": mid_raw, "final": final, "stats": stats}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_compaction_progress.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="compaction-progress-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_one(sys.argv[1], "upstream", project, root)
        blood = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()
    upstream_initial_rows = normalize_capture(upstream["initial"])
    blood_initial_rows = normalize_capture(blood["initial"])
    initial_diffs = [{"row": index + 1, "upstream": upstream_initial_rows[index], "blood": blood_initial_rows[index]} for index in range(30) if upstream_initial_rows[index] != blood_initial_rows[index]]
    upstream_rows = normalize_capture(upstream["mid"])
    blood_rows = normalize_capture(blood["mid"])
    diffs = [{"row": index + 1, "upstream": upstream_rows[index], "blood": blood_rows[index]} for index in range(30) if upstream_rows[index] != blood_rows[index]]
    upstream_initial_pill_raw = normalize_raw_spinner(upstream["initial_raw"]).splitlines()[20:23]
    blood_initial_pill_raw = normalize_raw_spinner(blood["initial_raw"]).splitlines()[20:23]
    initial_pill_sgr = compare_sgr_lines(upstream_initial_pill_raw, blood_initial_pill_raw, canonical=True)
    upstream_pill_raw = normalize_raw_spinner(upstream["mid_raw"]).splitlines()[20:23]
    blood_pill_raw = normalize_raw_spinner(blood["mid_raw"]).splitlines()[20:23]
    pill_sgr = compare_sgr_lines(upstream_pill_raw, blood_pill_raw, canonical=True)
    upstream_final_card = normalize_final_card(upstream["final"])
    blood_final_card = normalize_final_card(blood["final"])
    final_card_diffs = [{"row": index + 1, "upstream": upstream_final_card[index], "blood": blood_final_card[index]} for index in range(min(len(upstream_final_card), len(blood_final_card))) if upstream_final_card[index] != blood_final_card[index]]
    structural = {
        "upstream_dialog": "Compact Session" in upstream["dialog"] and "Instructions" in upstream["dialog"],
        "blood_dialog": "Compact Session" in blood["dialog"] and "Instructions" in blood["dialog"],
        "upstream_pill": "Compacting • 2 Messages" in upstream["mid"],
        "blood_pill": "Compacting • 2 Messages" in blood["mid"],
        "upstream_hang_on": "> Hang on..." in upstream["mid"],
        "blood_hang_on": "> Hang on..." in blood["mid"],
        "upstream_no_command_echo": not re.search(r"(?m)^.?\s*/compact\s", upstream["mid"]),
        "blood_no_command_echo": not re.search(r"(?m)^.?\s*/compact\s", blood["mid"]),
        "upstream_result": "compact-token" in upstream["final"],
        "blood_result": "compact-token" in blood["final"],
        "upstream_no_child_processes": upstream["stats"] is not None and upstream["stats"].get("children") == 0,
        "blood_no_child_processes": blood["stats"] is not None and blood["stats"].get("children") == 0,
        "initial_pill_canonical_sgr": initial_pill_sgr["rows"] == 0 and initial_pill_sgr["cells"] == 0,
        "pill_canonical_sgr": pill_sgr["rows"] == 0 and pill_sgr["cells"] == 0,
        "initial_rows": len(initial_diffs) == 0,
        "final_card_rows": len(final_card_diffs) == 0 and len(upstream_final_card) == 11 and len(blood_final_card) == 11,
        "final_estimated_usage": "~0% (0)" in upstream["final"] and "~0% (0)" in blood["final"],
        "final_token_estimate": "Replaced 2 earlier messages • ~8 tokens" in upstream["final"] and "Replaced 2 earlier messages • ~8 tokens" in blood["final"],
        "streaming_checkpoint_progress": "Checkpoint 2/8.2K Tokens" in upstream["mid"] and "Checkpoint 2/8.2K Tokens" in blood["mid"],
        "streaming_card": "Summarizing…" in upstream["mid"] and "Summarizing…" in blood["mid"] and "compact-" in upstream["mid"] and "compact-" in blood["mid"],
        "final_compaction_metadata": "◇ synthetic-model via local in " in upstream["final"] and "◇ synthetic-model via local in " in blood["final"],
    }
    passed = not initial_diffs and not diffs and all(structural.values())
    artifact = {
        "passed": passed,
        "width": 120,
        "height": 30,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "initial_visual_rows_match": not initial_diffs,
        "visual_rows_match": not diffs,
        "structural": structural,
        "initial_diffs": initial_diffs,
        "diffs": diffs,
        "initial_pill_canonical_sgr": initial_pill_sgr,
        "pill_canonical_sgr": pill_sgr,
        "final_card_diffs": final_card_diffs,
        "upstream_final_card_normalized": upstream_final_card,
        "blood_final_card_normalized": blood_final_card,
        "upstream_initial": upstream["initial"],
        "blood_initial": blood["initial"],
        "upstream_mid": upstream["mid"],
        "blood_mid": blood["mid"],
        "upstream_final": upstream["final"],
        "blood_final": blood["final"],
        "process_stats": {"upstream": upstream["stats"], "blood": blood["stats"]},
        "scope": "physical paired loopback proof at 120x30: deterministic streamsetup turn, direct Compact Session command, slowcompact instruction delaying and chunking the checkpoint response, streaming mid-flight capture, and final completion. Validates upstream-shaped compaction pill text/position/color-bearing row shape, hidden command echo, Hang on editor placeholder, completion, streaming open compaction card, first-delta checkpoint token progress, 750ms progress throttle, final card alignment/separator-aware transcript wrapping, compaction metadata row, ceil-per-message token estimate, zeroed estimated usage after checkpoint adoption, and child-process audit. Braille spinner phase, scrambled pending glyphs, wall-clock elapsed seconds, and clock digits are normalized because independent processes cannot be cycle-aligned.",
        "known_gaps": [
            "exact output-token budgets beyond the measured unknown-context 8.2K case, reasoning phase, token progress beyond the throttled deterministic chunks, truncation/narrow sizes, failure/cancel outcome pill/toast, cross-session visibility, queued/todo priority interactions, and byte/SGR/pixel parity remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-compaction-progress-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "initial_visual_rows_match": not initial_diffs, "visual_rows_match": not diffs, "structural_failed": sorted(k for k, v in structural.items() if not v), "initial_diff_count": len(initial_diffs), "diff_count": len(diffs), "initial_pill_sgr_cells": initial_pill_sgr["cells"], "pill_sgr_cells": pill_sgr["cells"], "final_card_diffs": len(final_card_diffs)}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
