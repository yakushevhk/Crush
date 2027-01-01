#!/usr/bin/env python3
"""Paired wire proof for upstream tail cut planning and post-checkpoint ordering."""
import hashlib
import json
import os
import pathlib
import re
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import capture_sgr
from cell_sgr_compare import compare_sgr_lines
from tui_sql_compact_reopen import normalize_capture_timing_and_paths

TURNS = 4
FILL_CHARS = 22_000


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def send_literal(session, text):
    # tmux rejects one very large send-keys argument. Chunked literal input is
    # still deterministic and exercises the same editor path on both binaries.
    for at in range(0, len(text), 1000):
        subprocess.run(["tmux", "send-keys", "-t", session, "-l", text[at:at + 1000]], check=True)
        time.sleep(0.004)


def wait_agent_count(target, timeout=10):
    start = time.perf_counter()
    while time.perf_counter() - start < timeout:
        if bp.BenchHandler.agent_count >= target:
            return True
        time.sleep(0.03)
    return False


def conversation_wire_view(payload):
    messages = list(payload.get("messages", []))
    if messages and messages[0].get("role") == "system":
        messages = messages[1:]
    if messages and messages[0].get("role") == "user" and "todo list is currently empty" in str(messages[0].get("content", "")):
        messages = messages[1:]
    return messages


def normalize_value(value):
    if isinstance(value, dict):
        return {key: normalize_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_value(item) for item in value]
    if isinstance(value, str):
        return re.sub(
            r"/tmp/compaction-cut-[^/\s]+/data-(?:upstream|bloodxxx)/compaction/[0-9A-Za-z-]+/[^\s]+\.txt",
            "<transcript-path>",
            value,
        )
    return value


def wait_checkpoint_ready(session, timeout=10):
    start = time.perf_counter()
    while time.perf_counter() - start < timeout:
        text = bp.capture(session)
        if "Session Summary" in text and "Keep this checkpoint?" not in text and "Hang on" not in text:
            return True
        time.sleep(0.05)
    return False


def launch_continue(binary, side, project, data, width, height, unique, global_data):
    session = f"bench-{side}-{unique}-{os.getpid()}"
    pidfile = pathlib.Path(f"/tmp/{session}.pid")
    try:
        pidfile.unlink()
    except FileNotFoundError:
        pass
    if side == "upstream":
        env = "TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost"
    else:
        env = "TERM=xterm-256color CRUSH_TUI=1"
    env += f" CRUSH_GLOBAL_DATA={shlex.quote(str(global_data))}"
    args = f"{shlex.quote(str(binary))} --continue --cwd {shlex.quote(str(project))} --data-dir {shlex.quote(str(data))}"
    if side == "blood":
        args += " --normal interactive"
    command = f"cd {shlex.quote(str(project))} && echo $$ > {shlex.quote(str(pidfile))} && exec env {env} {args}"
    result = subprocess.run(["tmux", "new-session", "-d", "-s", session, "-x", str(width), "-y", str(height), command], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr)
    pid = None
    deadline = time.time() + 2
    while time.time() < deadline:
        try:
            pid = int(pidfile.read_text().strip())
            break
        except (FileNotFoundError, ValueError):
            time.sleep(0.01)
    return session, pid


def usage_snapshot(side, data):
    if side == "upstream":
        db = data / "crush.db"
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            row = con.execute("select prompt_tokens, completion_tokens, summary_message_id, summary_cut_message_id from sessions where parent_session_id is null order by updated_at desc limit 1").fetchone()
        finally:
            con.close()
        return {"prompt_tokens": row[0], "completion_tokens": row[1], "summary_message_id": row[2], "summary_cut_message_id": row[3]} if row else {}
    files = sorted((data / "sessions").glob("*/session.json"))
    if not files:
        return {}
    value = json.loads(files[-1].read_text())
    return {
        "prompt_tokens": value.get("prompt_tokens"),
        "completion_tokens": value.get("completion_tokens"),
        "estimated_usage": value.get("estimated_usage"),
    }


def sql_checkpoint_shape(data):
    db = data / "crush.db"
    if not db.exists():
        return {}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        row = con.execute("select prompt_tokens, completion_tokens, summary_message_id, summary_cut_message_id, prev_summary_message_id, prev_summary_cut_message_id, message_count from sessions where parent_session_id is null order by updated_at desc limit 1").fetchone()
        counts = con.execute("select count(*), sum(case when is_summary_message != 0 then 1 else 0 end) from messages").fetchone()
    finally:
        con.close()
    if not row:
        return {}
    return {
        "prompt_tokens": row[0],
        "completion_tokens": row[1],
        "has_active": bool(row[2]),
        "has_cut": bool(row[3]),
        "has_previous": bool(row[4]),
        "has_previous_cut": bool(row[5]),
        "session_message_count": row[6],
        "actual_message_count": counts[0],
        "summary_count": counts[1] or 0,
    }


