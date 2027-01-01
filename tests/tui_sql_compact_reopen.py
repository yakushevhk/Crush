#!/usr/bin/env python3
"""Paired physical proof for SQL-only reopening of a compacted interactive session."""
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


def normalize_wire_texts(texts):
    return [re.sub(r"/tmp/tui-sql-compact-reopen-proof-[^/\s]+/data/compaction/[0-9A-Za-z-]+/[^\s]+\.txt", "<transcript-path>", text) for text in texts]


def normalize_compaction_payload(payload):
    value = json.loads(json.dumps(payload))
    for message in value.get("messages", []):
        content = message.get("content")
        if isinstance(content, str):
            message["content"] = re.sub(r"/tmp/tui-sql-compact-reopen-proof-[^/\s]+/data/compaction/[0-9A-Za-z-]+/[^\s]+\.txt", "<transcript-path>", content)
    return value


def compaction_checkpoint_columns(data):
    db = data / "crush.db"
    if not db.exists():
        return {}
    connection = sqlite3.connect(db)
    try:
        session_row = connection.execute("SELECT summary_message_id, prev_summary_message_id, summary_cut_message_id, prev_summary_cut_message_id FROM sessions LIMIT 1").fetchone()
        summaries = [row[0] for row in connection.execute("SELECT id FROM messages WHERE is_summary_message != 0 ORDER BY created_at ASC").fetchall()]
    finally:
        connection.close()
    return {"session_row": session_row, "summaries": summaries}


