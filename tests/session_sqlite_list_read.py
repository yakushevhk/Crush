#!/usr/bin/env python3
"""Physical proof that session list reads come from upstream-shaped SQLite rows."""
import hashlib
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import coder_file_tool_wire as ft

LINE = re.compile(r"^([0-9a-f]{7}) (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z) (.+)$")
STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def invoke(binary, project, data, args):
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    return subprocess.run([binary, "--cwd", str(project), "--data-dir", str(data)] + args, cwd=project, env=env, capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)


def parse_text_list(text):
    rows = []
    for line in text.splitlines():
        match = LINE.match(line)
        if not match:
            return None
        rows.append({"id7": match.group(1), "created": match.group(2), "title": match.group(3)})
    return rows


def normalized_json_list(text):
    try:
        rows = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(rows, list):
        return None
    out = []
    for row in rows:
        if sorted(row.keys()) != ["created", "id", "modified", "title", "uuid"]:
            return None
        out.append({
            "id": "<HASH16>" if re.fullmatch(r"[0-9a-f]{16}", row["id"]) else row["id"],
            "uuid": "<UUID>" if UUID.fullmatch(row["uuid"]) else row["uuid"],
            "title": "<NONEMPTY_TITLE>" if row["title"] else row["title"],
            "created": "<RFC3339_SECONDS>" if STAMP.fullmatch(row["created"]) else row["created"],
            "modified": "<RFC3339_SECONDS>" if STAMP.fullmatch(row["modified"]) else row["modified"],
        })
    return out