def blood_checkpoint_metadata(data):
    for journal in sorted((data / "sessions").glob("*/messages.jsonl")):
        for line in journal.read_text().splitlines():
            row = json.loads(line)
            raw = row.get("metadata_json", "")
            if "crush_compaction_checkpoint" not in raw:
                continue
            metadata = json.loads(raw)
            if metadata.get("crush_compaction_checkpoint"):
                return metadata
    return {}


def seed_cli_turns(binary, side, project, data):
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    outputs = []
    for turn in range(TURNS):
        filler = chr(ord("a") + turn) * FILL_CHARS
        command = [str(binary), "--cwd", str(project), "--data-dir", str(data), "run", "-q"]
        if turn:
            command.append("--continue")
        command.append("cutfill" + filler)
        result = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=30)
        outputs.append({"turn": turn, "returncode": result.returncode, "stdout_tail": result.stdout[-300:], "stderr_tail": result.stderr[-500:]})
        if result.returncode != 0 or "cutfill-response" not in result.stdout:
            raise RuntimeError(f"{side}: CLI seed turn {turn} failed: {outputs[-1]}")
    return outputs


def run_one(binary, side, project, root):
    data = root / ("data-upstream" if side == "upstream" else "data-bloodxxx")
    data.mkdir()
    cli_outputs = seed_cli_turns(binary, side, project, data)
    before_compactions = len(bp.BenchHandler.compaction_payloads)
    before_chats = len(bp.BenchHandler.chat_payloads)
    before_agents = bp.BenchHandler.agent_count
    global_data = root / f"global-{side}"
    global_data.mkdir(parents=True, exist_ok=True)
    session, pid = launch_continue(binary, side, project, data, 120, 30, f"compactcut{side}", global_data)
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        agents = before_agents
        bp.send(session, "/")
        time.sleep(0.15)
        for _ in range(3):
            bp.send(session, "Down")
            time.sleep(0.03)
        bp.send(session, "Enter")
        deadline = time.perf_counter() + 5
        while time.perf_counter() < deadline:
            dialog = bp.capture(session)
            if "Compact Session" in dialog and "Instructions" in dialog:
                break
            time.sleep(0.05)
        else:
            raise RuntimeError(f"{side}: compaction instructions dialog did not open")
        bp.send(session, "slowcompact")
        bp.send(session, "Enter")
        bp.wait_text(session, "Session Summary", timeout=15)
        wait_checkpoint_ready(session, timeout=8)
        time.sleep(0.25)
        usage_after_compact = usage_snapshot(side, data)
        checkpoint_metadata = blood_checkpoint_metadata(data) if side == "blood" else {}
        compact_capture = bp.capture(session)
        compactions = bp.BenchHandler.compaction_payloads[before_compactions:]
        agents = bp.BenchHandler.agent_count + 1
        bp.type_prompt(session, "cutfillafter")
        if not wait_agent_count(agents, timeout=10):
            raise RuntimeError(f"{side}: post-compaction turn did not finish")
        bp.wait_text(session, "cutfill-response", timeout=4)
        # The mock provider's terminal event is observed before both
        # implementations necessarily commit asynchronous usage accounting.
        # Completion rows are part of the finished-turn state, so wait for the
        # SQL write rather than racing a fixed sleep.
        deadline = time.time() + 2.0
        while time.time() < deadline:
            if (sql_checkpoint_shape(data).get("completion_tokens") or 0) > 0:
                break
            time.sleep(0.02)
        if (sql_checkpoint_shape(data).get("completion_tokens") or 0) == 0:
            raise RuntimeError(f"{side}: post-compaction usage was not committed")
        time.sleep(0.05)
        chats = bp.BenchHandler.chat_payloads[before_chats:]
        normal_after = chats[-1] if chats else {}

        before_restore_sql = sql_checkpoint_shape(data)
        capture_dir = pathlib.Path("docs/ux/tui-compaction-cut")
        capture_dir.mkdir(parents=True, exist_ok=True)
        bp.send(session, "/")
        time.sleep(0.15)
        bp.send(session, "restore")
        time.sleep(0.15)
        bp.send(session, "Enter")
        time.sleep(0.8)
        after_restore_sql = sql_checkpoint_shape(data)
        restore_raw = capture_sgr(session, capture_dir / f"{side}-restore.sgr.txt")

        final_agents = bp.BenchHandler.agent_count + 1
        bp.type_prompt(session, "cutfinal")
        if not wait_agent_count(final_agents, timeout=10):
            raise RuntimeError(f"{side}: post-restore turn did not finish")
        bp.wait_text(session, "cutfill-response", timeout=4)
        time.sleep(0.25)
        final_raw = capture_sgr(session, capture_dir / f"{side}-final.sgr.txt")
        final_payload = bp.BenchHandler.chat_payloads[-1] if bp.BenchHandler.chat_payloads else {}
        transcript_root = data / "compaction"
        transcript_files = sorted(transcript_root.glob("*/*.txt")) if transcript_root.exists() else []
        return {
            "compaction_payload": compactions[-1] if compactions else {},
            "compaction_count": len(compactions),
            "after_payload": normal_after,
            "final_payload": final_payload,
            "before_restore_sql": before_restore_sql,
            "after_restore_sql": after_restore_sql,
            "restore_raw": restore_raw,
            "final_raw": final_raw,
            "compact_capture": compact_capture,
            "transcript_file_sizes": sorted(path.stat().st_size for path in transcript_files),
            "usage_after_compact": usage_after_compact,
            "checkpoint_metadata": checkpoint_metadata,
            "stats": bp.proc_stats(pid) if pid else None,
            "cli_outputs": cli_outputs,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_compaction_cut.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="compaction-cut-"))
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
    up_compact = normalize_value(upstream["compaction_payload"])
    blood_compact = normalize_value(blood["compaction_payload"])
    up_after = normalize_value(upstream["after_payload"])
    blood_after = normalize_value(blood["after_payload"])
    up_final = normalize_value(upstream["final_payload"])
    blood_final = normalize_value(blood["final_payload"])
    restore_detail = compare_sgr_lines(normalize_capture_timing_and_paths(upstream["restore_raw"]).splitlines(), normalize_capture_timing_and_paths(blood["restore_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    final_detail = compare_sgr_lines(normalize_capture_timing_and_paths(upstream["final_raw"]).splitlines(), normalize_capture_timing_and_paths(blood["final_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    up_after_conversation = normalize_value(conversation_wire_view(upstream["after_payload"]))
    blood_after_conversation = normalize_value(conversation_wire_view(blood["after_payload"]))
    compact_roles = [message.get("role") for message in blood_compact.get("messages", [])]
    after_roles = [message.get("role") for message in blood_after.get("messages", [])]
    full_uncut_count = 1 + TURNS * 2 + 1
    region_count = max(0, len(blood_compact.get("messages", [])) - 2)
    replaced_match = re.search(r"Replaced (\d+) earlier messages", blood["compact_capture"])
    upstream_replaced_match = re.search(r"Replaced (\d+) earlier messages", upstream["compact_capture"])
    after_json = json.dumps(blood_after)
    structural = {
        "one_compaction_payload_each": upstream["compaction_count"] == 1 and blood["compaction_count"] == 1,
        "compaction_payloads_equal_after_path_normalization": up_compact == blood_compact,
        "post_compaction_payloads_equal_after_path_normalization": up_after == blood_after,
        "post_compaction_conversation_wire_equal": up_after_conversation == blood_after_conversation,
        "before_restore_sql_shape_exact": upstream["before_restore_sql"] == blood["before_restore_sql"] and upstream["before_restore_sql"].get("has_active") and upstream["before_restore_sql"].get("has_cut"),
        "after_restore_sql_shape_exact": upstream["after_restore_sql"] == blood["after_restore_sql"] and not upstream["after_restore_sql"].get("has_active") and upstream["after_restore_sql"].get("summary_count") == 0,
        "restore_terminal_cells_exact": restore_detail["rows"] == 0 and restore_detail["cells"] == 0,
        "post_restore_payloads_equal_after_path_normalization": up_final == blood_final,
        "post_restore_terminal_cells_exact": final_detail["rows"] == 0 and final_detail["cells"] == 0,
        "cut_reduced_region": 0 < len(blood_compact.get("messages", [])) < full_uncut_count,
        "compaction_wire_shape": compact_roles[0] == "system" and compact_roles[-1] == "user" and "system" not in compact_roles[1:-1],
        "footer_replaced_count_matches_region": replaced_match and upstream_replaced_match and int(replaced_match.group(1)) == region_count and upstream_replaced_match.group(1) == replaced_match.group(1),
        "checkpoint_usage_counters_equal_after_cut": upstream["usage_after_compact"].get("prompt_tokens") == blood["usage_after_compact"].get("prompt_tokens") and upstream["usage_after_compact"].get("completion_tokens") == blood["usage_after_compact"].get("completion_tokens") == 0,
        "checkpoint_prompt_tokens_recorded_for_preview_commit": blood["checkpoint_metadata"].get("prompt_tokens") == blood["usage_after_compact"].get("prompt_tokens") and blood["usage_after_compact"].get("prompt_tokens", 0) > 0,
        "upstream_cut_recorded": bool(upstream["usage_after_compact"].get("summary_cut_message_id")),
        "post_checkpoint_is_user_wire_message": any(message.get("role") == "user" and "<compaction_info" in str(message.get("content", "")) for message in blood_after.get("messages", [])),
        "post_checkpoint_does_not_send_whole_transcript": len(blood_after.get("messages", [])) < TURNS * 2 + 2 and ("a" * 200) not in after_json,
        "post_checkpoint_retains_verbatim_tail": len(blood_after.get("messages", [])) > 2,
        "post_restore_recovers_oldest_region": ("a" * 200) in json.dumps(blood_final) and "compaction_info" not in json.dumps(blood_final),
        "transcript_sidecars_written": bool(upstream["transcript_file_sizes"]) and bool(blood["transcript_file_sizes"]),
        "no_child_processes": upstream["stats"] is not None and upstream["stats"].get("children") == 0 and blood["stats"] is not None and blood["stats"].get("children") == 0,
    }
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "turns": TURNS,
        "fill_chars_per_user_turn": FILL_CHARS,
        "structural": structural,
        "compaction_message_count": len(blood_compact.get("messages", [])),
        "compaction_roles": compact_roles,
        "post_compaction_roles": after_roles,
        "region_count": region_count,
        "upstream_compaction_payload": up_compact,
        "blood_compaction_payload": blood_compact,
        "upstream_post_compaction_payload": up_after,
        "blood_post_compaction_payload": blood_after,
        "upstream_post_restore_payload": up_final,
        "blood_post_restore_payload": blood_final,
        "restore_cell_detail": restore_detail,
        "post_restore_cell_detail": final_detail,
        "restore_sql": {"upstream": {"before": upstream["before_restore_sql"], "after": upstream["after_restore_sql"]}, "blood": {"before": blood["before_restore_sql"], "after": blood["after_restore_sql"]}},
        "transcript_file_sizes": {"upstream": upstream["transcript_file_sizes"], "blood": blood["transcript_file_sizes"]},
        "usage_after_compact": {"upstream": upstream["usage_after_compact"], "blood": blood["usage_after_compact"]},
        "blood_checkpoint_metadata": blood["checkpoint_metadata"],
        "process_stats": {"upstream": upstream["stats"], "blood": blood["stats"]},
        "scope": "physical paired loopback proof at exact upstream SHA, scoped to compaction cut/checkpoint/tail wire behavior: four large deterministic plain-text turns trigger the default 20k tail policy, direct Compact Session runs with slowcompact instructions, then one post-compaction turn is sent, the checkpoint is restored through the command palette, and one post-restore turn is sent. Compares complete normalized compaction, post-compaction, and post-restore chat JSON plus SQL checkpoint shape and canonical terminal cells upstream vs Blood. Normalization is limited to nondeterministic temp paths, compaction timestamps/UUIDs, and wall-clock/timing text; transcript content, checkpoint rows, token counters, and terminal cell/SGR state are compared directly. Validates cut reduction, footer replaced count, checkpoint-as-user post-compaction ordering, absence of the oldest region from later context, verbatim tail retention, post-adoption usage-counter equality, preview-commit prompt-token bookkeeping, sidecar presence, and child-process audit.",
        "known_gaps": [
            "tool-call interior split-turn physical proof, pruning binary/error dimensions, memory/todo/system-prefix cases, exact token overhead accounting with nonzero windows, sidecar permissions/pruning/format, region limits, auto-compaction lifecycle, memory-ledger undo decay, and cost accounting remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-compaction-cut-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "structural_failed": sorted(k for k, v in structural.items() if not v), "compaction_equal": up_compact == blood_compact, "after_equal": up_after == blood_after, "final_equal": up_final == blood_final, "restore_cells_zero": restore_detail["rows"] == 0 and restore_detail["cells"] == 0, "final_cells_zero": final_detail["rows"] == 0 and final_detail["cells"] == 0, "compaction_messages": len(blood_compact.get("messages", [])), "after_messages": len(blood_after.get("messages", [])), "region_count": region_count}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
