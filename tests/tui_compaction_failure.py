#!/usr/bin/env python3
"""Paired physical proof for provider failures during direct compaction."""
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


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def normalize_capture(text):
    lines = []
    for line in text.splitlines():
        line = re.sub(r"in \d+s", "in Ns", line)
        line = re.sub(r"\d\d:\d\d", "TIME", line)
        line = re.sub(r"^(\s+)\S{8}/project", r"\1<root>/project", line)
        for value in ("Ready!", "Ready...", "Ready?", "Ready for instructions", "Brrrrr..."):
            line = line.replace("> " + value, "> READY")
        lines.append(line)
    while len(lines) < 30:
        lines.append("")
    return lines[:30]


def styled_capture(session):
    return subprocess.run(["tmux", "capture-pane", "-t", session, "-p", "-e"], capture_output=True, text=True).stdout


def run_one(binary, side, project, root, instruction, label):
    data = root / f"data-{label}-{side}"
    data.mkdir()
    session, pid = bp.launch(binary, side, project, data, 120, 30, f"{label}{side}", global_data=root / f"global-{label}-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.type_prompt(session, "streamsetup")
        bp.wait_text(session, "stream-token-setup", timeout=6)
        bp.wait_text(session, "synthetic-model", timeout=3)
        time.sleep(0.2)
        bp.send(session, "/")
        time.sleep(0.15)
        for _ in range(3):
            bp.send(session, "Down")
            time.sleep(0.03)
        bp.send(session, "Enter")
        time.sleep(0.25)
        bp.send(session, instruction)
        bp.send(session, "Enter")
        time.sleep(2.0)
        capture = bp.capture(session)
        styled = styled_capture(session)
        stats = bp.proc_stats(pid) if pid else None
        checkpoint_in_journal = False
        for journal in data.glob("sessions/*/messages.jsonl"):
            checkpoint_in_journal = checkpoint_in_journal or "crush_compaction" in journal.read_text()
        return {"capture": capture, "styled": styled, "stats": stats, "checkpoint_in_journal": checkpoint_in_journal}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def rows_at(text, indexes):
    lines = text.splitlines()
    return [lines[index - 1] if index - 1 < len(lines) else "" for index in indexes]


def compare_case(upstream, blood, expected_detail, key_indexes, require_partial=False):
    upstream_rows = normalize_capture(upstream["capture"])
    blood_rows = normalize_capture(blood["capture"])
    diffs = [{"row": index + 1, "upstream": upstream_rows[index], "blood": blood_rows[index]} for index in range(30) if upstream_rows[index] != blood_rows[index]]
    key_sgr = compare_sgr_lines(rows_at(upstream["styled"], key_indexes), rows_at(blood["styled"], key_indexes), canonical=True, normalize_placeholders=True)
    structural = {
        "error_header": "ERROR  Summarization Error" in upstream["capture"] and "ERROR  Summarization Error" in blood["capture"],
        "error_detail": expected_detail in upstream["capture"] and expected_detail in blood["capture"],
        "warning": "WARNING  Compaction failed" in upstream["capture"] and "WARNING  Compaction failed" in blood["capture"],
        "no_checkpoint_card": all("Session Summary" not in item["capture"] and "Replaced " not in item["capture"] for item in (upstream, blood)),
        "blood_no_checkpoint_journal": not blood["checkpoint_in_journal"],
        "no_child_processes": upstream["stats"] is not None and upstream["stats"].get("children") == 0 and blood["stats"] is not None and blood["stats"].get("children") == 0,
        "visual_rows": len(diffs) == 0,
        "key_canonical_sgr": key_sgr["rows"] == 0 and key_sgr["cells"] == 0,
    }
    if require_partial:
        structural["partial_text_retained"] = "compact-" in upstream["capture"] and "compact-" in blood["capture"]
    return {
        "passed": all(structural.values()),
        "structural": structural,
        "diffs": diffs,
        "key_canonical_sgr": key_sgr,
        "upstream_rows": upstream_rows,
        "blood_rows": blood_rows,
        "process_stats": {"upstream": upstream["stats"], "blood": blood["stats"]},
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_compaction_failure.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="compaction-failure-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        direct_upstream = run_one(sys.argv[1], "upstream", project, root, "failcompact", "compactfailure")
        direct_blood = run_one(sys.argv[2], "blood", project, root, "failcompact", "compactfailure")
        partial_upstream = run_one(sys.argv[1], "upstream", project, root, "partialfailcompact", "compactpartialfailure")
        partial_blood = run_one(sys.argv[2], "blood", project, root, "partialfailcompact", "compactpartialfailure")
    finally:
        server.shutdown()
        server.server_close()
    direct = compare_case(direct_upstream, direct_blood, "bad request: synthetic checkpoint failure", [8, 10, 29])
    partial = compare_case(partial_upstream, partial_blood, "invalid character '}' after object key", [8, 10, 12, 29], require_partial=True)
    passed = direct["passed"] and partial["passed"]
    artifact = {
        "passed": passed,
        "width": 120,
        "height": 30,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "direct_http400": direct,
        "partial_stream_malformed_sse": partial,
        "scope": "physical paired tmux proof at 120x30 with deterministic streamsetup plus direct Compact Session. Case direct_http400 returns a non-retryable OpenAI-compatible HTTP 400 JSON error before any checkpoint delta. Case partial_stream_malformed_sse streams role plus partial compact- text and then a malformed SSE JSON object. Validates retained partial checkpoint text as ordinary markdown, inline ERROR Summarization Error card text, provider-controlled details, exact WARNING Compaction failed status, no checkpoint adoption/journal entry, editor restoration, zero normalized visual row diffs, canonical cell+SGR on measured rows, and zero child processes. Random ready placeholder, root suffix, wall-clock elapsed seconds, and clock digits are normalized in plain-row comparison.",
        "known_gaps": [
            "retryable-status exhaustion, non-JSON error bodies, other HTTP statuses and malformed JSON shapes, reasoning deltas before failure, preview interactions, narrow sizes, pixel parity, and restored-session rendering of the failed summary message remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-compaction-failure-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({
        "passed": passed,
        "direct_failed": sorted(k for k, v in direct["structural"].items() if not v),
        "partial_failed": sorted(k for k, v in partial["structural"].items() if not v),
        "direct_diff_count": len(direct["diffs"]),
        "partial_diff_count": len(partial["diffs"]),
        "direct_sgr_cells": direct["key_canonical_sgr"]["cells"],
        "partial_sgr_cells": partial["key_canonical_sgr"]["cells"],
    }))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
