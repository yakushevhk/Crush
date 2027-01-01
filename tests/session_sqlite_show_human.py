#!/usr/bin/env python3
"""Physical proof for SQL-backed human session show/last rendering."""
import hashlib
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile

ROOT_MAIN = "018f3100-0000-7000-8000-000000000002"
CHILD = "018f3100-0000-7000-8000-000000000003"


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


def seed(data):
    db = sqlite3.connect(data / "crush.db")
    try:
        # Messages are inserted before sessions so upstream update triggers do
        # not overwrite the deterministic session timestamps.
        created = 1798806375
        parts = [
            '[{"type":"text","data":{"text":"x"}},{"type":"finish","data":{"reason":"stop","time":0}}]',
            '[{"type":"tool_call","data":{"id":"filecall_0","name":"view","input":"{\\"file_path\\":\\"a.txt\\"}","provider_executed":false,"finished":true,"started_at_ms":1798806375780}},{"type":"finish","data":{"reason":"tool_use","time":1798806375}}]',
            '[{"type":"tool_result","data":{"tool_call_id":"filecall_0","name":"view","content":"<file>\\n     1|alpha\\n     2|beta\\n     3|gamma\\n     4|\\n</file>\\n","data":"","mime_type":"","metadata":"{\\"file_path\\":\\"/tmp/project/a.txt\\"}","is_error":false,"finished_at_ms":1798806375780}},{"type":"finish","data":{"reason":"stop","time":0}}]',
            '[{"type":"text","data":{"text":"done"}},{"type":"finish","data":{"reason":"end_turn","time":1798806375}}]',
        ]
        roles = ["user", "assistant", "tool", "assistant"]
        for index, (role, part) in enumerate(zip(roles, parts)):
            model = "synthetic-model" if role == "assistant" else None
            provider = "local" if role == "assistant" else None
            db.execute(
                "INSERT INTO messages (id,session_id,role,parts,model,provider,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (f"message-{index}", ROOT_MAIN, role, part, model, provider, created, created),
            )
        rich_texts = [
            ("message-4", "user", "one\ntwo\n\nthree", 1),
            ("message-5", "user", "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma", 2),
            ("message-6", "assistant", "alpha beta gamma delta epsilon zeta\neta theta iota kappa lambda mu nu xi", 3),
            ("message-7", "assistant", "# Heading\n\n## Subheading\n\n1. first\n2. second\n\n> quoted text\n> continued\n\n```python\ndef x():\n    return 1\n```\n\n[label](https://example.invalid/x) and ~~gone~~ and *em*\n\n---\n\n- [ ] todo\n- [x] done", 4),
        ]
        for message_id, role, text, offset in rich_texts:
            part = json.dumps([
                {"type": "text", "data": {"text": text}},
                {"type": "finish", "data": {"reason": "end_turn" if role == "assistant" else "stop", "time": created + offset}},
            ], separators=(",", ":"))
            db.execute(
                "INSERT INTO messages (id,session_id,role,parts,model,provider,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (message_id, ROOT_MAIN, role, part, "synthetic-model" if role == "assistant" else None, "local" if role == "assistant" else None, created + offset, created + offset),
            )
        db.execute(
            "INSERT INTO sessions (id,parent_session_id,title,message_count,prompt_tokens,completion_tokens,cost,updated_at,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (ROOT_MAIN, None, "done", 8, 7, 8, 0.25, 1798806376, created),
        )
        db.execute(
            "INSERT INTO sessions (id,parent_session_id,title,message_count,prompt_tokens,completion_tokens,cost,updated_at,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (CHILD, ROOT_MAIN, "child", 0, 0, 0, 0.0, 1798806377, created + 1),
        )
        db.commit()
    finally:
        db.close()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_show_human.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-session-human-proof-"))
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
        "show_uuid": (
            invoke(upstream_bin, up_cwd, up_data, ["session", "show", ROOT_MAIN]),
            invoke(blood_bin, blood_cwd, blood_data, ["session", "show", ROOT_MAIN]),
        ),
        "last": (
            invoke(upstream_bin, up_cwd, up_data, ["session", "last"]),
            invoke(blood_bin, blood_cwd, blood_data, ["session", "last"]),
        ),
    }
    comparisons = {}
    for name, (up, blood) in results.items():
        comparisons[f"{name}_returncode_zero"] = up.returncode == blood.returncode == 0
        comparisons[f"{name}_stdout_stderr_exact"] = up.stdout == blood.stdout and up.stderr == blood.stderr
    up_lines = results["show_uuid"][0].stdout.decode("utf-8").splitlines()
    comparisons["user_line_padded_to_80_cells"] = len(up_lines[5]) == 80 and up_lines[5].startswith("│ x")
    comparisons["view_numbered_lines_exact_shape"] = up_lines[9].startswith("     1   alpha") and len(up_lines[9]) == 80
    comparisons["assistant_line_padded_to_80_cells"] = up_lines[13].startswith("  done") and len(up_lines[13]) == 80
    comparisons["multiline_blank_markdown_and_wrapping_exact"] = any(line.startswith("│") and len(line) == 80 and set(line[1:]) == {" "} for line in up_lines) and any(line.startswith("│ omicron pi rho sigma") for line in up_lines)
    comparisons["headings_lists_quote_code_link_rule_tasks_exact"] = any(line.startswith("   Heading") for line in up_lines) and any(line.startswith("  1. first") for line in up_lines) and any(line.startswith("  │ quoted text continued") for line in up_lines) and any(line.startswith("    def x():") for line in up_lines) and any(line.startswith("  label https://example.invalid/x and gone and em") for line in up_lines) and any(line.startswith("  --------") for line in up_lines) and any(line.startswith("  [✓] done") for line in up_lines)

    artifact = {
        "artifact": "docs/ux/session-sqlite-show-human-proof-2027-01-01.json",
        "upstream_binary": {"path": upstream_bin, "sha256": sha256(upstream_bin)},
        "blood_binary": {"path": blood_bin, "sha256": sha256(blood_bin)},
        "fixture": {
            "terminal": "stdout captured through pipes; upstream therefore uses its fixed 80-column fallback and strips ANSI",
            "messages": "user plain/multiline/wrapped text, completed view tool with numbered file output, assistant plain/softwrapped text, and measured markdown headings/lists/quotes/code/links/rules/tasks",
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
            "This is a scoped physical proof of the deterministic plain-text/view-card fixture, not full human session rendering parity.",
            "TTY width detection, pager behavior, local timezone conversion, remaining rich markdown/Glamour constructs, skills rows, reasoning/error banners, attachments, hidden/context handling, shell/subagent cards, and non-view specialized tool renderers remain separate parity gaps.",
        ],
    }
    artifact["passed_comparison_count"] = sum(1 for value in comparisons.values() if value is True)
    artifact["comparison_count"] = len(comparisons)
    artifact["passed"] = artifact["passed_comparison_count"] == artifact["comparison_count"]
    out = pathlib.Path("docs/ux/session-sqlite-show-human-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: artifact[k] for k in ("artifact", "comparisons", "passed")}, indent=2, sort_keys=True))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
