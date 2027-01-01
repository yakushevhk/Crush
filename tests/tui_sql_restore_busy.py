#!/usr/bin/env python3
"""Paired physical proof that busy sessions reject checkpoint restore."""
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import re
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import capture_sgr
from cell_sgr_compare import compare_sgr_lines
from tui_sql_reopen import reset_bench_state, UPSTREAM_SHA
from tui_sql_compact_reopen import normalize_capture_timing_and_paths
from tui_sql_restore_checkpoint import direct_compact, sql_snapshot

WARNING = "Agent is busy, please wait before restoring the checkpoint..."


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def checkpoint_shape(snapshot):
    return {key: snapshot.get(key) for key in ("active_index", "cut", "previous_index", "previous_cut", "summary_count")}


def mask_hex_outside_sgr(text, minimum=2):
    parts = re.split(r"(\x1b\[[0-9;]*m)", text)
    for index in range(0, len(parts), 2):
        parts[index] = re.sub(r"[0-9a-f]{%d,}" % minimum, lambda match: "x" * len(match.group(0)), parts[index])
    return "".join(parts)


def normalize_busy_capture(raw):
    raw = normalize_capture_timing_and_paths(raw)
    raw = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<uuid>", raw)
    # Narrow transcript paths can wrap before or inside the literal
    # /compaction/ component, so the path-aware masker may never see its
    # trigger. Mask lowercase hexadecimal runs in place as a second pass;
    # positions remain comparable because the paired side directories are
    # deliberately the same length.
    raw = mask_hex_outside_sgr(raw)
    return re.sub(r"Running \d+s", "Running <seconds>", raw)


def invoke_restore(session):
    bp.send(session, "/")
    time.sleep(0.18)
    bp.send(session, "rst")
    time.sleep(0.14)
    bp.send(session, "Enter")
    time.sleep(0.55)


def run_side(binary, side, project, root, out_dir):
    data = root / ("data-upstream" if side == "upstream" else "data-bloodxxx")
    data.mkdir()
    result = {"checks": {}}
    session = ""
    try:
        session, _pid = bp.launch(binary, side, project, data, 100, 30, f"restorebusy{side}", global_data=root / ("global-upstream" if side == "upstream" else "global-bloodxxx"))
        result["checks"]["ready"] = bp.wait_text(session, "NORMAL", timeout=8)[0]
        bp.type_prompt(session, "streamsetup")
        result["checks"]["setup_complete"] = bp.wait_token(session, "stream-token-setup", timeout=7)[0]
        result["checks"]["setup_idle"] = bp.wait_idle(session, timeout=5)
        result["checks"]["compaction"] = direct_compact(session, 1)
        before = sql_snapshot(data)

        bp.type_prompt(session, "toolcancelbusy")
        result["checks"]["busy_tool_started"] = bp.wait_text(session, "benchmark cancellable bash", timeout=5)[0]
        time.sleep(0.35)
        invoke_restore(session)
        during = sql_snapshot(data)
        result["busy_raw"] = capture_sgr(session, out_dir / f"{side}-busy-restore.sgr.txt")
        plain = bp.capture(session)
        result["checks"]["warning_visible"] = WARNING in plain
        result["checks"]["dialog_stays_open"] = "Restore Checkpoint" in plain
        result["checks"]["checkpoint_unchanged"] = checkpoint_shape(during) == checkpoint_shape(before)
        result["checks"]["busy_turn_continues"] = "Bash" in plain and "Running" in plain

        bp.send(session, "Escape")
        time.sleep(0.2)
        result["checks"]["turn_finishes"] = bp.wait_token(session, "cancel-final-busy", timeout=7)[0]
        result["checks"]["turn_idle"] = bp.wait_idle(session, timeout=5)
        after = sql_snapshot(data)
        result["checks"]["checkpoint_survives_turn"] = checkpoint_shape(after) == checkpoint_shape(before)
        result["checks"]["run_passed"] = all(value for key, value in result["checks"].items() if key != "run_passed")
        result["before_sql"] = before
        result["during_sql"] = during
        result["after_sql"] = after
        return result
    finally:
        if session:
            subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_sql_restore_busy.py UPSTREAM_BIN BLOOD_BIN")
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix="tui-sql-restore-busy-proof-"))
    out_dir = pathlib.Path("docs/ux/tui-sql-restore-busy")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    reset_bench_state()
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = bp.make_project(root / "project", server.server_port)
        upstream = run_side(upstream_bin, "upstream", project, root, out_dir)
        reset_bench_state()
        blood = run_side(blood_bin, "blood", project, root, out_dir)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
        shutil.rmtree(root, ignore_errors=True)

    detail = compare_sgr_lines(
        normalize_busy_capture(upstream["busy_raw"]).splitlines(),
        normalize_busy_capture(blood["busy_raw"]).splitlines(),
        canonical=True,
        normalize_placeholders=True,
    )
    comparisons = {
        "upstream_run_passed": upstream["checks"]["run_passed"],
        "blood_run_passed": blood["checks"]["run_passed"],
        "busy_cell_sgr_exact": detail["rows"] == 0 and detail["cells"] == 0,
        "busy_sql_shape_exact": checkpoint_shape(upstream["before_sql"]) == checkpoint_shape(blood["before_sql"]) and checkpoint_shape(upstream["during_sql"]) == checkpoint_shape(blood["during_sql"]) and checkpoint_shape(upstream["after_sql"]) == checkpoint_shape(blood["after_sql"]),
    }
    artifact = {
        "date": "2027-01-01",
        "purpose": "Prove busy-session checkpoint restore rejection against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 100x30 with the deterministic local mock provider. Each side compacts once, starts a safe sleep bash turn, types the non-contiguous rst palette filter, invokes the underlined Restore Checkpoint row while the session is busy, and compares warning/dialog terminal cells plus SQLite checkpoint state before/during/after.",
        "scope_limitations": ["Covers foreground bash-turn busyness after one direct no-cut compaction. It does not cover queued turns, compaction-in-progress busyness, hidden sessions, permission waits, cancellation, cut-tail checkpoints, memory ledgers, Unicode fuzzy matching, narrow widths, themes, or pixel parity."],
        "upstream_sha256": sha256(upstream_bin),
        "blood_sha256": sha256(blood_bin),
        "cell_sgr_detail": detail,
        "upstream": upstream,
        "blood": blood,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    pathlib.Path("docs/ux/tui-sql-restore-busy-proof-2027-01-01.json").write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"artifact": "docs/ux/tui-sql-restore-busy-proof-2027-01-01.json", "cell_detail": detail, "checks": comparisons, "passed": artifact["passed"]}, indent=2, sort_keys=True))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
