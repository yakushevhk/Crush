#!/usr/bin/env python3
"""Paired SQL-only synthetic edit/test/resume proof for upstream and Blood.

Each run executes the deterministic clean-repo edit/test/resume scenario with
CRUSH_SQL_ONLY_RESUME=1. For Blood that moves the transitional JSONL directory
away before discovery/resume, so the resumed provider transcript can only come
from the upstream-shaped SQLite database. No real provider, repository content,
credential, or user data is used.
"""
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys

UPSTREAM_REVISION = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_scenario(binary):
    env = os.environ.copy()
    env["CRUSH_SQL_ONLY_RESUME"] = "1"
    env["CRUSH_SQL_CONTINUE_RUN"] = "1"
    proc = subprocess.run(
        [sys.executable, "tests/mock_edit_test_resume.py", binary],
        cwd=pathlib.Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        timeout=150,
    )
    if proc.returncode not in (0, 1):
        raise RuntimeError(f"scenario harness failed for {binary}: {proc.stderr.decode('utf-8', 'replace')[-2000:]}")
    try:
        return json.loads(proc.stdout)
    except Exception as exc:
        raise RuntimeError(f"scenario emitted non-json output for {binary}: {exc}; {proc.stdout[-1000:]!r}; {proc.stderr[-1000:]!r}")


def canonical_json(value):
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    text = re.sub(r"/tmp/crush-synthetic-[^/]+/project", "<PROJECT>", text)
    text = re.sub(r"Ran 1 test in [0-9.]+s", "Ran 1 test in <TIME>s", text)
    text = re.sub(r"Today's date: [0-9]{2}/[0-9]{2}/[0-9]{4}", "Today's date: <DATE>", text)
    return text


def canonical_requests(report):
    return [canonical_json(request["body"]) for request in report["raw"]["provider_requests"]]


def first_difference(left, right):
    if left == right:
        return None
    at = 0
    limit = min(len(left), len(right))
    while at < limit and left[at] == right[at]:
        at += 1
    return {
        "index": at,
        "upstream": left[at:at + 500],
        "blood": right[at:at + 500],
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: mock_edit_test_resume_sql.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    upstream = run_scenario(upstream_bin)
    blood = run_scenario(blood_bin)
    upstream_requests = canonical_requests(upstream)
    blood_requests = canonical_requests(blood)
    comparisons = {
        "upstream_scenario_passes": upstream["passed"] is True,
        "blood_scenario_passes": blood["passed"] is True,
        "same_check_names_and_values": upstream["checks"] == blood["checks"],
        "same_provider_request_count": len(upstream_requests) == len(blood_requests) == 7,
        "same_agent_request_count": upstream["raw"]["provider_agent_request_count"] == blood["raw"]["provider_agent_request_count"] == 6,
        "same_provider_role_sequences": upstream["raw"]["provider_message_roles"] == blood["raw"]["provider_message_roles"],
        "all_canonical_request_bodies_exact": upstream_requests == blood_requests,
        "resume_request_contains_prior_answer": len(upstream_requests) == 7 and "edit-test-complete" in upstream_requests[-2] and "edit-test-complete" in blood_requests[-2],
        "continue_request_is_last_and_contains_resume_answer": "resume-complete" in upstream_requests[-1] and "resume-complete" in blood_requests[-1],
        "resume_prompt_is_penultimate_user_message": upstream["raw"]["provider_message_roles"][-2][-1] == blood["raw"]["provider_message_roles"][-2][-1] == "user" and "confirm the prior fix" in upstream_requests[-2] and "confirm the prior fix" in blood_requests[-2],
        "continue_prompt_is_last_user_message": upstream["raw"]["provider_message_roles"][-1][-1] == blood["raw"]["provider_message_roles"][-1][-1] == "user" and "confirm continuation" in upstream_requests[-1] and "confirm continuation" in blood_requests[-1],
        "both_final_answers_exact": "edit-test-complete" in upstream["raw"]["first"]["stdout"] and "edit-test-complete" in blood["raw"]["first"]["stdout"] and "resume-complete" in upstream["raw"]["second"]["stdout"] and "resume-complete" in blood["raw"]["second"]["stdout"] and "continue-complete" in upstream["raw"]["third"]["stdout"] and "continue-complete" in blood["raw"]["third"]["stdout"],
    }
    differences = []
    if len(upstream_requests) == len(blood_requests):
        for index, (left, right) in enumerate(zip(upstream_requests, blood_requests)):
            diff = first_difference(left, right)
            if diff is not None:
                differences.append({"request_index": index, **diff})
    artifact = {
        "artifact": "docs/ux/mock-edit-test-resume-sql-proof-2027-01-01.json",
        "upstream_revision": UPSTREAM_REVISION,
        "upstream_binary": {"path": upstream_bin, "sha256": sha256(upstream_bin)},
        "blood_binary": {"path": blood_bin, "sha256": sha256(blood_bin)},
        "scenario": {
            "provider": "deterministic loopback OpenAI-compatible mock; partial SSE tool input chunks; no network or credentials",
            "project": "clean synthetic Python unittest project",
            "steps": "view -> edit -> bash unittest -> final answer, then --session resume -> final answer, then --continue resume -> final answer",
            "sql_only": "CRUSH_SQL_ONLY_RESUME=1 plus CRUSH_SQL_CONTINUE_RUN=1 move Blood's transitional JSONL sessions directory away before both --session and --continue resume",
            "canonical_masks": ["temporary project path", "unittest fractional duration", "current date"],
        },
        "comparisons": comparisons,
        "wire_differences": differences,
        "role_sequences": {
            "upstream": upstream["raw"]["provider_message_roles"],
            "blood": blood["raw"]["provider_message_roles"],
        },
        "raw_reports": {"upstream": upstream, "blood": blood},
        "notes": [
            "This is a scoped physical SQL-read proof for the deterministic simple text/view/edit/bash transcript shape.",
            "Compaction checkpoints, reasoning signatures, binary attachments, hidden/context breadth, shell-command/subagent replay, interactive TUI reopening, and full sqlc service semantics remain disclosed gaps.",
        ],
    }
    artifact["passed_comparison_count"] = sum(1 for value in comparisons.values() if value is True)
    artifact["comparison_count"] = len(comparisons)
    artifact["passed"] = artifact["passed_comparison_count"] == artifact["comparison_count"]
    out = pathlib.Path("docs/ux/mock-edit-test-resume-sql-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"artifact": artifact["artifact"], "comparisons": comparisons, "wire_differences": differences, "passed": artifact["passed"]}, indent=2, sort_keys=True))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
