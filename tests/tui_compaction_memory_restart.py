#!/usr/bin/env python3
"""Paired physical proof for abandoned preview checkpoints across process restart."""
import hashlib
import json
import os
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
import tui_compaction_memory as memory_proof
import tui_compaction_memory_preview as preview_proof
from tui_main_editor_cursor import capture_sgr
from cell_sgr_compare import compare_sgr_lines

MEMORY_COUNT = memory_proof.MEMORY_COUNT


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def payload_user_text(payload):
    for message in reversed(payload.get("messages", [])):
        if message.get("role") != "user":
            continue
        content = message.get("content", "")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            return "".join(part.get("text", "") for part in content if isinstance(part, dict)).strip()
    return ""


def normalize_payload(value):
    if isinstance(value, dict):
        return {key: normalize_payload(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_payload(item) for item in value]
    if isinstance(value, str):
        return re.sub(
            r"/tmp/compaction-memory-restart-[^/\s]+/data-(?:upstream|bloodxxx)/compaction/[0-9A-Za-z-]+/[^\s]+\.txt",
            "<transcript-path>",
            value,
        )
    return value


def wait_process_exit(pid, timeout=4):
    if not pid:
        return
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not pathlib.Path(f"/proc/{pid}").exists():
            return
        time.sleep(0.03)


def run_one(binary, side, project, root, capture_dir):
    data = root / ("data-upstream" if side == "upstream" else "data-bloodxxx")
    data.mkdir()
    memory_proof.set_context_window(project, 0)
    memory_proof.seed_cli_turns(binary, side, project, data)
    memory_proof.set_context_window(project, 10_000)
    memory_proof.seed_memory_rows(data)
    before_compactions = len(bp.BenchHandler.compaction_payloads)
    global_data = root / f"global-memory-restart-{side}"
    global_data.mkdir(parents=True, exist_ok=True)
    session, pid = memory_proof.launch_continue(binary, side, project, data, 120, 30, f"restart{side}", global_data)
    restarted_session = None
    restarted_pid = None
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.type_prompt(session, "/compact")
        deadline = time.perf_counter() + 4
        while time.perf_counter() < deadline:
            dialog = bp.capture(session)
            if "Compact (Preview First)" in dialog and "Instructions" in dialog:
                break
            time.sleep(0.05)
        else:
            raise RuntimeError(f"{side}: preview compaction dialog did not open\n" + bp.capture(session))
        bp.send(session, "slowcompact")
        bp.send(session, "Enter")
        if not preview_proof.wait_preview_ready(session, timeout=12):
            raise RuntimeError(f"{side}: preview checkpoint prompt did not appear\n" + bp.capture(session))
        time.sleep(0.35)
        preview_raw = capture_sgr(session, capture_dir / f"{side}-preview.sgr.txt")
        rows_preview = memory_proof.memory_rows(data)
        summary_preview = preview_proof.preview_summary_shape(data)

        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
        wait_process_exit(pid)
        restarted_session, restarted_pid = memory_proof.launch_continue(binary, side, project, data, 120, 30, f"restartagain{side}", global_data)
        bp.wait_text(restarted_session, "NORMAL", timeout=8)
        time.sleep(0.8)
        restart_text = bp.capture(restarted_session)
        restart_raw = capture_sgr(restarted_session, capture_dir / f"{side}-restart.sgr.txt")
        rows_restart = memory_proof.memory_rows(data)

        before_post = len(bp.BenchHandler.chat_payloads)
        bp.type_prompt(restarted_session, "cutfillpost")
        if not bp.wait_text(restarted_session, "cutfill-response", timeout=8)[0]:
            raise RuntimeError(f"{side}: post-restart prompt did not finish\n" + bp.capture(restarted_session))
        time.sleep(0.5)
        final_raw = capture_sgr(restarted_session, capture_dir / f"{side}-final.sgr.txt")
        candidates = [payload for payload in bp.BenchHandler.chat_payloads[before_post:] if payload_user_text(payload) == "cutfillpost"]
        compactions = bp.BenchHandler.compaction_payloads[before_compactions:]
        return {
            "compaction_payload": compactions[-1] if compactions else {},
            "compaction_count": len(compactions),
            "rows_preview": rows_preview,
            "summary_preview": summary_preview,
            "rows_restart": rows_restart,
            "preview_raw": preview_raw,
            "restart_raw": restart_raw,
            "final_raw": final_raw,
            "restart_had_checkpoint_prompt": "Keep this checkpoint?" in restart_text,
            "post_payloads": candidates,
            "stats": bp.proc_stats(restarted_pid) if restarted_pid else None,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
        if restarted_session:
            subprocess.run(["tmux", "kill-session", "-t", restarted_session], capture_output=True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_compaction_memory_restart.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="compaction-memory-restart-"))
    capture_dir = pathlib.Path("docs/ux/tui-compaction-memory-restart")
    capture_dir.mkdir(parents=True, exist_ok=True)
    bp.BenchHandler.compaction_payloads = []
    bp.BenchHandler.chat_payloads = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root / "project", server.server_port)
        upstream = run_one(pathlib.Path(sys.argv[1]), "upstream", project, root, capture_dir)
        blood = run_one(pathlib.Path(sys.argv[2]), "blood", project, root, capture_dir)
    finally:
        server.shutdown()
        server.server_close()

    up_payload = normalize_payload(upstream["compaction_payload"])
    blood_payload = normalize_payload(blood["compaction_payload"])
    up_preview_rows = preview_proof.normalized_rows(upstream["rows_preview"])
    blood_preview_rows = preview_proof.normalized_rows(blood["rows_preview"])
    up_restart_rows = preview_proof.normalized_rows(upstream["rows_restart"])
    blood_restart_rows = preview_proof.normalized_rows(blood["rows_restart"])
    up_post = normalize_payload(upstream["post_payloads"])
    blood_post = normalize_payload(blood["post_payloads"])
    preview_cells = compare_sgr_lines(preview_proof.normalized_capture(upstream["preview_raw"]).splitlines(), preview_proof.normalized_capture(blood["preview_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    restart_cells = compare_sgr_lines(preview_proof.normalized_capture(upstream["restart_raw"]).splitlines(), preview_proof.normalized_capture(blood["restart_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    final_cells = compare_sgr_lines(preview_proof.normalized_capture(upstream["final_raw"]).splitlines(), preview_proof.normalized_capture(blood["final_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    post_text = json.dumps(blood_post, sort_keys=True)
    structural = {
        "one_compaction_payload_each": upstream["compaction_count"] == 1 and blood["compaction_count"] == 1,
        "compaction_payloads_equal_after_path_normalization": up_payload == blood_payload,
        "preview_memory_sql_exact": up_preview_rows == blood_preview_rows,
        "preview_summary_row_shape_exact": upstream["summary_preview"] == blood["summary_preview"] and blood["summary_preview"] == {"role": "assistant", "is_summary_message": 1, "finished_present": True, "model_present": True, "provider_present": True},
        "preview_does_not_decay": len(blood_preview_rows) == MEMORY_COUNT and not any(row["kind"] == "drop" for row in blood_preview_rows),
        "preview_terminal_cells_exact": preview_cells["rows"] == 0 and preview_cells["cells"] == 0,
        "restart_has_no_checkpoint_handoff": not upstream["restart_had_checkpoint_prompt"] and not blood["restart_had_checkpoint_prompt"],
        "restart_memory_sql_exact": up_restart_rows == blood_restart_rows,
        "restart_does_not_decay_or_delete_memory": len(blood_restart_rows) == MEMORY_COUNT and not any(row["kind"] == "drop" for row in blood_restart_rows),
        "restart_terminal_cells_exact": restart_cells["rows"] == 0 and restart_cells["cells"] == 0,
        "one_post_restart_provider_payload_each": len(upstream["post_payloads"]) == 1 and len(blood["post_payloads"]) == 1,
        "post_restart_provider_payloads_exact": up_post == blood_post,
        "abandoned_summary_filtered_from_provider_view": "compact-token" not in post_text,
        "final_terminal_cells_exact": final_cells["rows"] == 0 and final_cells["cells"] == 0,
        "no_child_processes": upstream["stats"] is not None and upstream["stats"].get("children") == 0 and blood["stats"] is not None and blood["stats"].get("children") == 0,
    }
    artifact = {
        "passed": all(structural.values()),
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "seeded_memory_entries": MEMORY_COUNT,
        "memory_chars_per_entry": memory_proof.MEMORY_CHARS,
        "context_window": 10_000,
        "structural": structural,
        "preview_cell_detail": preview_cells,
        "restart_cell_detail": restart_cells,
        "final_cell_detail": final_cells,
        "upstream_compaction_payload": up_payload,
        "blood_compaction_payload": blood_payload,
        "summary_row_preview": {"upstream": upstream["summary_preview"], "blood": blood["summary_preview"]},
        "memory_rows_preview": {"upstream": up_preview_rows, "blood": blood_preview_rows},
        "memory_rows_restart": {"upstream": up_restart_rows, "blood": blood_restart_rows},
        "restart_had_checkpoint_prompt": {"upstream": upstream["restart_had_checkpoint_prompt"], "blood": blood["restart_had_checkpoint_prompt"]},
        "upstream_post_payloads": up_post,
        "blood_post_payloads": blood_post,
        "process_stats": {"upstream": upstream["stats"], "blood": blood["stats"]},
        "scope": "physical paired loopback proof at exact upstream SHA, scoped to process-restart abandonment of a staged preview-first compaction checkpoint: a preview is generated and left unanswered, the TUI process is killed, the same session is reopened with --continue, and a deterministic post-restart prompt is sent. Compares normalized compaction payloads, SQL memory rows before/after restart, absence of the runtime-only checkpoint handoff after restart, filtering of the abandoned inactive summary from the post-restart provider view, terminal cells at preview/restart/final states, and child processes. Normalization is limited to nondeterministic temp paths and same-length fixture side-directory labels, random checkpoint UUIDs, generated content-addressed memory IDs, dynamic placeholder text, and wall-clock/timing text.",
        "known_gaps": [
            "session-switch/new-session abandonment, redo editor multiline/visual breadth, asynchronous observe_memory distillation, source coverage markers, stale empty-marker decay, memory-aware todo/system-prefix cases, and broader memory lifecycle variants remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-compaction-memory-restart-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "failed": sorted(k for k, v in structural.items() if not v), "rows_restart": len(blood_restart_rows)}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
