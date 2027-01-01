#!/usr/bin/env python3
"""Paired physical proof for compaction memory render, decay, and restore undo."""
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
from tui_sql_compact_reopen import normalize_capture_timing_and_paths, content_text

TURNS = 4
FILL_CHARS = 22_000
MEMORY_COUNT = 14
MEMORY_CHARS = 160


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def send_literal(session, text):
    for at in range(0, len(text), 1000):
        subprocess.run(["tmux", "send-keys", "-t", session, "-l", text[at:at + 1000]], check=True)
        time.sleep(0.004)


def seed_cli_turns(binary, side, project, data):
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    for turn in range(TURNS):
        filler = chr(ord("a") + turn) * FILL_CHARS
        command = [str(binary), "--cwd", str(project), "--data-dir", str(data), "run", "-q"]
        if turn:
            command.append("--continue")
        command.append("cutfill" + filler)
        result = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=30)
        if result.returncode != 0 or "cutfill-response" not in result.stdout:
            raise RuntimeError(f"{side}: CLI seed turn {turn} failed rc={result.returncode}: {result.stderr[-300:]}")


def memory_text(label):
    base = f"memory {label} "
    return (base + ("x" * MEMORY_CHARS))[:MEMORY_CHARS]


def seed_memory_rows(data):
    db = data / "crush.db"
    deadline = time.time() + 5
    while time.time() < deadline:
        if db.exists():
            con = sqlite3.connect(db, timeout=5)
            try:
                row = con.execute("select id from sessions where parent_session_id is null order by created_at desc limit 1").fetchone()
                if row:
                    session_id = row[0]
                    break
            finally:
                con.close()
        time.sleep(0.03)
    else:
        raise RuntimeError("session row was not available for memory seeding")
    con = sqlite3.connect(db, timeout=5)
    try:
        rows = []
        for seq in range(1, MEMORY_COUNT + 1):
            if seq == 1:
                kind = "reflection"
                relevance = 2
                label = "decision-alpha"
                entry_id = "mem-decision-alpha"
            else:
                kind = "observation"
                relevance = 1
                label = f"detail-{seq:02d}"
                entry_id = f"mem-detail-{seq:02d}"
            rows.append((entry_id, session_id, seq, kind, memory_text(label), relevance, json.dumps([f"seed-source-{seq:02d}"], separators=(",", ":")), "[]", 1_700_000_000 + seq))
        con.executemany("insert into compaction_ledger (id, session_id, seq, kind, text, relevance, sources, retires, created_at) values (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        con.commit()
    finally:
        con.close()


def set_context_window(project, value):
    path = project / "crush.json"
    config = json.loads(path.read_text())
    config["providers"]["local"]["models"][0]["context_window"] = value
    path.write_text(json.dumps(config))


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


def wait_checkpoint_ready(session, timeout=10):
    start = time.perf_counter()
    while time.perf_counter() - start < timeout:
        text = bp.capture(session)
        if "Replaced " in text and "Keep this checkpoint?" not in text and "Hang on" not in text:
            return True
        time.sleep(0.05)
    return False


def memory_rows(data):
    db = data / "crush.db"
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return con.execute("select id, seq, kind, text, relevance, sources, retires from compaction_ledger order by seq asc").fetchall()
    finally:
        con.close()


def checkpoint_text(data):
    db = data / "crush.db"
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        row = con.execute("select parts from messages where is_summary_message != 0 order by created_at desc limit 1").fetchone()
    finally:
        con.close()
    if not row:
        return ""
    for part in json.loads(row[0]):
        if part.get("type") == "text":
            return part.get("data", {}).get("text", "")
    return ""


def normalize_path_text(value):
    if isinstance(value, dict):
        return {key: normalize_path_text(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_path_text(item) for item in value]
    if isinstance(value, str):
        value = re.sub(r"/tmp/compaction-memory-[^/\s]+/data-(?:upstream|bloodxxx)/compaction/[0-9A-Za-z-]+/[^\s]+\.txt", "<transcript-path>", value)
        return value
    return value


def normalize_memory_capture(raw):
    # The paired harness uses distinct same-length side directories merely to
    # keep two live databases apart. Their names are fixture labels, not app
    # behavior; mask them before comparing terminal cells.
    return normalize_capture_timing_and_paths(raw.replace("data-upstream", "data-xxxxxxxx").replace("data-bloodxxx", "data-xxxxxxxx"))


def normalize_memory_shape(rows):
    out = []
    for row in rows:
        entry_id, seq, kind, text, relevance, sources, retires = row
        entry_id = re.sub(r"e-[0-9a-f]{16}", "e-<digest>", entry_id)
        sources = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<checkpoint-id>", sources)
        out.append({"id": entry_id, "seq": seq, "kind": kind, "text": text, "relevance": relevance, "sources": sources, "retires": retires})
    return out


def run_one(binary, side, project, root, capture_dir):
    data = root / ("data-upstream" if side == "upstream" else "data-bloodxxx")
    data.mkdir()
    # Seed with the unknown-window fixture so normal turns cannot auto-compact;
    # pin the small window only for the manual compaction being measured.
    set_context_window(project, 0)
    seed_cli_turns(binary, side, project, data)
    set_context_window(project, 10_000)
    seed_memory_rows(data)
    before_compactions = len(bp.BenchHandler.compaction_payloads)
    global_data = root / f"global-memory-{side}"
    global_data.mkdir(parents=True, exist_ok=True)
    session, pid = launch_continue(binary, side, project, data, 120, 30, f"compactmem{side}", global_data)
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.send(session, "/")
        time.sleep(0.15)
        for _ in range(3):
            bp.send(session, "Down")
            time.sleep(0.03)
        bp.send(session, "Enter")
        deadline = time.perf_counter() + 5
        while time.perf_counter() < deadline:
            if "Compact Session" in bp.capture(session) and "Instructions" in bp.capture(session):
                break
            time.sleep(0.05)
        else:
            raise RuntimeError(f"{side}: compaction instructions dialog did not open")
        bp.send(session, "slowcompact")
        bp.send(session, "Enter")
        bp.wait_text(session, "Session Summary", timeout=15)
        if not wait_checkpoint_ready(session, timeout=8):
            raise RuntimeError(f"{side}: checkpoint did not finish preview adoption\n" + bp.capture(session))
        time.sleep(0.5)
        compact_raw = capture_sgr(session, capture_dir / f"{side}-memory-compact.sgr.txt")
        compactions = bp.BenchHandler.compaction_payloads[before_compactions:]
        rows_after_compact = memory_rows(data)
        text_after_compact = checkpoint_text(data)

        bp.send(session, "/")
        time.sleep(0.15)
        bp.send(session, "restore")
        time.sleep(0.15)
        bp.send(session, "Enter")
        time.sleep(0.8)
        rows_after_restore = memory_rows(data)
        restore_raw = capture_sgr(session, capture_dir / f"{side}-memory-restore.sgr.txt")
        return {
            "compaction_payload": compactions[-1] if compactions else {},
            "compaction_count": len(compactions),
            "rows_after_compact": rows_after_compact,
            "rows_after_restore": rows_after_restore,
            "checkpoint_text": text_after_compact,
            "compact_raw": compact_raw,
            "restore_raw": restore_raw,
            "stats": bp.proc_stats(pid) if pid else None,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_compaction_memory.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="compaction-memory-"))
    capture_dir = pathlib.Path("docs/ux/tui-compaction-memory")
    capture_dir.mkdir(parents=True, exist_ok=True)
    bp.BenchHandler.compaction_payloads = []
    bp.BenchHandler.chat_payloads = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_one(sys.argv[1], "upstream", project, root, capture_dir)
        blood = run_one(sys.argv[2], "blood", project, root, capture_dir)
    finally:
        server.shutdown()
        server.server_close()
    up_compact = normalize_path_text(upstream["compaction_payload"])
    blood_compact = normalize_path_text(blood["compaction_payload"])
    compact_detail = compare_sgr_lines(normalize_memory_capture(upstream["compact_raw"]).splitlines(), normalize_memory_capture(blood["compact_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    restore_detail = compare_sgr_lines(normalize_memory_capture(upstream["restore_raw"]).splitlines(), normalize_memory_capture(blood["restore_raw"]).splitlines(), canonical=True, normalize_placeholders=True)
    up_rows_compact = normalize_memory_shape(upstream["rows_after_compact"])
    blood_rows_compact = normalize_memory_shape(blood["rows_after_compact"])
    up_rows_restore = normalize_memory_shape(upstream["rows_after_restore"])
    blood_rows_restore = normalize_memory_shape(blood["rows_after_restore"])
    up_checkpoint = normalize_path_text(upstream["checkpoint_text"])
    blood_checkpoint = normalize_path_text(blood["checkpoint_text"])
    compact_user = content_text(blood_compact.get("messages", [])[-1].get("content", "")) if blood_compact.get("messages") else ""
    drop_rows = [row for row in blood_rows_compact if row["kind"] == "drop"]
    structural = {
        "one_compaction_payload_each": upstream["compaction_count"] == 1 and blood["compaction_count"] == 1,
        "compaction_payloads_equal_after_path_normalization": up_compact == blood_compact,
        "wire_contains_recorded_memory_block": "<recorded_memory>" in compact_user and "</recorded_memory>" in compact_user,
        "wire_contains_memory_ground_truth_guidance": "Use them as the ground truth for decisions and constraints" in compact_user,
        "wire_contains_memory_sections": "Durable conclusions:" in compact_user and "What happened:" in compact_user,
        "wire_reports_budgeted_dropped_details": "4 lower-priority details were left out of this rendering" in compact_user,
        "checkpoint_memory_text_exact": up_checkpoint == blood_checkpoint,
        "checkpoint_appends_memory_verbatim": "\n\nDurable conclusions:\n- [mem-decision-alpha]" in blood_checkpoint,
        "checkpoint_observed_count_exact": 'observed="10"' in blood_checkpoint,
        "checkpoint_memory_sentence_exact": "10 recorded session memories follow this summary verbatim and are preserved by every later compaction." in blood_checkpoint,
        "compact_terminal_cells_exact": compact_detail["rows"] == 0 and compact_detail["cells"] == 0,
        "restore_terminal_cells_exact": restore_detail["rows"] == 0 and restore_detail["cells"] == 0,
        "post_compact_memory_sql_exact": up_rows_compact == blood_rows_compact,
        "seeded_rows_plus_one_decay_drop": len(blood_rows_compact) == MEMORY_COUNT + 1 and len(drop_rows) == 1,
        "decay_drop_text_exact": bool(drop_rows) and drop_rows[0]["text"] == "decayed: beyond the memory budget",
        "decay_retires_nondecision_overflow_exact": bool(drop_rows) and drop_rows[0]["retires"] == "[5,4,3,2]",
        "decay_sources_checkpoint_shape": bool(drop_rows) and drop_rows[0]["sources"] == '["<checkpoint-id>"]',
        "restore_undo_memory_sql_exact": up_rows_restore == blood_rows_restore,
        "restore_removes_only_decay_drop": len(blood_rows_restore) == MEMORY_COUNT and not any(row["kind"] == "drop" for row in blood_rows_restore),
        "no_child_processes": upstream["stats"] is not None and upstream["stats"].get("children") == 0 and blood["stats"] is not None and blood["stats"].get("children") == 0,
    }
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "seeded_memory_entries": MEMORY_COUNT,
        "memory_chars_per_entry": MEMORY_CHARS,
        "context_window": 10_000,
        "structural": structural,
        "compact_cell_detail": compact_detail,
        "restore_cell_detail": restore_detail,
        "upstream_compaction_payload": up_compact,
        "blood_compaction_payload": blood_compact,
        "checkpoint_text": {"upstream": up_checkpoint, "blood": blood_checkpoint},
        "memory_rows_after_compact": {"upstream": up_rows_compact, "blood": blood_rows_compact},
        "memory_rows_after_restore": {"upstream": up_rows_restore, "blood": blood_rows_restore},
        "process_stats": {"upstream": upstream["stats"], "blood": blood["stats"]},
        "scope": "physical paired loopback proof at exact upstream SHA, scoped to compaction memory-ledger rendering and lifecycle: fourteen deterministic SQL ledger rows are seeded directly, direct Compact Session renders bounded memory into the summarization prompt and checkpoint, adoption decays non-decision overflow, and command-palette checkpoint restore undoes that decay. Compares complete normalized compaction JSON, checkpoint text, SQL memory rows, and canonical terminal cells upstream vs Blood. Normalization is limited to nondeterministic temp paths and same-length fixture side-directory labels, random checkpoint UUIDs in decay sources, generated content-addressed decay IDs, and wall-clock/timing text; memory ordering, text, relevance, retires, and row multiplicity are compared directly.",
        "known_gaps": [
            "asynchronous observe_memory distillation, source coverage markers, stale empty-marker decay, preview-specific decay-budget transport, memory-aware todo/system-prefix cases, and memory lifecycle after process restart remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-compaction-memory-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "structural_failed": sorted(k for k, v in structural.items() if not v), "compact_equal": up_compact == blood_compact, "checkpoint_equal": up_checkpoint == blood_checkpoint, "compact_cells_zero": compact_detail["rows"] == 0 and compact_detail["cells"] == 0, "restore_cells_zero": restore_detail["rows"] == 0 and restore_detail["cells"] == 0, "rows_compact": len(blood_rows_compact), "rows_restore": len(blood_rows_restore)}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
