#!/usr/bin/env python3
"""Physical proof for SQL-backed session rename/delete resolution and lifecycle."""
import hashlib
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def invoke(binary, cwd, data, args):
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    return subprocess.run([binary, "--cwd", str(cwd), "--data-dir", str(data)] + args, cwd=cwd, env=env, capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)


def initialize(binary, cwd, data):
    data.mkdir(parents=True, exist_ok=True)
    proc = invoke(binary, cwd, data, ["session", "list"])
    if proc.returncode != 0:
        raise RuntimeError(f"initialization failed for {binary}: {proc.stderr}")


def seed(data):
    rows = [
        ("018f2000-0000-7000-8000-000000000001", None, "root alpha", 1000, 4000),
        ("018f2000-0000-7000-8000-000000000002", None, "root beta", 1100, 3000),
        ("018f2000-0000-7000-8000-000000000003", "018f2000-0000-7000-8000-000000000001", "alpha child", 1200, 9999),
        ("018f2000-0000-7000-8000-000000000004", "018f2000-0000-7000-8000-000000000003", "alpha grandchild", 1300, 9998),
        ("018f2000-0000-7000-8000-000000000005", "018f2000-0000-7000-8000-000000000002", "beta child", 1400, 2999),
    ]
    db = sqlite3.connect(data / "crush.db")
    try:
        db.executemany(
            "INSERT INTO sessions (id,parent_session_id,title,message_count,prompt_tokens,completion_tokens,cost,updated_at,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            [(row_id, parent, title, 0, 0, 0, 0.0, updated, created) for row_id, parent, title, created, updated in rows],
        )
        for index, (row_id, _parent, _title, created, _updated) in enumerate(rows):
            db.execute(
                "INSERT INTO messages (id,session_id,role,parts,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                (f"message-{index}", row_id, "user", '[{"type":"text","data":{"text":"seed"}}]', created, created),
            )
            db.execute(
                "INSERT INTO files (id,session_id,path,content,version,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                (f"file-{index}", row_id, f"/seed/{index}", "content", 1, created, created),
            )
        db.commit()
    finally:
        db.close()


def dump_rows(data):
    db = sqlite3.connect(data / "crush.db")
    try:
        sessions = sorted(db.execute("SELECT id,parent_session_id,title,message_count,prompt_tokens,completion_tokens,cost,updated_at,created_at,summary_message_id,todos,channel,summary_cut_message_id,prev_summary_message_id,prev_summary_cut_message_id FROM sessions").fetchall())
        sessions = [tuple("<trigger-updated-at>" if index == 7 else value for index, value in enumerate(row)) for row in sessions]
        return {
            "sessions": sessions,
            "messages": sorted(db.execute("SELECT id,session_id,role,parts,created_at,updated_at FROM messages").fetchall()),
            "files": sorted(db.execute("SELECT id,session_id,path,content,version,created_at,updated_at FROM files").fetchall()),
        }
    finally:
        db.close()


