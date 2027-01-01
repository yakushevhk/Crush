#!/usr/bin/env python3
"""Paired physical proof that preview compaction defers memory decay until adoption."""
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_compaction_memory as memory_proof
from tui_main_editor_cursor import capture_sgr
from cell_sgr_compare import compare_sgr_lines

MEMORY_COUNT = memory_proof.MEMORY_COUNT


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def wait_preview_ready(session, timeout=10):
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        text = bp.capture(session)
        if "Keep this checkpoint?" in text and "Hang on" not in text:
            return True
        time.sleep(0.05)
    return False


def preview_summary_shape(data):
    import sqlite3
    con = sqlite3.connect(f"file:{data / 'crush.db'}?mode=ro", uri=True)
    try:
        row = con.execute("select role, is_summary_message, created_at, finished_at, model, provider from messages order by created_at desc limit 1").fetchone()
    finally:
        con.close()
    if not row:
        return None
    role, is_summary, created, finished, model, provider = row
    return {
        "role": role,
        "is_summary_message": is_summary,
        "finished_present": finished is not None,
        "model_present": model is not None,
        "provider_present": provider is not None,
    }


def run_one(binary, side, project, root, capture_dir, mode):
    data = root / (f"data-upstream-{mode}" if side == "upstream" else f"data-bloodxxx-{mode}")
    data.mkdir()
    memory_proof.set_context_window(project, 0)
    memory_proof.seed_cli_turns(binary, side, project, data)
    memory_proof.set_context_window(project, 10_000)
    memory_proof.seed_memory_rows(data)
    before_compactions = len(bp.BenchHandler.compaction_payloads)
    global_data = root / f"global-memory-preview-{side}-{mode}"
    global_data.mkdir(parents=True, exist_ok=True)
    session, pid = memory_proof.launch_continue(binary, side, project, data, 120, 30, f"preview{mode}{side}", global_data)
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
            raise RuntimeError(f"{side}/{mode}: preview compaction dialog did not open\n" + bp.capture(session))
        bp.send(session, "slowcompact")
        bp.send(session, "Enter")
        if not wait_preview_ready(session, timeout=12):
            raise RuntimeError(f"{side}/{mode}: preview checkpoint prompt did not appear\n" + bp.capture(session))
        if mode.startswith("redo"):
            bp.send(session, "r")
            time.sleep(0.1)
            bp.send(session, "redo notes")
            bp.send(session, "Enter")
            deadline = time.perf_counter() + 4
            while time.perf_counter() < deadline:
                if "Keep this checkpoint?" not in bp.capture(session):
                    break
                time.sleep(0.05)
            else:
                raise RuntimeError(f"{side}/{mode}: redo notes did not discard the first preview\n" + bp.capture(session))
            if not wait_preview_ready(session, timeout=12):
                raise RuntimeError(f"{side}/{mode}: redo preview checkpoint prompt did not appear\n" + bp.capture(session))
        time.sleep(1.2 if mode.startswith("redo") else 0.35)
        preview_raw = capture_sgr(session, capture_dir / f"{side}-{mode}-preview.sgr.txt")
        rows_preview = memory_proof.memory_rows(data)
        summary_preview = preview_summary_shape(data)
        if mode.endswith("discard"):
            bp.send(session, "Right")
            time.sleep(0.05)
        bp.send(session, "Enter")
        deadline = time.perf_counter() + 4
        while time.perf_counter() < deadline:
            if "Keep this checkpoint?" not in bp.capture(session):
                break
            time.sleep(0.05)
        else:
            raise RuntimeError(f"{side}/{mode}: preview decision did not settle")
        time.sleep(0.6)
        rows_final = memory_proof.memory_rows(data)
        final_raw = capture_sgr(session, capture_dir / f"{side}-{mode}-final.sgr.txt")
        compactions = bp.BenchHandler.compaction_payloads[before_compactions:]
        return {
            "compaction_payload": compactions[-1] if compactions else {},
            "compaction_payloads": compactions,
            "compaction_count": len(compactions),
            "rows_preview": rows_preview,
            "summary_preview": summary_preview,
            "rows_final": rows_final,
            "preview_raw": preview_raw,
            "final_raw": final_raw,
            "stats": bp.proc_stats(pid) if pid else None,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def normalized_rows(rows):
    return memory_proof.normalize_memory_shape(rows)


def normalized_payload(payload):
    def norm(value):
        if isinstance(value, dict):
            return {key: norm(item) for key, item in value.items()}
        if isinstance(value, list):
            return [norm(item) for item in value]
        if isinstance(value, str):
            import re
            return re.sub(r"/tmp/compaction-memory-preview-[^/\s]+/data-(?:upstream|bloodxxx)-(?:keep|discard|redo-keep|redo-discard)/compaction/[0-9A-Za-z-]+/[^\s]+\.txt", "<transcript-path>", value)
        return value
    return norm(payload)


def normalized_capture(raw):
    return memory_proof.normalize_memory_capture(raw)


def run_case(binary_pair, project, root, capture_dir, mode):
    upstream = run_one(binary_pair[0], "upstream", project, root, capture_dir, mode)
    blood = run_one(binary_pair[1], "blood", project, root, capture_dir, mode)
    up_payload = normalized_payload(upstream["compaction_payload"])
    blood_payload = normalized_payload(blood["compaction_payload"])
    up_payloads = normalized_payload(upstream["compaction_payloads"])
    blood_payloads = normalized_payload(blood["compaction_payloads"])
    expected_payload_count = 2 if mode.startswith("redo") else 1
    up_preview = normalized_rows(upstream["rows_preview"])
    blood_preview = normalized_rows(blood["rows_preview"])
    up_final = normalized_rows(upstream["rows_final"])
    blood_final = normalized_rows(blood["rows_final"])
    preview_cells = compare_sgr_lines(normalized_capture(upstream["preview_raw"]).splitlines(), normalized_capture(blood["preview_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    final_cells = compare_sgr_lines(normalized_capture(upstream["final_raw"]).splitlines(), normalized_capture(blood["final_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    final_drops = [row for row in blood_final if row["kind"] == "drop"]
    structural = {
        "compaction_payload_count_exact": upstream["compaction_count"] == expected_payload_count and blood["compaction_count"] == expected_payload_count,
        "all_compaction_payloads_equal_after_path_normalization": up_payloads == blood_payloads,
        "compaction_payloads_equal_after_path_normalization": up_payload == blood_payload,
        "preview_memory_sql_exact": up_preview == blood_preview,
        "preview_summary_row_shape_exact": upstream["summary_preview"] == blood["summary_preview"] and blood["summary_preview"] == {"role": "assistant", "is_summary_message": 1, "finished_present": True, "model_present": True, "provider_present": True},
        "preview_does_not_decay": len(blood_preview) == MEMORY_COUNT and not any(row["kind"] == "drop" for row in blood_preview),
        "final_memory_sql_exact": up_final == blood_final,
        "preview_terminal_cells_exact": preview_cells["rows"] == 0 and preview_cells["cells"] == 0,
        "final_terminal_cells_exact": final_cells["rows"] == 0 and final_cells["cells"] == 0,
        "no_child_processes": upstream["stats"] is not None and upstream["stats"].get("children") == 0 and blood["stats"] is not None and blood["stats"].get("children") == 0,
    }
    if mode.startswith("redo"):
        first_payload_text = json.dumps(blood_payloads[0], sort_keys=True)
        replacement_payload_text = json.dumps(blood_payloads[-1], sort_keys=True)
        upstream_replacement_payload_text = json.dumps(up_payloads[-1], sort_keys=True)
        structural["redo_notes_in_replacement_payload_only"] = "redo notes" not in first_payload_text and "redo notes" in replacement_payload_text and "redo notes" in upstream_replacement_payload_text
    if mode.endswith("keep"):
        structural.update({
            "adoption_adds_one_decay_drop": len(blood_final) == MEMORY_COUNT + 1 and len(final_drops) == 1,
            "adoption_decay_text_exact": bool(final_drops) and final_drops[0]["text"] == "decayed: beyond the memory budget",
            "adoption_decay_retires_exact": bool(final_drops) and final_drops[0]["retires"] == "[5,4,3,2]",
            "adoption_decay_sources_checkpoint_shape": bool(final_drops) and final_drops[0]["sources"] == '["<checkpoint-id>"]',
        })
    else:
        structural.update({
            "discard_leaves_memory_unchanged": len(blood_final) == MEMORY_COUNT and not any(row["kind"] == "drop" for row in blood_final),
        })
    return {
        "mode": mode,
        "passed": all(structural.values()),
        "structural": structural,
        "preview_cell_detail": preview_cells,
        "final_cell_detail": final_cells,
        "upstream_compaction_payload": up_payload,
        "blood_compaction_payload": blood_payload,
        "upstream_compaction_payloads": up_payloads,
        "blood_compaction_payloads": blood_payloads,
        "summary_row_preview": {"upstream": upstream["summary_preview"], "blood": blood["summary_preview"]},
        "memory_rows_preview": {"upstream": up_preview, "blood": blood_preview},
        "memory_rows_final": {"upstream": up_final, "blood": blood_final},
        "process_stats": {"upstream": upstream["stats"], "blood": blood["stats"]},
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_compaction_memory_preview.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="compaction-memory-preview-"))
    capture_dir = pathlib.Path("docs/ux/tui-compaction-memory-preview")
    capture_dir.mkdir(parents=True, exist_ok=True)
    bp.BenchHandler.compaction_payloads = []
    bp.BenchHandler.chat_payloads = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        cases = []
        for mode in ("keep", "discard", "redo-keep", "redo-discard"):
            project = bp.make_project(root / mode, server.server_port)
            cases.append(run_case((pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])), project, root, capture_dir, mode))
    finally:
        server.shutdown()
        server.server_close()
    passed = all(case["passed"] for case in cases)
    artifact = {
        "passed": passed,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "seeded_memory_entries": MEMORY_COUNT,
        "memory_chars_per_entry": memory_proof.MEMORY_CHARS,
        "context_window": 10_000,
        "cases": cases,
        "scope": "physical paired loopback proof at exact upstream SHA, scoped to preview-first compaction memory lifecycle: deterministic SQL memory rows are seeded, Compact (Preview First) writes a finished assistant is_summary_message SQL checkpoint row without decaying memory, Keep adopts it and only then writes the exact non-decision decay row, Discard leaves the ledger unchanged, and Redo first discards the old preview without decay before generating the replacement preview. Compares normalized compaction payloads, preview SQL summary-row shape, SQL memory rows before/after the decision, the upstream inline checkpoint handoff and timed info notice through canonical terminal cells, and child processes. Normalization is limited to nondeterministic temp paths and same-length fixture side-directory labels, random checkpoint UUIDs in decay sources, generated content-addressed decay IDs, dynamic placeholder text, and wall-clock/timing text.",
        "known_gaps": [
            "asynchronous observe_memory distillation, source coverage markers, stale empty-marker decay, redo editor multiline/visual breadth, memory-aware todo/system-prefix cases, and memory lifecycle after process restart remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-compaction-memory-preview-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({
        "passed": passed,
        "cases": {case["mode"]: {"passed": case["passed"], "failed": sorted(k for k, v in case["structural"].items() if not v), "rows_final": len(case["memory_rows_final"]["blood"])} for case in cases},
    }))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
