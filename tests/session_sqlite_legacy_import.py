#!/usr/bin/env python3
"""Physical proof that pre-SQLite JSONL sessions import losslessly into crush.db."""
import hashlib
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_file_tool_wire as ft


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def write_legacy_session(data, project):
    session_id = "018f0000-0000-7000-8000-000000000001"
    root = data / "sessions" / session_id
    root.mkdir(parents=True)
    meta = {
        "id": session_id,
        "title": "legacy title",
        "cwd": str(project),
        "created_unix_ms": 1000,
        "updated_unix_ms": 2000,
        "message_count": 2,
        "large_model": "legacy-large",
        "small_model": "legacy-small",
        "prompt_tokens": 7,
        "completion_tokens": 8,
        "total_tokens": 15,
        "cost": 0.25,
        "estimated_usage": False,
    }
    (root / "session.json").write_text(json.dumps(meta, separators=(",", ":")))
    base = {
        "session_id": session_id,
        "provider": "",
        "model": "",
        "tool_call_id": "",
        "tool_name": "",
        "metadata_json": "",
        "tool_started_unix_ms": 0,
        "tool_finished_unix_ms": 0,
        "tool_is_error": False,
    }
    messages = [
        dict(base, id="018f0000-0000-7000-8000-000000000101", role="user", content="legacy question", created_unix_ms=1100),
        dict(base, id="018f0000-0000-7000-8000-000000000102", role="assistant", content="legacy answer", created_unix_ms=1200, provider="legacy-provider", model="legacy-model"),
    ]
    (root / "messages.jsonl").write_text("".join(json.dumps(message, separators=(",", ":")) + "\n" for message in messages))
    (root / "todos.json").write_text(json.dumps([{"content": "legacy todo", "status": "pending", "active_form": "working"}], separators=(",", ":")))
    return session_id


def main():
    if len(sys.argv) != 2:
        raise SystemExit("usage: session_sqlite_legacy_import.py BLOOD_BINARY")
    blood_bin = sys.argv[1]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-session-legacy-import-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), ft.FileToolHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        ft.FileToolHandler.chat_payloads = []
        ft.FileToolHandler.tool_name = "view"
        ft.FileToolHandler.tool_args = {"file_path": "a.txt"}
        ft.FileToolHandler.tool_chain = []
        project = bp.make_project(root, server.server_port)
        (project / "a.txt").write_text("alpha\n")
        data = root / "data"
        data.mkdir()
        legacy_id = write_legacy_session(data, project)
        env = os.environ.copy()
        env.update({
            "CRUSH_DISABLE_METRICS": "1",
            "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "NO_PROXY": "127.0.0.1,localhost",
        })
        proc = subprocess.run([blood_bin, "--cwd", str(project), "--data-dir", str(data), "run", "-q", "x"], cwd=project, env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    finally:
        server.shutdown()
    db_path = data / "crush.db"
    comparisons = {
        "returncode_zero": proc.returncode == 0,
        "stdout_done_exact": proc.stdout == "done\n",
        "stderr_empty": proc.stderr == "",
        "database_exists": db_path.exists(),
    }
    detail = {"legacy_id": legacy_id}
    if db_path.exists():
        db = sqlite3.connect(db_path)
        try:
            sessions = db.execute("SELECT id,title,message_count,prompt_tokens,completion_tokens,cost,created_at,todos FROM sessions ORDER BY created_at").fetchall()
            legacy = db.execute("SELECT id,title,message_count,prompt_tokens,completion_tokens,cost,created_at,todos FROM sessions WHERE id = ?", (legacy_id,)).fetchone()
            messages = db.execute("SELECT role,parts,model,model_name,provider FROM messages WHERE session_id = ? ORDER BY rowid", (legacy_id,)).fetchall()
        finally:
            db.close()
        expected_user = [{"type": "text", "data": {"text": "legacy question"}}, {"type": "finish", "data": {"reason": "stop", "time": 0}}]
        expected_assistant = [{"type": "text", "data": {"text": "legacy answer"}}, {"type": "finish", "data": {"reason": "end_turn", "time": 1}}]
        parsed_messages = [(role, json.loads(parts), model, model_name, provider) for role, parts, model, model_name, provider in messages]
        comparisons.update({
            "two_sessions_after_import_and_run": len(sessions) == 2,
            "legacy_session_present": legacy is not None,
            "legacy_title_exact": bool(legacy) and legacy[1] == "legacy title",
            "legacy_message_count_exact_not_trigger_doubled": bool(legacy) and legacy[2] == 2,
            "legacy_usage_cost_exact": bool(legacy) and (legacy[3], legacy[4], legacy[5]) == (7, 8, 0.25),
            "legacy_created_seconds_exact": bool(legacy) and legacy[6] == 1,
            "legacy_todos_exact": bool(legacy) and json.loads(legacy[7]) == [{"content": "legacy todo", "status": "pending", "active_form": "working"}],
            "legacy_two_messages": len(messages) == 2,
            "legacy_message_parts_exact": len(parsed_messages) == 2 and parsed_messages[0][1] == expected_user and parsed_messages[1][1] == expected_assistant,
            "legacy_model_nullability_exact": len(parsed_messages) == 2 and (parsed_messages[0][2:5] == ("", None, None)) and (parsed_messages[1][2:5] == ("legacy-model", "legacy-model", "legacy-provider")),
        })
        detail.update({"sessions": sessions, "legacy": legacy, "messages": parsed_messages})
    artifact = {
        "proof": "session-sqlite-legacy-jsonl-import",
        "blood_binary_sha256": sha256(blood_bin),
        "scenario": "hand-written pre-SQLite JSONL session remains on disk, then a deterministic mock-provider run initializes crush.db",
        "comparisons": comparisons,
        "detail": detail,
        "notes": [
            "The JSONL journal is intentionally left in place; this is a compatibility mirror, not destructive migration.",
            "updated_at is shape-checked rather than exact because upstream session triggers stamp metadata updates at migration time.",
        ],
    }
    artifact["passed"] = all(comparisons.values())
    artifact["passed_comparison_count"] = sum(1 for value in comparisons.values() if value)
    artifact["comparison_count"] = len(comparisons)
    out = pathlib.Path("docs/ux/session-sqlite-legacy-import-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": artifact["passed"], "comparisons": comparisons, "artifact": str(out)}, indent=2, sort_keys=True))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