def row(data, session_id):
    db = sqlite3.connect(data / "crush.db")
    try:
        return db.execute("SELECT id,title,updated_at FROM sessions WHERE id=?", (session_id,)).fetchone()
    finally:
        db.close()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_mutation.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-session-mutation-proof-"))
    up_cwd = root / "up-cwd"
    blood_cwd = root / "blood-cwd"
    up_cwd.mkdir()
    blood_cwd.mkdir()
    up_data = root / "up-data"
    blood_data = root / "blood-data"
    initialize(upstream_bin, up_cwd, up_data)
    initialize(blood_bin, blood_cwd, blood_data)
    seed(up_data)
    seed(blood_data)
    seeded_list = invoke(upstream_bin, up_cwd, up_data, ["session", "list", "--json"])
    seeded_rows = json.loads(seeded_list.stdout)
    hash_by_uuid = {row["uuid"]: row["id"] for row in seeded_rows}
    beta_hash = hash_by_uuid["018f2000-0000-7000-8000-000000000002"]
    beta_hash_prefix = beta_hash[:8]
    up_beta_before_rename = row(up_data, "018f2000-0000-7000-8000-000000000002")
    blood_beta_before_rename = row(blood_data, "018f2000-0000-7000-8000-000000000002")
    up_child_before_rename = row(up_data, "018f2000-0000-7000-8000-000000000005")
    blood_child_before_rename = row(blood_data, "018f2000-0000-7000-8000-000000000005")

    # Blood's transitional journal is deliberately unavailable for the whole
    # mutation sequence. The commands must therefore resolve and mutate solely
    # through SQLite, just like upstream.
    journal = blood_data / "sessions"
    journal.mkdir(exist_ok=True)
    (journal / "placeholder").write_text("not used\n")
    journal.rename(blood_data / "sessions-jsonl-disabled")

    up_rename = invoke(upstream_bin, up_cwd, up_data, ["session", "rename", beta_hash_prefix, "hello", "world"])
    blood_rename = invoke(blood_bin, blood_cwd, blood_data, ["session", "rename", beta_hash_prefix, "hello", "world"])
    up_rename_json = invoke(upstream_bin, up_cwd, up_data, ["session", "rename", "018f2000-0000-7000-8000-000000000002", "second title", "--json"])
    blood_rename_json = invoke(blood_bin, blood_cwd, blood_data, ["session", "rename", "018f2000-0000-7000-8000-000000000002", "second title", "--json"])
    up_child_rename = invoke(upstream_bin, up_cwd, up_data, ["session", "rename", "018f2000-0000-7000-8000-000000000005", "child renamed"])
    blood_child_rename = invoke(blood_bin, blood_cwd, blood_data, ["session", "rename", "018f2000-0000-7000-8000-000000000005", "child renamed"])

    up_beta_after_rename = row(up_data, "018f2000-0000-7000-8000-000000000002")
    blood_beta_after_rename = row(blood_data, "018f2000-0000-7000-8000-000000000002")
    up_child_after_rename = row(up_data, "018f2000-0000-7000-8000-000000000005")
    blood_child_after_rename = row(blood_data, "018f2000-0000-7000-8000-000000000005")

    up_delete = invoke(upstream_bin, up_cwd, up_data, ["session", "delete", "018f2000-0000-7000-8000-000000000001"])
    blood_delete = invoke(blood_bin, blood_cwd, blood_data, ["session", "delete", "018f2000-0000-7000-8000-000000000001"])
    up_after_alpha = dump_rows(up_data)
    blood_after_alpha = dump_rows(blood_data)

    up_delete_json = invoke(upstream_bin, up_cwd, up_data, ["session", "delete", beta_hash_prefix, "--json"])
    blood_delete_json = invoke(blood_bin, blood_cwd, blood_data, ["session", "delete", beta_hash_prefix, "--json"])
    up_final = dump_rows(up_data)
    blood_final = dump_rows(blood_data)

    comparisons = {
        "rename_returncodes_zero": up_rename.returncode == blood_rename.returncode == 0,
        "rename_stdout_stderr_exact": up_rename.stdout == blood_rename.stdout and up_rename.stderr == blood_rename.stderr,
        "rename_json_returncodes_zero": up_rename_json.returncode == blood_rename_json.returncode == 0,
        "rename_json_stdout_stderr_exact": up_rename_json.stdout == blood_rename_json.stdout and up_rename_json.stderr == blood_rename_json.stderr,
        "direct_child_uuid_rename_exact": up_child_rename.returncode == blood_child_rename.returncode and up_child_rename.stdout == blood_child_rename.stdout and up_child_rename.stderr == blood_child_rename.stderr,
        "rename_preserves_updated_at_exact": up_beta_after_rename[1] == blood_beta_after_rename[1] == "second title" and up_beta_after_rename[2] == up_beta_before_rename[2] and blood_beta_after_rename[2] == blood_beta_before_rename[2],
        "child_rename_preserves_updated_at_exact": up_child_after_rename[1] == blood_child_after_rename[1] == "child renamed" and up_child_after_rename[2] == up_child_before_rename[2] and blood_child_after_rename[2] == blood_child_before_rename[2],
        "delete_returncodes_zero": up_delete.returncode == blood_delete.returncode == 0,
        "delete_stdout_stderr_exact": up_delete.stdout == blood_delete.stdout and up_delete.stderr == blood_delete.stderr,
        "recursive_delete_rows_exact": up_after_alpha == blood_after_alpha,
        "recursive_delete_removes_only_alpha_tree": [row[0] for row in up_after_alpha["sessions"]] == ["018f2000-0000-7000-8000-000000000002", "018f2000-0000-7000-8000-000000000005"] and sorted(row[1] for row in up_after_alpha["messages"]) == ["018f2000-0000-7000-8000-000000000002", "018f2000-0000-7000-8000-000000000005"],
        "delete_json_returncodes_zero": up_delete_json.returncode == blood_delete_json.returncode == 0,
        "delete_json_stdout_stderr_exact": up_delete_json.stdout == blood_delete_json.stdout and up_delete_json.stderr == blood_delete_json.stderr,
        "final_rows_empty_exact": up_final == blood_final == {"sessions": [], "messages": [], "files": []},
    }
    artifact = {
        "proof": "session-sqlite-mutation",
        "upstream_revision": "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9",
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "beta_public_hash": beta_hash,
        "scenario": "identical fixed SQL rows covering two roots, one beta child, and an alpha child+grandchild; Blood's JSONL directory is moved away before public-hash rename, UUID child rename, recursive delete, and JSON delete",
        "comparisons": comparisons,
        "detail": {
            "rename": {"upstream_stdout": up_rename.stdout, "blood_stdout": blood_rename.stdout, "upstream_stderr": up_rename.stderr, "blood_stderr": blood_rename.stderr},
            "rename_json": {"upstream_stdout": up_rename_json.stdout, "blood_stdout": blood_rename_json.stdout, "upstream_stderr": up_rename_json.stderr, "blood_stderr": blood_rename_json.stderr},
            "child_rename": {"upstream_stdout": up_child_rename.stdout, "blood_stdout": blood_child_rename.stdout, "upstream_stderr": up_child_rename.stderr, "blood_stderr": blood_child_rename.stderr},
            "delete": {"upstream_stdout": up_delete.stdout, "blood_stdout": blood_delete.stdout, "upstream_stderr": up_delete.stderr, "blood_stderr": blood_delete.stderr},
            "delete_json": {"upstream_stdout": up_delete_json.stdout, "blood_stdout": blood_delete_json.stdout, "upstream_stderr": up_delete_json.stderr, "blood_stderr": blood_delete_json.stderr},
            "after_alpha": {"upstream": up_after_alpha, "blood": blood_after_alpha},
            "final": {"upstream": up_final, "blood": blood_final},
        },
        "notes": [
            "Session updated_at values are normalized in row dumps because insertion triggers stamp them with wall-clock time; preservation across rename is checked against each side's own pre-rename value. Success output and final row lifecycle are byte/row exact; rich upstream error rendering, ambiguous-prefix diagnostics, deletion reclaim timing, and server-client event publication remain separate parity gaps.",
            "Rename intentionally preserves updated_at because upstream RenameSession writes only title.",
            "The recursive proof includes message and file rows for the requested root plus descendants, matching upstream's one-transaction cleanup order semantically.",
        ],
    }
    artifact["passed"] = all(comparisons.values())
    artifact["passed_comparison_count"] = sum(1 for value in comparisons.values() if value)
    artifact["comparison_count"] = len(comparisons)
    out = pathlib.Path("docs/ux/session-sqlite-mutation-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": artifact["passed"], "comparisons": comparisons, "artifact": str(out)}, indent=2, sort_keys=True))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
