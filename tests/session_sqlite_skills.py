#!/usr/bin/env python3
"""Physical proof for SQL-backed session skill extraction and cards."""
import hashlib
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile

SID = "018f3500-0000-7000-8000-000000000002"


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
    return subprocess.run([binary, "--cwd", str(cwd), "--data-dir", str(data)] + args, cwd=cwd, env=env, capture_output=True, timeout=15, stdin=subprocess.DEVNULL)


def initialize(binary, cwd, data):
    data.mkdir(parents=True, exist_ok=True)
    proc = invoke(binary, cwd, data, ["session", "list"])
    if proc.returncode != 0:
        raise RuntimeError(f"initialization failed for {binary}: {proc.stderr!r}")


def skill_meta(name, description):
    return json.dumps({"file_path": f"crush:{name}/SKILL.md", "resource_type": "skill", "resource_name": name, "resource_description": description}, separators=(",", ":"))


def result_part(call_id, metadata, finished_ms):
    return [{"type": "tool_result", "data": {"tool_call_id": call_id, "name": "view", "content": "<file>\n     1|skill\n</file>\n", "data": "", "mime_type": "", "metadata": metadata, "is_error": False, "finished_at_ms": finished_ms}}, {"type": "finish", "data": {"reason": "stop", "time": 0}}]


def seed(data):
    created = 1798806375
    db = sqlite3.connect(data / "crush.db")
    try:
        # A real beta tool call/card, then alpha and duplicate-beta rows. The
        # unordered insertion verifies upstream's final loaded_at/name sort.
        call_input = json.dumps({"file_path": "crush:beta/SKILL.md"}, separators=(",", ":"))
        rows = [
            ("assistant-beta", "assistant", [{"type": "tool_call", "data": {"id": "skill-beta", "name": "view", "input": call_input, "provider_executed": False, "finished": True, "started_at_ms": created * 1000}}, {"type": "finish", "data": {"reason": "tool_use", "time": created}}], created),
            ("tool-beta", "tool", result_part("skill-beta", skill_meta("beta", "Beta description"), created * 1000), created + 1),
            ("tool-alpha", "tool", result_part("skill-alpha", skill_meta("alpha", "Alpha description"), (created + 2) * 1000), created + 2),
            ("tool-beta-duplicate", "tool", result_part("skill-beta-duplicate", skill_meta("beta", "Duplicate ignored"), (created + 3) * 1000), created + 3),
            ("tool-not-skill", "tool", result_part("not-skill", json.dumps({"file_path": "/tmp/a.txt"}), (created + 4) * 1000), created + 4),
        ]
        for message_id, role, parts, at in rows:
            db.execute(
                "INSERT INTO messages (id,session_id,role,parts,model,provider,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (message_id, SID, role, json.dumps(parts, separators=(",", ":")), "synthetic-model" if role == "assistant" else None, "local" if role == "assistant" else None, at, at),
            )
        db.execute(
            "INSERT INTO sessions (id,title,message_count,prompt_tokens,completion_tokens,cost,updated_at,created_at) VALUES (?,?,?,?,?,?,?,?)",
            (SID, "skills", len(rows), 0, 0, 0.0, created + 5, created),
        )
        db.commit()
    finally:
        db.close()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_skills.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-session-skills-proof-"))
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
    for data in (up_data, blood_data):
        jsonl = data / "sessions"
        if jsonl.exists():
            jsonl.rename(data / "sessions-jsonl-moved-away")

    results = {
        "show_json": (
            invoke(upstream_bin, up_cwd, up_data, ["session", "show", "--json", SID]),
            invoke(blood_bin, blood_cwd, blood_data, ["session", "show", "--json", SID]),
        ),
        "show_human": (
            invoke(upstream_bin, up_cwd, up_data, ["session", "show", SID]),
            invoke(blood_bin, blood_cwd, blood_data, ["session", "show", SID]),
        ),
        "last_json": (
            invoke(upstream_bin, up_cwd, up_data, ["session", "last", "--json"]),
            invoke(blood_bin, blood_cwd, blood_data, ["session", "last", "--json"]),
        ),
    }
    comparisons = {}
    for name, (up, blood) in results.items():
        comparisons[f"{name}_returncode_zero"] = up.returncode == blood.returncode == 0
        comparisons[f"{name}_stdout_stderr_exact"] = up.stdout == blood.stdout and up.stderr == blood.stderr
    payload = json.loads(results["show_json"][0].stdout)
    comparisons["skills_sorted_unique_exact"] = payload["meta"]["skills"] == [
        {"name": "beta", "description": "Beta description", "loaded_at": "2027-01-01T12:26:16Z"},
        {"name": "alpha", "description": "Alpha description", "loaded_at": "2027-01-01T12:26:17Z"},
    ]
    human = results["show_human"][0].stdout.decode("utf-8")
    comparisons["human_skills_line_and_card_exact"] = "Skills: beta (12:26:16 +0000), alpha (12:26:17 +0000)" in human and "    Loaded Skill → beta Beta description" in human

    artifact = {
        "artifact": "docs/ux/session-sqlite-skills-proof-2027-01-01.json",
        "upstream_binary": {"path": upstream_bin, "sha256": sha256(upstream_bin)},
        "blood_binary": {"path": blood_bin, "sha256": sha256(blood_bin)},
        "fixture": {
            "messages": "one real beta view-tool skill card plus alpha and duplicate-beta direct result rows; non-skill metadata ignored",
            "sessions_jsonl": "moved away before every command",
        },
        "comparisons": comparisons,
        "detail": {
            name: {
                "upstream_stdout": up.stdout.decode("utf-8", "replace"),
                "blood_stdout": blood.stdout.decode("utf-8", "replace"),
                "upstream_stderr": up.stderr.decode("utf-8", "replace"),
                "blood_stderr": blood.stderr.decode("utf-8", "replace"),
            }
            for name, (up, blood) in results.items()
        },
        "notes": [
            "This is a scoped physical proof for skill metadata extraction, sorting/deduplication, JSON omission/inclusion, the human Skills row, and the completed skill view card.",
            "Malformed skill XML invocations in user text and non-view skill sources remain separate parity gaps.",
        ],
    }
    artifact["passed_comparison_count"] = sum(1 for value in comparisons.values() if value is True)
    artifact["comparison_count"] = len(comparisons)
    artifact["passed"] = artifact["passed_comparison_count"] == artifact["comparison_count"]
    out = pathlib.Path("docs/ux/session-sqlite-skills-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: artifact[k] for k in ("artifact", "comparisons", "passed")}, indent=2, sort_keys=True))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
