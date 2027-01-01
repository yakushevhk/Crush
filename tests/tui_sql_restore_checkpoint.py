#!/usr/bin/env python3
"""Paired physical proof for SQL-backed repeated checkpoint restore."""
import hashlib
import json
import pathlib
import shutil
import sqlite3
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
from tui_sql_reopen import reset_bench_state, content_text, UPSTREAM_SHA, sha256
from tui_sql_compact_reopen import normalize_capture_timing_and_paths, normalize_compaction_payload

UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"


def direct_compact(session, expected_count):
    bp.send(session, "/")
    time.sleep(0.15)
    for _ in range(3):
        bp.send(session, "Down")
        time.sleep(0.03)
    bp.send(session, "Enter")
    time.sleep(0.25)
    bp.send(session, "go")
    bp.send(session, "Enter")
    deadline = time.perf_counter() + 10.0
    while time.perf_counter() < deadline:
        with bp.BenchHandler.lock:
            ready = len(bp.BenchHandler.compaction_payloads) >= expected_count
        if ready:
            break
        time.sleep(0.04)
    return ready and bp.wait_idle(session, timeout=6)[0]


def restore_once(session):
    bp.send(session, "/")
    time.sleep(0.18)
    bp.send(session, "undo")
    time.sleep(0.12)
    bp.send(session, "Enter")
    time.sleep(0.9)


def sql_snapshot(data):
    db = data / "crush.db"
    if not db.exists():
        return {}
    connection = sqlite3.connect(db)
    try:
        session_row = connection.execute(
            "SELECT summary_message_id, summary_cut_message_id, prev_summary_message_id, prev_summary_cut_message_id, prompt_tokens, completion_tokens, message_count FROM sessions LIMIT 1"
        ).fetchone()
        summaries = [row[0] for row in connection.execute("SELECT id FROM messages WHERE is_summary_message != 0 ORDER BY created_at ASC").fetchall()]
        message_count = connection.execute("SELECT count(*) FROM messages").fetchone()[0]
    finally:
        connection.close()
    if not session_row:
        return {}
    def summary_index(value):
        if not value:
            return None
        return summaries.index(value) if value in summaries else "dangling"
    return {
        "active_index": summary_index(session_row[0]),
        "cut": session_row[1],
        "previous_index": summary_index(session_row[2]),
        "previous_cut": session_row[3],
        "prompt_tokens": session_row[4],
        "completion_tokens": session_row[5],
        "session_message_count": session_row[6],
        "actual_message_count": message_count,
        "summary_count": len(summaries),
    }


