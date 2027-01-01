#!/usr/bin/env python3
"""Paired physical proof for abandoned preview checkpoints on session switch."""
import hashlib
import json
import pathlib
import re
import sqlite3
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
from tui_session_switch_busy import picker_select, rewrite_titles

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
            r"/tmp/compaction-memory-switch-[^/\s]+/data-(?:upstream|bloodxxx)/compaction/[0-9A-Za-z-]+/[^\s]+\.txt",
            "<transcript-path>",
            value,
        )
    return value


def summary_rows(data):
    con = sqlite3.connect(f"file:{data / 'crush.db'}?mode=ro", uri=True)
    try:
        return con.execute("select role, is_summary_message, finished_at is not null, model is not null, provider is not null from messages where is_summary_message != 0 order by created_at, rowid").fetchall()
    finally:
        con.close()


def run_one(binary, side, project, root, capture_dir):
    data = root / ("data-upstream" if side == "upstream" else "data-bloodxxx")
    data.mkdir()
    memory_proof.set_context_window(project, 0)
    memory_proof.seed_cli_turns(binary, side, project, data)
    memory_proof.set_context_window(project, 10_000)
    memory_proof.seed_memory_rows(data)
    global_data = root / f"global-memory-switch-{side}"
    global_data.mkdir(parents=True, exist_ok=True)
    session, pid = memory_proof.launch_continue(binary, side, project, data, 120, 30, f"switchpreview{side}", global_data)
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.send(session, "C-n")
        time.sleep(0.5)
        bp.type_prompt(session, "streamtwo")
        if not bp.wait_token(session, "stream-token-two", timeout=7)[0]:
            raise RuntimeError(f"{side}: beta prompt did not finish\n" + bp.capture(session))
        time.sleep(0.55)
        rewrite_titles(data, side)

        picker_select(session, "alpha session")
        before_compactions = len(bp.BenchHandler.compaction_payloads)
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
        summary_preview = summary_rows(data)

        # Escape dismisses the foreground handoff without answering it, which
        # is the upstream path that makes the sessions picker reachable while
        # the checkpoint is still pending.
        bp.send(session, "Escape")
        time.sleep(0.35)
        picker_select(session, "beta session")
        switch_raw = capture_sgr(session, capture_dir / f"{side}-beta-after-abandon.sgr.txt")
        rows_switch = memory_proof.memory_rows(data)
        summary_switch = summary_rows(data)

        picker_select(session, "alpha session")
        return_raw = capture_sgr(session, capture_dir / f"{side}-alpha-return.sgr.txt")
        return_text = bp.capture(session)

        # Escape moved focus to the transcript. Tab returns focus to the
        # editor before typing the follow-up prompt, matching the upstream
        # focus-change key rather than relying on implementation-specific
        # input swallowing.
        bp.send(session, "Tab")
        time.sleep(0.2)
        before_post = len(bp.BenchHandler.chat_payloads)
        bp.type_prompt(session, "cutfillpost")
        deadline = time.perf_counter() + 8
        while time.perf_counter() < deadline:
            candidates_now = [payload for payload in bp.BenchHandler.chat_payloads[before_post:] if payload_user_text(payload) == "cutfillpost"]
            if candidates_now:
                break
            time.sleep(0.02)
        else:
            raise RuntimeError(f"{side}: post-switch provider request did not arrive\n" + bp.capture(session))
        time.sleep(0.8)
        final_raw = capture_sgr(session, capture_dir / f"{side}-final.sgr.txt")
        candidates = [payload for payload in bp.BenchHandler.chat_payloads[before_post:] if payload_user_text(payload) == "cutfillpost"]
        compactions = bp.BenchHandler.compaction_payloads[before_compactions:]
        return {
            "compaction_payload": compactions[-1] if compactions else {},
            "compaction_count": len(compactions),
            "rows_preview": rows_preview,
            "summary_preview": summary_preview,
            "rows_switch": rows_switch,
            "summary_switch": summary_switch,
            "preview_raw": preview_raw,
            "switch_raw": switch_raw,
            "return_raw": return_raw,
            "final_raw": final_raw,
            "return_had_checkpoint_prompt": "Keep this checkpoint?" in return_text,
            "post_payloads": candidates,
            "stats": bp.proc_stats(pid) if pid else None,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_compaction_memory_switch.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="compaction-memory-switch-"))
    capture_dir = pathlib.Path("docs/ux/tui-compaction-memory-switch")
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
    up_switch_rows = preview_proof.normalized_rows(upstream["rows_switch"])
    blood_switch_rows = preview_proof.normalized_rows(blood["rows_switch"])
    up_post = normalize_payload(upstream["post_payloads"])
    blood_post = normalize_payload(blood["post_payloads"])
    preview_cells = compare_sgr_lines(preview_proof.normalized_capture(upstream["preview_raw"]).splitlines(), preview_proof.normalized_capture(blood["preview_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    switch_cells = compare_sgr_lines(preview_proof.normalized_capture(upstream["switch_raw"]).splitlines(), preview_proof.normalized_capture(blood["switch_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    return_cells = compare_sgr_lines(preview_proof.normalized_capture(upstream["return_raw"]).splitlines(), preview_proof.normalized_capture(blood["return_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    final_cells = compare_sgr_lines(preview_proof.normalized_capture(upstream["final_raw"]).splitlines(), preview_proof.normalized_capture(blood["final_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    post_text = json.dumps(blood_post, sort_keys=True)
    structural = {
        "one_compaction_payload_each": upstream["compaction_count"] == 1 and blood["compaction_count"] == 1,
        "compaction_payloads_equal_after_path_normalization": up_payload == blood_payload,
        "preview_memory_sql_exact": up_preview_rows == blood_preview_rows,
        "preview_summary_row_shape_exact": upstream["summary_preview"] == blood["summary_preview"] and len(blood["summary_preview"]) == 1 and blood["summary_preview"][0] == ("assistant", 1, 1, 1, 1),
        "preview_does_not_decay": len(blood_preview_rows) == MEMORY_COUNT and not any(row["kind"] == "drop" for row in blood_preview_rows),
        "preview_terminal_cells_exact": preview_cells["rows"] == 0 and preview_cells["cells"] == 0,
        "switch_deletes_abandoned_preview": upstream["summary_switch"] == [] and blood["summary_switch"] == [],
        "switch_memory_sql_exact": up_switch_rows == blood_switch_rows,
        "switch_does_not_decay_or_delete_memory": len(blood_switch_rows) == MEMORY_COUNT and not any(row["kind"] == "drop" for row in blood_switch_rows),
        "switch_terminal_cells_exact": switch_cells["rows"] == 0 and switch_cells["cells"] == 0,
        "return_has_no_checkpoint_handoff": not upstream["return_had_checkpoint_prompt"] and not blood["return_had_checkpoint_prompt"],
        "return_terminal_cells_exact": return_cells["rows"] == 0 and return_cells["cells"] == 0,
        "one_post_switch_provider_payload_each": len(upstream["post_payloads"]) == 1 and len(blood["post_payloads"]) == 1,
        "post_switch_provider_payloads_exact": up_post == blood_post,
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
        "switch_cell_detail": switch_cells,
        "return_cell_detail": return_cells,
        "final_cell_detail": final_cells,
        "upstream_compaction_payload": up_payload,
        "blood_compaction_payload": blood_payload,
        "summary_rows_preview": {"upstream": upstream["summary_preview"], "blood": blood["summary_preview"]},
        "summary_rows_after_switch": {"upstream": upstream["summary_switch"], "blood": blood["summary_switch"]},
        "memory_rows_preview": {"upstream": up_preview_rows, "blood": blood_preview_rows},
        "memory_rows_after_switch": {"upstream": up_switch_rows, "blood": blood_switch_rows},
        "return_had_checkpoint_prompt": {"upstream": upstream["return_had_checkpoint_prompt"], "blood": blood["return_had_checkpoint_prompt"]},
        "upstream_post_payloads": up_post,
        "blood_post_payloads": blood_post,
        "process_stats": {"upstream": upstream["stats"], "blood": blood["stats"]},
        "scope": "physical paired loopback proof at exact upstream SHA, scoped to session-switch abandonment of a staged preview-first compaction checkpoint: alpha and beta sessions exist, a preview is generated in alpha and left unanswered, the user switches to beta and back, then sends a deterministic post-switch prompt in alpha. Compares normalized compaction payloads, physical deletion of the abandoned summary row, SQL memory rows before/after switch, absence of the runtime-only checkpoint handoff on return, filtering of the abandoned inactive summary from the post-switch provider view, terminal cells at preview/switch/return/final states, and child processes. Normalization is limited to nondeterministic temp paths and same-length fixture side-directory labels, random checkpoint UUIDs, generated content-addressed memory IDs, dynamic placeholder text, and wall-clock/timing text.",
        "known_gaps": [
            "new-session abandonment, simultaneous multi-process ownership, redo editor multiline/visual breadth, asynchronous observe_memory distillation, source coverage markers, stale empty-marker decay, memory-aware todo/system-prefix cases, and broader memory lifecycle variants remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-compaction-memory-switch-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "failed": sorted(k for k, v in structural.items() if not v), "summary_after_switch": blood["summary_switch"]}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
