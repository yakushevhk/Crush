#!/usr/bin/env python3
"""Physical proof for SQL-backed human assistant finish banners."""
import hashlib
import importlib.util
import json
import pathlib
import sqlite3
import sys
import tempfile

spec = importlib.util.spec_from_file_location("human_base", pathlib.Path(__file__).with_name("session_sqlite_show_human.py"))
human_base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(human_base)

SID = "018f3600-0000-7000-8000-000000000002"


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def textpart(text):
    return {"type": "text", "data": {"text": text}}


def finish(reason, created, message="", details=""):
    data = {"reason": reason, "time": created}
    if message:
        data["message"] = message
    if details:
        data["details"] = details
    return {"type": "finish", "data": data}


def seed(data):
    created = 1798806375
    db = sqlite3.connect(data / "crush.db")
    cases = [
        ("errfull", [textpart("partial answer"), finish("error", created, "Provider exploded", "line one\nline two")]),
        ("errdefault", [finish("error", created)]),
        ("refuse", [finish("content_filter", created)]),
        ("trunc", [textpart("cut off mid"), finish("max_tokens", created)]),
        ("cancel", [finish("canceled", created)]),
    ]
    for index, (message_id, parts) in enumerate(cases):
        db.execute(
            "INSERT INTO messages (id,session_id,role,parts,model,provider,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (message_id, SID, "assistant", json.dumps(parts, separators=(",", ":")), "m", "local", created + index, created + index),
        )
    db.execute(
        "INSERT INTO sessions (id,title,message_count,prompt_tokens,completion_tokens,cost,updated_at,created_at) VALUES (?,?,?,?,?,?,?,?)",
        (SID, "finish", len(cases), 0, 0, 0.0, created + 10, created),
    )
    db.commit()
    db.close()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_show_human_finish.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-human-finish-proof-"))
    up_cwd = root / "up-cwd"
    blood_cwd = root / "blood-cwd"
    up_cwd.mkdir()
    blood_cwd.mkdir()
    up_data = root / "up-data"
    blood_data = root / "blood-data"
    human_base.initialize(upstream_bin, up_cwd, up_data)
    human_base.initialize(blood_bin, blood_cwd, blood_data)
    seed(up_data)
    seed(blood_data)
    for data in (up_data, blood_data):
        jsonl = data / "sessions"
        if jsonl.exists():
            jsonl.rename(data / "sessions-jsonl-moved-away")
    results = {
        "show": (
            human_base.invoke(upstream_bin, up_cwd, up_data, ["session", "show", SID]),
            human_base.invoke(blood_bin, blood_cwd, blood_data, ["session", "show", SID]),
        ),
        "last": (
            human_base.invoke(upstream_bin, up_cwd, up_data, ["session", "last"]),
            human_base.invoke(blood_bin, blood_cwd, blood_data, ["session", "last"]),
        ),
    }
    comparisons = {}
    for name, (up, blood) in results.items():
        comparisons[f"{name}_returncode_zero"] = up.returncode == blood.returncode == 0
        comparisons[f"{name}_stdout_stderr_exact"] = up.stdout == blood.stdout and up.stderr == blood.stderr
    out_text = results["show"][0].stdout.decode()
    comparisons["error_custom_title_details_exact"] = " ERROR  Provider exploded" in out_text and "  line one" in out_text and "  line two" in out_text
    comparisons["error_empty_finish_renders_tag"] = " ERROR  \n" in out_text
    comparisons["refusal_default_copy_exact"] = " REFUSED  Model refused to continue" in out_text and "The provider's safety classifier" in out_text
    comparisons["truncation_default_copy_exact"] = " TRUNCATED  Response cut off at the token limit" in out_text and "Raise the" in out_text
    comparisons["canceled_without_tools_exact"] = "\n  Canceled\n" in out_text
    artifact = {
        "artifact": "docs/ux/session-sqlite-show-human-finish-proof-2027-01-01.json",
        "upstream_binary": {"path": upstream_bin, "sha256": sha256(upstream_bin)},
        "blood_binary": {"path": blood_bin, "sha256": sha256(blood_bin)},
        "fixture": "typed SQL assistant finish parts only; transitional JSONL moved away before commands; non-TTY fixed 80-column output",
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
            "Scoped physical proof for custom/default ERROR, REFUSED, TRUNCATED, and no-tool canceled banners.",
            "Canceled turns with tool calls, summary-message exceptions, long-title truncation, ANSI/TTY rendering, and error recovery semantics remain separate gaps.",
        ],
    }
    artifact["passed_comparison_count"] = sum(1 for value in comparisons.values() if value is True)
    artifact["comparison_count"] = len(comparisons)
    artifact["passed"] = artifact["passed_comparison_count"] == artifact["comparison_count"]
    out = pathlib.Path("docs/ux/session-sqlite-show-human-finish-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"artifact": artifact["artifact"], "comparisons": comparisons, "passed": artifact["passed"]}, indent=2, sort_keys=True))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