def normalize_payload_deep(value):
    if isinstance(value, dict):
        return {key: normalize_payload_deep(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_payload_deep(item) for item in value]
    if isinstance(value, str):
        value = re.sub(r"/tmp/tui-sql-restore-proof-[^/\s]+/data/compaction/[0-9A-Za-z-]+/[^\s]+\.txt", "<transcript-path>", value)
        return re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<uuid>", value)
    return value


def agent_payloads():
    with bp.BenchHandler.lock:
        return [payload for payload in bp.BenchHandler.chat_payloads if payload.get("tools")]


def run_side(binary, side, root, out_dir):
    reset_bench_state()
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for stale in (root / "project", root / "data", root / f"global-{side}"):
        shutil.rmtree(stale, ignore_errors=True)
    project = bp.make_project(root / "project", server.server_port)
    data = root / "data"
    data.mkdir()
    result = {"side": side, "checks": {}}
    session = ""
    try:
        session, _pid = bp.launch(binary, side, project, data, 100, 30, f"sqlrestore{side}", global_data=root / f"global-{side}")
        result["checks"]["ready"] = bp.wait_text(session, "NORMAL", timeout=8)[0]
        bp.type_prompt(session, "streamsetup")
        result["checks"]["setup_complete"] = bp.wait_token(session, "stream-token-setup", timeout=7)[0]
        result["checks"]["setup_idle"] = bp.wait_idle(session, timeout=5)
        result["checks"]["first_compaction"] = direct_compact(session, 1)
        bp.type_prompt(session, "streammiddle")
        result["checks"]["middle_complete"] = bp.wait_token(session, "stream-token-middle", timeout=7)[0]
        result["checks"]["middle_idle"] = bp.wait_idle(session, timeout=5)
        result["checks"]["second_compaction"] = direct_compact(session, 2)
        time.sleep(0.5)
        result["before_restore_sql"] = sql_snapshot(data)

        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.25)
        if side == "blood":
            jsonl = data / "sessions"
            moved = data / "sessions-jsonl-moved-before-restore"
            if moved.exists():
                shutil.rmtree(moved)
            if jsonl.exists():
                jsonl.rename(moved)
                result["checks"]["blood_jsonl_moved_before_compacted_reopen"] = True
            else:
                result["checks"]["blood_jsonl_moved_before_compacted_reopen"] = False
        else:
            result["checks"]["blood_jsonl_moved_before_compacted_reopen"] = True
        session, _pid = bp.launch(binary, side, project, data, 100, 30, f"sqlrestorec{side}", global_data=root / f"global-{side}", extra_args="--continue")
        result["checks"]["compacted_reopen_ready"] = bp.wait_text(session, "NORMAL", timeout=8)[0]
        result["checks"]["compacted_reopen_checkpoint_visible"] = bp.wait_token(session, "compact-token", timeout=6)[0]
        time.sleep(0.35)
        result["compacted_restart_raw"] = capture_sgr(session, out_dir / f"{side}-compacted-restart.sgr.txt")
        result["checks"]["blood_jsonl_absent_at_compacted_reopen"] = not (data / "sessions").exists() if side == "blood" else True

        restore_once(session)
        result["after_first_restore_sql"] = sql_snapshot(data)
        result["checks"]["first_restore_deletes_second_checkpoint"] = result["after_first_restore_sql"].get("summary_count") == 1
        result["checks"]["first_restore_previous_active"] = result["after_first_restore_sql"].get("active_index") == 0
        result["checks"]["first_restore_previous_pointer_clear"] = result["after_first_restore_sql"].get("previous_index") is None
        result["checks"]["first_restore_completion_zero"] = result["after_first_restore_sql"].get("completion_tokens") == 0
        time.sleep(0.3)
        result["first_restore_raw"] = capture_sgr(session, out_dir / f"{side}-first-restore.sgr.txt")

        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.25)
        if side == "blood":
            jsonl = data / "sessions"
            moved = data / "sessions-jsonl-moved-after-first-restore"
            if moved.exists():
                shutil.rmtree(moved)
            if jsonl.exists():
                jsonl.rename(moved)
                result["checks"]["blood_jsonl_moved_before_restore_reopen"] = True
            else:
                result["checks"]["blood_jsonl_moved_before_restore_reopen"] = False
        else:
            result["checks"]["blood_jsonl_moved_before_restore_reopen"] = True
        session, _pid = bp.launch(binary, side, project, data, 100, 30, f"sqlrestorer{side}", global_data=root / f"global-{side}", extra_args="--continue")
        result["checks"]["restore_reopen_ready"] = bp.wait_text(session, "NORMAL", timeout=8)[0]
        result["checks"]["restore_reopen_checkpoint_visible"] = bp.wait_token(session, "compact-token", timeout=6)[0]
        result["checks"]["restore_reopen_first_region_hidden"] = "stream-token-setup" not in bp.capture(session)
        time.sleep(0.35)
        result["restart_restore_raw"] = capture_sgr(session, out_dir / f"{side}-restart-restore.sgr.txt")
        result["checks"]["blood_jsonl_absent_at_restore_reopen"] = not (data / "sessions").exists() if side == "blood" else True

        before_payloads = len(agent_payloads())
        bp.type_prompt(session, "streamafter")
        result["checks"]["after_complete"] = bp.wait_token(session, "stream-token-after", timeout=7)[0]
        result["checks"]["after_idle"] = bp.wait_idle(session, timeout=5)
        payloads = agent_payloads()
        result["checks"]["after_request_recorded"] = len(payloads) == before_payloads + 1
        result["after_payload"] = payloads[-1] if payloads else {}
        joined = "\n".join(content_text(message.get("content", "")) for message in result["after_payload"].get("messages", []))
        result["checks"]["after_has_restored_checkpoint"] = "compact-token" in joined
        result["checks"]["after_keeps_middle_turn"] = "streammiddle" in joined and "stream-token-middle" in joined
        result["checks"]["after_omits_first_raw_region"] = "streamsetup" not in joined and "stream-token-setup" not in joined

        restore_once(session)
        result["after_second_restore_sql"] = sql_snapshot(data)
        result["checks"]["second_restore_deletes_first_checkpoint"] = result["after_second_restore_sql"].get("summary_count") == 0
        result["checks"]["second_restore_active_clear"] = result["after_second_restore_sql"].get("active_index") is None
        result["checks"]["second_restore_completion_zero"] = result["after_second_restore_sql"].get("completion_tokens") == 0
        time.sleep(0.3)
        result["second_restore_raw"] = capture_sgr(session, out_dir / f"{side}-second-restore.sgr.txt")

        before_payloads = len(agent_payloads())
        bp.type_prompt(session, "streamfinal")
        result["checks"]["final_complete"] = bp.wait_token(session, "stream-token-final", timeout=7)[0]
        result["checks"]["final_idle"] = bp.wait_idle(session, timeout=5)
        payloads = agent_payloads()
        result["checks"]["final_request_recorded"] = len(payloads) == before_payloads + 1
        result["final_payload"] = payloads[-1] if payloads else {}
        joined = "\n".join(content_text(message.get("content", "")) for message in result["final_payload"].get("messages", []))
        result["checks"]["final_restores_raw_first_region"] = "streamsetup" in joined and "stream-token-setup" in joined
        result["checks"]["final_keeps_middle_turn"] = "streammiddle" in joined and "stream-token-middle" in joined
        result["checks"]["final_omits_checkpoint"] = "compact-token" not in joined
        result["checks"]["sql_message_counts_consistent"] = result["after_second_restore_sql"].get("session_message_count") == result["after_second_restore_sql"].get("actual_message_count")
        result["checks"]["run_passed"] = all(value for key, value in result["checks"].items() if key != "run_passed")
        return result
    finally:
        if session:
            subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown()
        server.server_close()


