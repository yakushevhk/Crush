#!/usr/bin/env python3
"""Paired physical proof for upstream-shaped SQLite schema and write mirroring."""
import hashlib
import json
import pathlib
import sqlite3
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import coder_file_tool_wire as ft


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def connect_rows(db_path, query, args=()):
    db = sqlite3.connect(db_path)
    try:
        return db.execute(query, args).fetchall()
    finally:
        db.close()


def schema_rows(db_path):
    return connect_rows(
        db_path,
        "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name",
    )


def normalize_json_text(value, project):
    if isinstance(value, str):
        return value.replace(str(project), "<PROJECT>")
    if isinstance(value, list):
        return [normalize_json_text(item, project) for item in value]
    if isinstance(value, dict):
        return {key: normalize_json_text(item, project) for key, item in value.items()}
    return value


def normalize_parts(raw, project):
    parts = json.loads(raw)
    for part in parts:
        data = part.get("data", {})
        if part.get("type") == "finish" and data.get("time"):
            data["time"] = "<TIME>"
        if part.get("type") == "tool_call" and "started_at_ms" in data:
            data["started_at_ms"] = "<TIME_MS>"
        if part.get("type") == "tool_result":
            if "finished_at_ms" in data:
                data["finished_at_ms"] = "<TIME_MS>"
            metadata = data.get("metadata", "")
            if metadata:
                try:
                    data["metadata"] = normalize_json_text(json.loads(metadata), project)
                except json.JSONDecodeError:
                    data["metadata"] = normalize_json_text(metadata, project)
    return parts


def message_rows(db_path, project):
    rows = connect_rows(
        db_path,
        "SELECT role,parts,model,model_name,provider,is_summary_message,finished_at FROM messages ORDER BY rowid",
    )
    out = []
    for role, parts, model, model_name, provider, is_summary, finished_at in rows:
        out.append({
            "role": role,
            "parts": normalize_parts(parts, project),
            "model": model,
            "model_name": model_name,
            "provider": provider,
            "is_summary_message": is_summary,
            "finished_at": "<TIME>" if finished_at is not None else None,
        })
    return out


def session_rows(db_path):
    rows = connect_rows(
        db_path,
        "SELECT parent_session_id,title,message_count,prompt_tokens,completion_tokens,cost,updated_at,created_at,summary_message_id,todos,channel,summary_cut_message_id,prev_summary_message_id,prev_summary_cut_message_id FROM sessions ORDER BY rowid",
    )
    out = []
    for row in rows:
        parent, title, count, prompt, completion, cost, updated, created, summary, todos, channel, cut, prev_summary, prev_cut = row
        out.append({
            "parent_session_id": parent,
            # Title generation is a separate upstream agent workflow. This proof
            # verifies persistence shape, so the nonempty side-specific title is
            # normalized rather than silently treated as generated-title parity.
            "title": "<NONEMPTY_TITLE>" if title else title,
            "message_count": count,
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "cost": cost,
            "updated_at": "<TIME>",
            "created_at": "<TIME>",
            "summary_message_id": summary,
            "todos": todos,
            "channel": channel,
            "summary_cut_message_id": cut,
            "prev_summary_message_id": prev_summary,
            "prev_summary_cut_message_id": prev_cut,
        })
    return out


def pragma_values(db_path):
    db = sqlite3.connect(db_path)
    try:
        return {name: db.execute(f"PRAGMA {name}").fetchone()[0] for name in ["auto_vacuum", "page_size", "journal_mode"]}
    finally:
        db.close()


