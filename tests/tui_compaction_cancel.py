#!/usr/bin/env python3
"""Paired physical proof for cancellation of a streaming compaction checkpoint."""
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


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def normalize_capture(text):
    lines = []
    for line in text.splitlines():
        line = re.sub(r"\d\d:\d\d", "TIME", line)
        line = re.sub(r"^(\s+)\S{8}/project", r"\1<root>/project", line)
        for value in ("Ready!", "Ready...", "Ready?", "Ready for instructions", "Brrrrr..."):
            line = line.replace("> " + value, "> READY")
        lines.append(line)
    while len(lines) < 30:
        lines.append("")
    return lines[:30]


def run_one(binary, side, project, root):
    data = root / f"data-compact-cancel-{side}"
    data.mkdir()
    session, pid = bp.launch(binary, side, project, data, 120, 30, f"compactcancel{side}", global_data=root / f"global-compact-cancel-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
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
        bp.send(session, "slowcompact")
        bp.send(session, "Enter")
        time.sleep(2.0)
        bp.send(session, "Escape")
        time.sleep(0.15)
        bp.send(session, "Escape")
        time.sleep(1.0)
        capture = bp.capture(session)
        stats = bp.proc_stats(pid) if pid else None
        checkpoint_in_journal = False
        for journal in data.glob("sessions/*/messages.jsonl"):
            checkpoint_in_journal = checkpoint_in_journal or "crush_compaction" in journal.read_text()
        return {"capture": capture, "stats": stats, "checkpoint_in_journal": checkpoint_in_journal}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_compaction_cancel.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="compaction-cancel-proof-"))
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
    upstream_rows = normalize_capture(upstream["capture"])
    blood_rows = normalize_capture(blood["capture"])
    diffs = [{"row": index + 1, "upstream": upstream_rows[index], "blood": blood_rows[index]} for index in range(30) if upstream_rows[index] != blood_rows[index]]
    transcript_cancel = re.compile(r"(?m)^\s+Canceled\s*$")
    structural = {
        "upstream_warning": "WARNING  Compaction canceled" in upstream["capture"],
        "blood_warning": "WARNING  Compaction canceled" in blood["capture"],
        "upstream_streaming_card_removed": "Summarizing…" not in upstream["capture"] and "compact-tok" not in upstream["capture"],
        "blood_streaming_card_removed": "Summarizing…" not in blood["capture"] and "compact-tok" not in blood["capture"],
        "upstream_no_transcript_cancel_row": not transcript_cancel.search(upstream["capture"]),
        "blood_no_transcript_cancel_row": not transcript_cancel.search(blood["capture"]),
        "upstream_no_checkpoint_card": "Session Summary" not in upstream["capture"] and "Replaced " not in upstream["capture"],
        "blood_no_checkpoint_card": "Session Summary" not in blood["capture"] and "Replaced " not in blood["capture"],
        "blood_no_checkpoint_journal": not blood["checkpoint_in_journal"],
        "upstream_no_child_processes": upstream["stats"] is not None and upstream["stats"].get("children") == 0,
        "blood_no_child_processes": blood["stats"] is not None and blood["stats"].get("children") == 0,
        "visual_rows": len(diffs) == 0,
    }
    passed = all(structural.values())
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
        "process_stats": {"upstream": upstream["stats"], "blood": blood["stats"]},
        "scope": "physical paired tmux proof at 120x30: deterministic streamsetup turn, direct Compact Session command, delayed chunked slowcompact checkpoint, double-Escape cancellation during streamed checkpoint text, capture one second after cancellation. Validates removal of the open streaming card without retaining partial checkpoint text, no transcript Canceled row, exact WARNING Compaction canceled status, no adopted checkpoint, editor restoration, and zero child processes. Random ready placeholder, root suffix, and clock digits are normalized.",
        "known_gaps": [
            "immediate sub-second closing animation timing, cancellation before the first delta, preview-mode cancellation/redo interactions, exact provider socket close timing, warning dismissal lifecycle, narrow sizes, SGR/pixel parity, and restored-session rendering after cancellation remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-compaction-cancel-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "visual_rows_match": not diffs, "structural_failed": sorted(k for k, v in structural.items() if not v), "diff_count": len(diffs)}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