def run_side(binary, side, root, out_dir):
    reset_bench_state()
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for stale in (root / "project", root / "data", root / "global"):
        shutil.rmtree(stale, ignore_errors=True)
    project = bp.make_project(root / "project", server.server_port)
    data = root / "data"
    data.mkdir()
    result = {"side": side, "checks": {}}
    session = ""
    try:
        session, _pid = bp.launch(binary, side, project, data, 100, 30, f"sqlcompact1{side}", global_data=root / f"global-{side}")
        result["checks"]["initial_ready"] = bp.wait_text(session, "NORMAL", timeout=8)[0]
        bp.type_prompt(session, "streamsetup")
        result["checks"]["setup_complete"] = bp.wait_token(session, "stream-token-setup", timeout=7)[0]
        result["checks"]["setup_idle"] = bp.wait_idle(session, timeout=5)
        time.sleep(0.3)
        bp.send(session, "/")
        time.sleep(0.15)
        for _ in range(3):
            bp.send(session, "Down")
            time.sleep(0.03)
        bp.send(session, "Enter")
        time.sleep(0.25)
        bp.send(session, "go")
        bp.send(session, "Enter")
        result["checks"]["compaction_completed"] = bp.wait_text(session, "Session Summary", timeout=10)[0]
        result["checks"]["checkpoint_visible"] = bp.wait_token(session, "compact-token", timeout=5)[0]
        result["checks"]["compaction_idle"] = bp.wait_idle(session, timeout=6)
        time.sleep(0.45)
        result["compacted_raw"] = capture_sgr(session, out_dir / f"{side}-compacted.sgr.txt")
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.25)

        if side == "blood":
            jsonl = data / "sessions"
            moved = data / "sessions-jsonl-moved-away"
            if moved.exists():
                shutil.rmtree(moved)
            if jsonl.exists():
                jsonl.rename(moved)
                result["checks"]["blood_jsonl_moved_before_reopen"] = True
            else:
                result["checks"]["blood_jsonl_moved_before_reopen"] = False
        else:
            result["checks"]["blood_jsonl_moved_before_reopen"] = True

        session, _pid = bp.launch(binary, side, project, data, 100, 30, f"sqlcompact2{side}", global_data=root / f"global-{side}", extra_args="--continue")
        result["checks"]["reopen_ready"] = bp.wait_text(session, "NORMAL", timeout=8)[0]
        result["checks"]["reopen_checkpoint_visible"] = bp.wait_token(session, "compact-token", timeout=6)[0]
        result["checks"]["reopen_summary_visible"] = bp.wait_text(session, "Session Summary", timeout=4)[0]
        time.sleep(0.35)
        result["reopen_raw"] = capture_sgr(session, out_dir / f"{side}-reopen.sgr.txt")
        result["checks"]["blood_jsonl_still_absent_at_reopen"] = not (data / "sessions").exists() if side == "blood" else True

        bp.type_prompt(session, "streamtwo")
        result["checks"]["second_turn_complete"] = bp.wait_token(session, "stream-token-two", timeout=7)[0]
        result["checks"]["second_idle"] = bp.wait_idle(session, timeout=5)
        time.sleep(1.0)
        result["final_raw"] = capture_sgr(session, out_dir / f"{side}-final.sgr.txt")

        with bp.BenchHandler.lock:
            first_compaction_count = len(bp.BenchHandler.compaction_payloads)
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
                second_compaction_ready = len(bp.BenchHandler.compaction_payloads) > first_compaction_count
            if second_compaction_ready and bp.wait_text(session, "Session Summary", timeout=0.05)[0]:
                break
            time.sleep(0.05)
        result["checks"]["second_compaction_completed"] = second_compaction_ready and bp.wait_idle(session, timeout=6)[0]
        time.sleep(1.0)
        result["second_compacted_raw"] = capture_sgr(session, out_dir / f"{side}-second-compacted.sgr.txt")
        with bp.BenchHandler.lock:
            compaction_payloads = list(bp.BenchHandler.compaction_payloads)
        result["second_compaction_payload"] = compaction_payloads[-1] if compaction_payloads else {}
        columns = compaction_checkpoint_columns(data)
        session_row = columns.get("session_row")
        summaries = columns.get("summaries", [])
        result["checkpoint_columns"] = columns
        result["checks"]["two_summary_rows"] = len(summaries) == 2
        result["checks"]["active_checkpoint_is_latest"] = bool(session_row and len(summaries) == 2 and session_row[0] == summaries[-1])
        result["checks"]["previous_checkpoint_pointer"] = bool(session_row and len(summaries) == 2 and session_row[1] == summaries[-2])
        second_texts = [content_text(message.get("content", "")) for message in result["second_compaction_payload"].get("messages", [])]
        second_joined = "\n".join(second_texts)
        result["checks"]["second_compaction_has_previous_checkpoint"] = "<previous_checkpoint>" in second_joined and "compact-token" in second_joined
        result["checks"]["second_compaction_includes_post_reopen_turn"] = "streamtwo" in second_joined and "stream-token-two" in second_joined
        result["checks"]["second_compaction_omits_first_region"] = "streamsetup" not in second_joined and "stream-token-setup" not in second_joined

        with bp.BenchHandler.lock:
            payloads = list(bp.BenchHandler.chat_payloads)
        agent_payloads = [payload for payload in payloads if payload.get("tools")]
        result["agent_request_count"] = len(agent_payloads)
        result["checks"]["two_agent_requests"] = len(agent_payloads) == 2
        if len(agent_payloads) >= 2:
            second = agent_payloads[1]
            roles = [message.get("role", "") for message in second.get("messages", [])]
            texts = [content_text(message.get("content", "")) for message in second.get("messages", [])]
            joined = "\n".join(texts)
            result["second_roles"] = roles
            result["second_texts"] = texts
            result["checks"]["second_request_has_checkpoint"] = "compact-token" in joined
            result["checks"]["second_request_omits_replaced_prompt"] = "streamsetup" not in joined
            result["checks"]["second_request_omits_replaced_answer"] = "stream-token-setup" not in joined
            result["checks"]["second_request_latest_prompt"] = bool(texts and texts[-1].strip() == "streamtwo")
        result["checks"]["run_passed"] = all(value for key, value in result["checks"].items() if key != "run_passed")
        return result
    finally:
        if session:
            subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown()
        server.server_close()


def mask_alnum_outside_sgr(text):
    parts = re.split(r"(\x1b\[[0-9;]*m)", text)
    for index, part in enumerate(parts):
        if index % 2 == 0:
            parts[index] = re.sub(r"[0-9A-Za-z]", "X", part)
    return "".join(parts)


def normalize_capture_paths(raw):
    # Transcript paths wrap across terminal rows. Mask only the nondeterministic
    # UUID/timestamp characters in place, preserving cell positions and SGR bytes.
    out = []
    continuation = False
    for line in raw.splitlines():
        if "/compaction/" in line:
            pos = line.index("/compaction/") + len("/compaction/")
            line = line[:pos] + mask_alnum_outside_sgr(line[pos:])
            continuation = True
        elif re.sub(r"\x1b\[[0-9;]*m", "", line).lstrip().startswith("compaction/"):
            pos = line.find("compaction/") + len("compaction/")
            has_txt_end = line.find(".txt", pos) >= 0
            line = line[:pos] + mask_alnum_outside_sgr(line[pos:])
            continuation = not has_txt_end
        elif continuation:
            end = line.find(".txt")
            if end >= 0:
                line = mask_alnum_outside_sgr(line[:end]) + line[end:]
                continuation = False
            else:
                line = mask_alnum_outside_sgr(line)
        out.append(line)
    return "\n".join(out)