def run_one(binary, root, port):
    ft.FileToolHandler.chat_payloads = []
    ft.FileToolHandler.tool_name = "view"
    ft.FileToolHandler.tool_args = {"file_path": "a.txt"}
    ft.FileToolHandler.tool_chain = []
    return ft.run_side(binary, root, port, "view", {"file_path": "a.txt"}, False)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_parity.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-session-sqlite-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), ft.FileToolHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        up_proc, up_payloads, up_project, up_data = run_one(upstream_bin, root / "up", server.server_port)
        blood_proc, blood_payloads, blood_project, blood_data = run_one(blood_bin, root / "bl", server.server_port)
    finally:
        server.shutdown()
    up_db = up_data / "crush.db"
    blood_db = blood_data / "crush.db"
    comparisons = {
        "returncodes_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
        "stdout_exact": up_proc.stdout == blood_proc.stdout,
        "stderr_empty_exact": up_proc.stderr == blood_proc.stderr == "",
        "database_files_exist": up_db.exists() and blood_db.exists(),
    }
    detail = {}
    if up_db.exists() and blood_db.exists():
        up_schema = schema_rows(up_db)
        blood_schema = schema_rows(blood_db)
        up_goose = connect_rows(up_db, "SELECT version_id,is_applied FROM goose_db_version ORDER BY id")
        blood_goose = connect_rows(blood_db, "SELECT version_id,is_applied FROM goose_db_version ORDER BY id")
        up_sessions = session_rows(up_db)
        blood_sessions = session_rows(blood_db)
        up_messages = message_rows(up_db, up_project)
        blood_messages = message_rows(blood_db, blood_project)
        up_pragmas = pragma_values(up_db)
        blood_pragmas = pragma_values(blood_db)
        comparisons.update({
            "sqlite_master_schema_raw_exact": up_schema == blood_schema,
            "goose_versions_exact": up_goose == blood_goose,
            "one_session_each": len(up_sessions) == len(blood_sessions) == 1,
            "session_rows_shape_exact_after_documented_normalization": up_sessions == blood_sessions,
            "four_messages_each": len(up_messages) == len(blood_messages) == 4,
            "message_roles_exact": [row["role"] for row in up_messages] == [row["role"] for row in blood_messages],
            "message_parts_exact_after_documented_normalization": [row["parts"] for row in up_messages] == [row["parts"] for row in blood_messages],
            "message_nullable_model_provider_exact": [(row["model"], row["model_name"], row["provider"]) for row in up_messages] == [(row["model"], row["model_name"], row["provider"]) for row in blood_messages],
            "message_finished_at_shape_exact": [row["finished_at"] is not None for row in up_messages] == [row["finished_at"] is not None for row in blood_messages],
            "journal_mode_wal_exact": up_pragmas["journal_mode"] == blood_pragmas["journal_mode"] == "wal",
            "page_size_exact": up_pragmas["page_size"] == blood_pragmas["page_size"] == 4096,
            "auto_vacuum_exact": up_pragmas["auto_vacuum"] == blood_pragmas["auto_vacuum"],
        })
        detail = {
            "schema_object_counts": [len(up_schema), len(blood_schema)],
            "goose_versions": blood_goose,
            "upstream_session": up_sessions,
            "blood_session": blood_sessions,
            "upstream_messages": up_messages,
            "blood_messages": blood_messages,
            "upstream_file_pragmas": up_pragmas,
            "blood_file_pragmas": blood_pragmas,
        }
    artifact = {
        "proof": "session-sqlite-schema-write-mirror",
        "upstream_revision": "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9",
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "scenario": "deterministic local mock provider; one view tool call; Python sqlite3 reads both crush.db files",
        "comparisons": comparisons,
        "detail": detail,
        "documented_normalizations": [
            "UUIDs and wall-clock timestamps are not compared because the two processes generate them independently.",
            "The nonempty session title is normalized because upstream asynchronous title generation is a separate agent parity gap; token/cost/message-count and nullable checkpoint/channel fields are compared exactly.",
            "Temporary project paths inside tool metadata are normalized to <PROJECT>.",
            "Tool start/finish milliseconds and finish times are value-normalized because the paired processes execute at independent wall-clock times; their presence, ordering, and structured-part shape are strict.",
        ],
        "blocked_or_failed_gaps": [
            "auto_vacuum=INCREMENTAL is unsupported by Blood's bsqlite engine and remains a measured file-format mismatch.",
            "temp_store=MEMORY and secure_delete=ON runtime pragmas are unsupported by bsqlite; they are not claimed as parity.",
            "Blood still dual-writes SQLite through transitional journal ownership; upstream service transactions, prompt history, files/read_files, compaction ledger, live mid-run streaming/mutation lifecycle, and rich typed parts remain open.",
        ],
    }
    scoped_keys = [key for key in comparisons if key != "auto_vacuum_exact"]
    artifact["passed"] = all(comparisons[key] for key in scoped_keys)
    artifact["scoped_passed_comparison_count"] = sum(1 for key in scoped_keys if comparisons[key])
    artifact["scoped_comparison_count"] = len(scoped_keys)
    out = pathlib.Path("docs/ux/session-sqlite-proof-2027-01-01.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": artifact["passed"], "comparisons": comparisons, "artifact": str(out)}, indent=2, sort_keys=True))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