def seed_sessions(db_path):
    rows = [
        ("018f1000-0000-7000-8000-000000000001", None, "older session", 1000, 2000),
        ("018f1000-0000-7000-8000-000000000002", None, "newer session", 1100, 3000),
        ("018f1000-0000-7000-8000-000000000003", "018f1000-0000-7000-8000-000000000002", "child must not list", 1200, 9999),
    ]
    db = sqlite3.connect(db_path)
    try:
        db.execute("DELETE FROM messages")
        db.execute("DELETE FROM sessions")
        db.executemany(
            "INSERT INTO sessions (id,parent_session_id,title,message_count,prompt_tokens,completion_tokens,cost,updated_at,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            [(row_id, parent, title, 0, 0, 0, 0.0, updated, created) for row_id, parent, title, created, updated in rows],
        )
        db.commit()
    finally:
        db.close()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_list_read.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-session-list-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), ft.FileToolHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        up_proc, _up_payloads, up_project, up_data = ft.run_side(upstream_bin, root / "up", server.server_port, "view", {"file_path": "a.txt"}, False)
        blood_proc, _blood_payloads, blood_project, blood_data = ft.run_side(blood_bin, root / "bl", server.server_port, "view", {"file_path": "a.txt"}, False)
        seed_sessions(up_data / "crush.db")
        seed_sessions(blood_data / "crush.db")
        up_list = invoke(upstream_bin, up_project, up_data, ["session", "list"])
        blood_list = invoke(blood_bin, blood_project, blood_data, ["session", "list"])
        up_json = invoke(upstream_bin, up_project, up_data, ["session", "list", "--json"])
        blood_json = invoke(blood_bin, blood_project, blood_data, ["session", "list", "--json"])
        # Move Blood's JSONL journal away after writing. A correct SQL-backed
        # list must be byte-for-byte unchanged because schema initialization
        # sees nonempty SQL sessions and does not reimport anything.
        disabled = blood_data / "sessions-jsonl-disabled"
        (blood_data / "sessions").rename(disabled)
        blood_list_sql_only = invoke(blood_bin, blood_project, blood_data, ["session", "list"])
        blood_json_sql_only = invoke(blood_bin, blood_project, blood_data, ["session", "list", "--json"])
        # Empty fresh data directories exercise the no-row path without any
        # journal fallback.
        up_empty_data = root / "up-empty" / "data"
        blood_empty_data = root / "bl-empty" / "data"
        up_empty_data.mkdir(parents=True)
        blood_empty_data.mkdir(parents=True)
        up_empty = invoke(upstream_bin, up_project, up_empty_data, ["session", "list"])
        blood_empty = invoke(blood_bin, blood_project, blood_empty_data, ["session", "list"])
        up_empty_json = invoke(upstream_bin, up_project, up_empty_data, ["session", "list", "--json"])
        blood_empty_json = invoke(blood_bin, blood_project, blood_empty_data, ["session", "list", "--json"])
    finally:
        server.shutdown()

    up_text_rows = parse_text_list(up_list.stdout)
    blood_text_rows = parse_text_list(blood_list.stdout)
    text_shape = None if up_text_rows is None or blood_text_rows is None or len(up_text_rows) != len(blood_text_rows) else [
        {"id7": "<HASH7>", "created": "<RFC3339_SECONDS>", "title": "<NONEMPTY_TITLE>" if row["title"] else row["title"]}
        for row in up_text_rows
    ]
    blood_text_shape = None if blood_text_rows is None else [
        {"id7": "<HASH7>", "created": "<RFC3339_SECONDS>", "title": "<NONEMPTY_TITLE>" if row["title"] else row["title"]}
        for row in blood_text_rows
    ]
    up_json_norm = normalized_json_list(up_json.stdout)
    blood_json_norm = normalized_json_list(blood_json.stdout)
    comparisons = {
        "fixture_runs_zero": up_proc.returncode == blood_proc.returncode == 0,
        "list_returncodes_zero": up_list.returncode == blood_list.returncode == 0,
        "text_list_exact_for_seeded_rows": up_list.stdout == blood_list.stdout and up_list.stderr == blood_list.stderr,
        "text_list_two_root_rows_child_excluded": up_text_rows is not None and len(up_text_rows) == 2,
        "text_timestamps_are_second_precision": up_text_rows is not None and blood_text_rows is not None and all(STAMP.fullmatch(row["created"]) for row in up_text_rows + blood_text_rows),
        "json_returncodes_zero": up_json.returncode == blood_json.returncode == 0,
        "json_order_newest_root_first": up_json_norm is not None and [row["uuid"] for row in json.loads(up_json.stdout)] == ["018f1000-0000-7000-8000-000000000002", "018f1000-0000-7000-8000-000000000001"],
        "json_exact_for_seeded_rows": up_json.stdout == blood_json.stdout and up_json.stderr == blood_json.stderr,
        "blood_sql_only_text_unchanged": blood_list_sql_only.returncode == 0 and blood_list_sql_only.stdout == blood_list.stdout and blood_list_sql_only.stderr == blood_list.stderr,
        "blood_sql_only_json_unchanged": blood_json_sql_only.returncode == 0 and blood_json_sql_only.stdout == blood_json.stdout and blood_json_sql_only.stderr == blood_json.stderr,
        "empty_list_exact": up_empty.returncode == blood_empty.returncode and up_empty.stdout == blood_empty.stdout and up_empty.stderr == blood_empty.stderr,
        "empty_json_exact": up_empty_json.returncode == blood_empty_json.returncode and up_empty_json.stdout == blood_empty_json.stdout and up_empty_json.stderr == blood_empty_json.stderr,
    }
    artifact = {
        "proof": "session-sqlite-list-read",
        "upstream_revision": "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9",
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "scenario": "one deterministic mock-provider view-tool session, then session list text/json reads; Blood JSONL directory is moved away before the SQL-only reread",
        "comparisons": comparisons,
        "detail": {
            "upstream_list": {"stdout": up_list.stdout, "stderr": up_list.stderr, "returncode": up_list.returncode},
            "blood_list": {"stdout": blood_list.stdout, "stderr": blood_list.stderr, "returncode": blood_list.returncode},
            "upstream_json": {"stdout": up_json.stdout, "stderr": up_json.stderr, "returncode": up_json.returncode},
            "blood_json": {"stdout": blood_json.stdout, "stderr": blood_json.stderr, "returncode": blood_json.returncode},
            "blood_sql_only_text": {"stdout": blood_list_sql_only.stdout, "stderr": blood_list_sql_only.stderr, "returncode": blood_list_sql_only.returncode},
            "empty": {"upstream_stdout": up_empty.stdout, "blood_stdout": blood_empty.stdout, "upstream_stderr": up_empty.stderr, "blood_stderr": blood_empty.stderr, "returncodes": [up_empty.returncode, blood_empty.returncode], "upstream_json_stdout": up_empty_json.stdout, "blood_json_stdout": blood_empty_json.stdout},
        },
        "documented_normalizations": [
            "The live fixture run only creates realistic tool/session content; deterministic SQL rows with fixed UUIDs, titles, and integer timestamps are then seeded identically into both databases so text and JSON output are compared byte-exactly.",
        ],
        "notes": [
            "The decisive SQL-read check moves Blood's sessions/ JSONL directory away and requires identical text and JSON output.",
            "session last/show/resume still have separate output-shape and typed-message parity gaps and are not claimed here.",
        ],
    }
    artifact["passed"] = all(comparisons.values())
    artifact["passed_comparison_count"] = sum(1 for value in comparisons.values() if value)
    artifact["comparison_count"] = len(comparisons)
    out = pathlib.Path("docs/ux/session-sqlite-list-read-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": artifact["passed"], "comparisons": comparisons, "artifact": str(out)}, indent=2, sort_keys=True))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