def compare_stage(upstream, blood, stage):
    detail = compare_sgr_lines(
        normalize_capture_timing_and_paths(upstream[f"{stage}_raw"]).splitlines(),
        normalize_capture_timing_and_paths(blood[f"{stage}_raw"]).splitlines(),
        canonical=True,
        normalize_placeholders=True,
    )
    return detail, detail["rows"] == 0 and detail["cells"] == 0


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_sql_restore_checkpoint.py UPSTREAM_BIN BLOOD_BIN")
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix="tui-sql-restore-proof-"))
    out_dir = pathlib.Path("docs/ux/tui-sql-restore-checkpoint")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    try:
        upstream = run_side(upstream_bin, "upstream", root, out_dir)
        blood = run_side(blood_bin, "blood", root, out_dir)
        details = {}
        checks = {
            "upstream_run_passed": upstream["checks"].get("run_passed") is True,
            "blood_run_passed": blood["checks"].get("run_passed") is True,
            "before_restore_sql_shape_exact": upstream.get("before_restore_sql") == blood.get("before_restore_sql"),
            "first_restore_sql_shape_exact": upstream.get("after_first_restore_sql") == blood.get("after_first_restore_sql"),
            "second_restore_sql_shape_exact": upstream.get("after_second_restore_sql") == blood.get("after_second_restore_sql"),
            "after_payload_exact": normalize_payload_deep(upstream.get("after_payload", {})) == normalize_payload_deep(blood.get("after_payload", {})),
            "final_payload_exact": normalize_payload_deep(upstream.get("final_payload", {})) == normalize_payload_deep(blood.get("final_payload", {})),
        }
        for stage in ("compacted_restart", "first_restore", "restart_restore", "second_restore"):
            details[stage], checks[f"{stage}_cell_sgr_exact"] = compare_stage(upstream, blood, stage)
        artifact = {
            "artifact": "docs/ux/tui-sql-restore-checkpoint-proof-2027-01-01.json",
            "suite": "tui_sql_restore_checkpoint",
            "upstream_sha": UPSTREAM_SHA,
            "upstream_binary": {"path": str(upstream_bin), "sha256": sha256(upstream_bin)},
            "blood_binary": {"path": str(blood_bin), "sha256": sha256(blood_bin)},
            "fixture": "fullscreen tmux 100x30 deterministic loopback streamsetup, direct compact, streammiddle, direct compact, two Restore Checkpoint palette actions, SQL-only process reopens before and after restore, streamafter/streamfinal provider-wire inspection",
            "checks": checks,
            "upstream_checks": upstream["checks"],
            "blood_checks": blood["checks"],
            "sql_snapshots": {
                "upstream": {key: upstream.get(key, {}) for key in ("before_restore_sql", "after_first_restore_sql", "after_second_restore_sql")},
                "blood": {key: blood.get(key, {}) for key in ("before_restore_sql", "after_first_restore_sql", "after_second_restore_sql")},
            },
            "after_payloads": {"upstream": normalize_payload_deep(upstream.get("after_payload", {})), "blood": normalize_payload_deep(blood.get("after_payload", {}))},
            "final_payloads": {"upstream": normalize_payload_deep(upstream.get("final_payload", {})), "blood": normalize_payload_deep(blood.get("final_payload", {}))},
            "capture_details": details,
            "notes": [
                "Cell+SGR equality is canonical terminal-cell evidence, not pixel parity. The comparator preserves tmux capture-pane SGR pen state across rows before canonicalizing visually insignificant blank-cell attributes. Captures normalize only same-length nondeterministic compaction UUID/timestamp characters and whole-second metadata duration digits in place; upstream and Blood use the same project/data fixture path sequentially.",
                "Scoped to direct no-cut compactions over simple text turns. Cut-tail restore, memory-ledger undo decay, dangling cut rows, event publication, rich tool transcripts and preview lifecycle remain separate gaps; busy-session rejection is covered by tests/tui_sql_restore_busy.py, and process restart after the first restore is covered SQL-only.",
            ],
        }
        artifact["passed_check_count"] = sum(1 for value in checks.values() if value is True)
        artifact["check_count"] = len(checks)
        artifact["passed"] = artifact["passed_check_count"] == artifact["check_count"]
        out = pathlib.Path("docs/ux/tui-sql-restore-checkpoint-proof-2027-01-01.json")
        out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"artifact": artifact["artifact"], "checks": checks, "passed": artifact["passed"]}, indent=2, sort_keys=True))
        return 0 if artifact["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
