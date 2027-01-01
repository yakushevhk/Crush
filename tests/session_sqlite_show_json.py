#!/usr/bin/env python3
"""Physical proof for typed SQL-backed session show/last JSON reads."""
import hashlib
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile

ROOT_OLD = "018f3000-0000-7000-8000-000000000001"
ROOT_MAIN = "018f3000-0000-7000-8000-000000000002"
CHILD = "018f3000-0000-7000-8000-000000000003"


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
    db = sqlite3.connect(data / "crush.db")
    try:
        # Insert messages before their session rows. The upstream triggers then
        # have no session row to stamp, leaving deterministic fixed updated_at
        # values for byte-exact output comparisons.
        parts = [
            '[{"type":"text","data":{"text":"x <&>"}},{"type":"finish","data":{"reason":"stop","time":0}}]',
            '[{"type":"tool_call","data":{"id":"filecall_0","name":"view","input":"{\\"file_path\\":\\"a.txt\\"}","provider_executed":false,"finished":true,"started_at_ms":2000000}},{"type":"finish","data":{"reason":"tool_use","time":2000}}]',
            '[{"type":"tool_result","data":{"tool_call_id":"filecall_0","name":"view","content":"<file>\\nalpha\\n</file>\\n","data":"","mime_type":"","metadata":"{}","is_error":false,"finished_at_ms":2000000}},{"type":"finish","data":{"reason":"stop","time":0}}]',
            '[{"type":"text","data":{"text":"done"}},{"type":"finish","data":{"reason":"end_turn","time":2000}}]',
        ]
        roles = ["user", "assistant", "tool", "assistant"]
        for index, (role, part) in enumerate(zip(roles, parts)):
            model = "synthetic-model" if role == "assistant" else None
            provider = "local" if role == "assistant" else None
            db.execute(
                "INSERT INTO messages (id,session_id,role,parts,model,provider,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (f"message-{index}", ROOT_MAIN, role, part, model, provider, 2000, 2000),
            )
        rich_parts = r'[{"type":"reasoning","data":{"thinking":"think","started_at":1999,"finished_at":2000}},{"type":"binary","data":{"Path":"x.bin","MIMEType":"application/octet-stream","Data":"aGVsbG8="}},{"type":"image_url","data":{"url":"https://example.invalid/image","detail":"high"}},{"type":"shell_command","data":{"command":"echo x","output":"x\n","exit_code":0}},{"type":"finish","data":{"reason":"stop","time":2001}}]'
        db.execute(
            "INSERT INTO messages (id,session_id,role,parts,model,provider,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("message-4", ROOT_MAIN, "assistant", rich_parts, "synthetic-model", "local", 2001, 2001),
        )
        db.execute(
            "INSERT INTO messages (id,session_id,role,parts,created_at,updated_at) VALUES (?,?,?,?,?,?)",
            ("child-message", CHILD, "user", '[{"type":"text","data":{"text":"child"}}]', 2100, 2100),
        )
        sessions = [
            (ROOT_OLD, None, "older root", 0, 1, 2, 0.5, 1000, 1000),
            (ROOT_MAIN, None, "show title", 4, 7, 8, 0.25, 3000, 1000),
            (CHILD, ROOT_MAIN, "child newer but hidden", 1, 0, 0, 0.0, 9999, 1100),
        ]
        db.executemany(
            "INSERT INTO sessions (id,parent_session_id,title,message_count,prompt_tokens,completion_tokens,cost,updated_at,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            sessions,
        )
        db.commit()
    finally:
        db.close()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_show_json.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-session-show-proof-"))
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

    journal = blood_data / "sessions"
    journal.mkdir(exist_ok=True)
    (journal / "placeholder").write_text("not used\n")
    journal.rename(blood_data / "sessions-jsonl-disabled")

    list_json = invoke(upstream_bin, up_cwd, up_data, ["session", "list", "--json"])
    rows = json.loads(list_json.stdout)
    hashes = {row["uuid"]: row["id"] for row in rows}
    main_hash = hashes[ROOT_MAIN]
    hash_prefix = main_hash[:8]

    commands = {
        "show_uuid": ["session", "show", ROOT_MAIN, "--json"],
        "show_full_hash": ["session", "show", main_hash, "--json"],
        "show_hash_prefix": ["session", "show", hash_prefix, "--json"],
        "show_direct_child_uuid": ["session", "show", CHILD, "--json"],
        "last": ["session", "last", "--json"],
    }
    results = {}
    for name, args in commands.items():
        results[name] = (
            invoke(upstream_bin, up_cwd, up_data, args),
            invoke(blood_bin, blood_cwd, blood_data, args),
        )

    comparisons = {}
    for name, (up, blood) in results.items():
        comparisons[f"{name}_returncode_zero"] = up.returncode == blood.returncode == 0
        comparisons[f"{name}_stdout_stderr_exact"] = up.stdout == blood.stdout and up.stderr == blood.stderr
    last_payload = json.loads(results["last"][0].stdout)
    comparisons["last_selects_newest_root_not_later_child"] = last_payload["meta"]["uuid"] == ROOT_MAIN
    comparisons["last_preserves_same_second_message_order"] = [row["id"] for row in last_payload["messages"]] == ["message-0", "message-1", "message-2", "message-3", "message-4"]
    comparisons["html_characters_not_escaped"] = "x <&>" in results["show_uuid"][0].stdout and "\\u003c" not in results["show_uuid"][0].stdout and "\\u0026" not in results["show_uuid"][0].stdout
    comparisons["omit_empty_and_internal_fields"] = '"provider_executed"' not in results["show_uuid"][0].stdout and '"finished":true' not in results["show_uuid"][0].stdout and '"metadata"' not in results["show_uuid"][0].stdout and '"time":0' not in results["show_uuid"][0].stdout and '"is_error":false' not in results["show_uuid"][0].stdout
    comparisons["binary_size_is_decoded_bytes"] = '"type":"binary","mime_type":"application/octet-stream","size":5' in results["show_uuid"][0].stdout
    comparisons["reasoning_and_image_fields_exact"] = '"type":"reasoning","thinking":"think","started_at":1999,"finished_at":2000' in results["show_uuid"][0].stdout and '"type":"image_url","url":"https://example.invalid/image","detail":"high"' in results["show_uuid"][0].stdout
    comparisons["shell_command_maps_to_unknown_part"] = '"type":"unknown"' in results["show_uuid"][0].stdout

    for data in (up_data, blood_data):
        db = sqlite3.connect(data / "crush.db")
        try:
            db.execute(
                "INSERT INTO messages (id,session_id,role,parts,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                ("malformed-message", ROOT_MAIN, "user", "not-json", 2002, 2002),
            )
            db.commit()
        finally:
            db.close()
    malformed_results = (
        invoke(upstream_bin, up_cwd, up_data, ["session", "last", "--json"]),
        invoke(blood_bin, blood_cwd, blood_data, ["session", "last", "--json"]),
    )
    comparisons["malformed_parts_fail_nonzero_both"] = malformed_results[0].returncode != 0 and malformed_results[1].returncode != 0

    artifact = {
        "proof": "session-sqlite-show-json",
        "upstream_revision": "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9",
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "scenario": "deterministic SQL rows with fixed UUIDs/timestamps, nullable model/provider fields, one root older than the selected root, one later child that must not win last, four same-second messages, HTML-sensitive text, and tool metadata/internal fields; Blood JSONL is moved away before every command",
        "comparisons": comparisons,
        "detail": {
            name: {
                "upstream_stdout": up.stdout,
                "blood_stdout": blood.stdout,
                "upstream_stderr": up.stderr,
                "blood_stderr": blood.stderr,
                "returncodes": [up.returncode, blood.returncode],
            }
            for name, (up, blood) in results.items()
        },
        "malformed_detail": {"upstream_returncode": malformed_results[0].returncode, "blood_returncode": malformed_results[1].returncode, "upstream_stderr": malformed_results[0].stderr, "blood_stderr": malformed_results[1].stderr},
        "notes": [
            "This proof covers the JSON output path only. Human session show/last rendering, pager behavior, skills extraction, and rich unknown/part-type breadth remain separate parity gaps.",
            "Messages deliberately share created_at to exercise the upstream ORDER BY created_at behavior in ties.",
        ],
    }
    artifact["passed"] = all(comparisons.values())
    artifact["passed_comparison_count"] = sum(1 for value in comparisons.values() if value)
    artifact["comparison_count"] = len(comparisons)
    out = pathlib.Path("docs/ux/session-sqlite-show-json-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": artifact["passed"], "comparisons": comparisons, "artifact": str(out)}, indent=2, sort_keys=True))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