def normalize_capture_timing_and_paths(raw):
    # Whole-second Unix timestamps legitimately differ by one second when the
    # paired runs cross different second boundaries. Mask digit characters in
    # metadata durations in place; row shape and non-timing text still compare.
    lines = []
    for line in normalize_capture_paths(raw).splitlines():
        if "synthetic-model via local in " in line:
            pos = line.index("synthetic-model via local in ") + len("synthetic-model via local in ")
            end = line.find("s", pos)
            if end > pos:
                line = line[:pos] + ("X" * (end - pos)) + line[end:]
        lines.append(line)
    return "\n".join(lines)


def compare_stage(upstream, blood, stage):
    detail = compare_sgr_lines(normalize_capture_timing_and_paths(upstream[f"{stage}_raw"]).splitlines(), normalize_capture_timing_and_paths(blood[f"{stage}_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    return detail, detail["rows"] == 0 and detail["cells"] == 0


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_sql_compact_reopen.py UPSTREAM_BIN BLOOD_BIN")
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix="tui-sql-compact-reopen-proof-"))
    out_dir = pathlib.Path("docs/ux/tui-sql-compact-reopen")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    try:
        upstream = run_side(upstream_bin, "upstream", root, out_dir)
        blood = run_side(blood_bin, "blood", root, out_dir)
        details = {}
        checks = {
            "upstream_run_passed": upstream["checks"].get("run_passed") is True,
            "blood_run_passed": blood["checks"].get("run_passed") is True,
            "second_roles_exact": upstream.get("second_roles") == blood.get("second_roles"),
            "second_texts_exact_after_fixture_parity": normalize_wire_texts(upstream.get("second_texts", [])) == normalize_wire_texts(blood.get("second_texts", [])),
            "second_compaction_payload_exact": normalize_compaction_payload(upstream.get("second_compaction_payload", {})) == normalize_compaction_payload(blood.get("second_compaction_payload", {})),
        }
        for stage in ("compacted", "reopen", "final", "second_compacted"):
            details[stage], checks[f"{stage}_cell_sgr_exact"] = compare_stage(upstream, blood, stage)
        artifact = {
            "artifact": "docs/ux/tui-sql-compact-reopen-proof-2027-01-01.json",
            "suite": "tui_sql_compact_reopen",
            "upstream_sha": UPSTREAM_SHA,
            "upstream_binary": {"path": str(upstream_bin), "sha256": sha256(upstream_bin)},
            "blood_binary": {"path": str(blood_bin), "sha256": sha256(blood_bin)},
            "fixture": "fullscreen tmux 100x30 deterministic loopback streamsetup, direct compaction, process restart --continue, streamtwo; Blood transitional JSONL directory moved away before reopen",
            "checks": checks,
            "upstream_checks": upstream["checks"],
            "blood_checks": blood["checks"],
            "second_compaction_payloads": {"upstream": normalize_compaction_payload(upstream.get("second_compaction_payload", {})), "blood": normalize_compaction_payload(blood.get("second_compaction_payload", {}))},
            "checkpoint_columns": {"upstream": upstream.get("checkpoint_columns", {}), "blood": blood.get("checkpoint_columns", {})},
            "second_roles": {"upstream": upstream.get("second_roles", []), "blood": blood.get("second_roles", [])},
            "second_texts": {"upstream": upstream.get("second_texts", []), "blood": blood.get("second_texts", [])},
            "capture_details": details,
            "notes": [
                "Cell+SGR equality is canonical terminal-cell evidence, not pixel parity. Captures normalize only same-length nondeterministic compaction UUID/timestamp characters and whole-second metadata duration digits in place; upstream and Blood use the same project/data fixture path sequentially.",
                "Scoped to direct no-cut compactions and simple text streaming, including a second post-reopen compaction with previous-checkpoint replay and active/previous SQL pointer checks. Preview persistence, restore, memory ledger decay, cut-tail variants, rich tool transcripts, and broader checkpoint schema/cost semantics remain separate gaps.",
            ],
        }
        artifact["passed_check_count"] = sum(1 for value in checks.values() if value is True)
        artifact["check_count"] = len(checks)
        artifact["passed"] = artifact["passed_check_count"] == artifact["check_count"]
        out = pathlib.Path("docs/ux/tui-sql-compact-reopen-proof-2027-01-01.json")
        out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"artifact": artifact["artifact"], "checks": checks, "passed": artifact["passed"]}, indent=2, sort_keys=True))
        return 0 if artifact["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
