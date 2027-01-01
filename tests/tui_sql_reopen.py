#!/usr/bin/env python3
"""Paired physical proof for interactive SQL-only restart/continue reopening."""
import hashlib
import json
import pathlib
import shutil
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

UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def reset_bench_state():
    bp.BenchHandler.request_count = 0
    bp.BenchHandler.agent_count = 0
    bp.BenchHandler.request_models = []
    bp.BenchHandler.compaction_payloads = []
    bp.BenchHandler.chat_payloads = []
    bp.BenchHandler.close_times = {}
    bp.BenchHandler.drop_attempts = {}
    bp.BenchHandler.retry_attempt_times = {}
    bp.BenchHandler.tool_prompt_delays = {}


def content_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


def run_side(binary, side, root, out_dir):
    reset_bench_state()
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = bp.make_project(root / f"project-{side}", server.server_port)
    data = root / f"data-{side}"
    data.mkdir()
    result = {"side": side, "checks": {}}
    session = ""
    try:
        session, _pid = bp.launch(binary, side, project, data, 100, 30, f"sqlreopen1{side}", global_data=root / f"global-{side}")
        result["checks"]["initial_ready"] = bp.wait_text(session, "NORMAL", timeout=8)[0]
        bp.type_prompt(session, "streamone")
        result["checks"]["first_turn_complete"] = bp.wait_token(session, "stream-token-one", timeout=7)[0]
        result["checks"]["first_idle"] = bp.wait_idle(session, timeout=5)
        time.sleep(0.45)
        result["initial_raw"] = capture_sgr(session, out_dir / f"{side}-initial.sgr.txt")
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.25)

        moved_jsonl = False
        if side == "blood":
            jsonl = data / "sessions"
            moved = data / "sessions-jsonl-moved-away"
            if moved.exists():
                shutil.rmtree(moved)
            if jsonl.exists():
                jsonl.rename(moved)
                moved_jsonl = True
        result["checks"]["blood_jsonl_moved_before_reopen"] = moved_jsonl if side == "blood" else True

        session, _pid = bp.launch(binary, side, project, data, 100, 30, f"sqlreopen2{side}", global_data=root / f"global-{side}", extra_args="--continue")
        result["checks"]["reopen_ready"] = bp.wait_text(session, "NORMAL", timeout=8)[0]
        result["checks"]["reopen_transcript_visible"] = bp.wait_token(session, "stream-token-one", timeout=6)[0]
        time.sleep(0.35)
        result["reopen_raw"] = capture_sgr(session, out_dir / f"{side}-reopen.sgr.txt")
        result["checks"]["blood_jsonl_still_absent_at_reopen"] = not (data / "sessions").exists() if side == "blood" else True

        bp.type_prompt(session, "streamtwo")
        result["checks"]["second_turn_complete"] = bp.wait_token(session, "stream-token-two", timeout=7)[0]
        result["checks"]["second_idle"] = bp.wait_idle(session, timeout=5)
        time.sleep(0.45)
        result["final_raw"] = capture_sgr(session, out_dir / f"{side}-final.sgr.txt")
        with bp.BenchHandler.lock:
            payloads = list(bp.BenchHandler.chat_payloads)
        agent_payloads = [payload for payload in payloads if payload.get("tools")]
        result["agent_request_count"] = len(agent_payloads)
        result["checks"]["two_agent_requests"] = len(agent_payloads) == 2
        if len(agent_payloads) >= 2:
            second = agent_payloads[1]
            roles = [message.get("role", "") for message in second.get("messages", [])]
            texts = [content_text(message.get("content", "")) for message in second.get("messages", [])]
            result["second_roles"] = roles
            result["checks"]["second_request_replays_first_user"] = any(text.strip() == "streamone" for text in texts)
            result["checks"]["second_request_replays_first_assistant"] = any("stream-token-one" in text for text in texts)
            result["checks"]["second_request_latest_prompt"] = bool(texts and texts[-1].strip() == "streamtwo")
            result["checks"]["second_request_role_sequence"] = roles[-3:] == ["user", "assistant", "user"]
        result["checks"]["run_passed"] = all(value for key, value in result["checks"].items() if key != "run_passed")
        return result
    finally:
        if session:
            subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown()
        server.server_close()


def compare_captures(upstream, blood):
    comparisons = {}
    details = {}
    for stage in ("initial", "reopen", "final"):
        up_lines = upstream[f"{stage}_raw"].splitlines()
        blood_lines = blood[f"{stage}_raw"].splitlines()
        detail = compare_sgr_lines(up_lines, blood_lines, canonical=True, normalize_placeholders=True)
        details[stage] = detail
        comparisons[f"{stage}_cell_sgr_exact"] = detail["rows"] == 0 and detail["cells"] == 0
    return comparisons, details


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_sql_reopen.py UPSTREAM_BIN BLOOD_BIN")
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix="tui-sql-reopen-proof-"))
    out_dir = pathlib.Path("docs/ux/tui-sql-reopen")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    try:
        upstream = run_side(upstream_bin, "upstream", root, out_dir)
        blood = run_side(blood_bin, "blood", root, out_dir)
        comparisons, capture_details = compare_captures(upstream, blood)
        checks = {
            "upstream_run_passed": upstream["checks"].get("run_passed") is True,
            "blood_run_passed": blood["checks"].get("run_passed") is True,
            **comparisons,
        }
        artifact = {
            "artifact": "docs/ux/tui-sql-reopen-proof-2027-01-01.json",
            "suite": "tui_sql_reopen",
            "upstream_sha": UPSTREAM_SHA,
            "upstream_binary": {"path": str(upstream_bin), "sha256": sha256(upstream_bin)},
            "blood_binary": {"path": str(blood_bin), "sha256": sha256(blood_bin)},
            "fixture": "fullscreen tmux 100x30 deterministic loopback streamone restart --continue streamtwo; Blood transitional JSONL directory moved away before reopen",
            "checks": checks,
            "upstream_checks": upstream["checks"],
            "blood_checks": blood["checks"],
            "second_roles": {"upstream": upstream.get("second_roles", []), "blood": blood.get("second_roles", [])},
            "capture_details": capture_details,
            "notes": [
                "Cell+SGR equality is canonical terminal-cell evidence, not pixel parity.",
                "Scoped to simple text-only streaming sessions. Compaction, rich attachments, shell/subagent cards, long history truncation, and session-picker reopen breadth remain separate gaps.",
            ],
        }
        artifact["passed_check_count"] = sum(1 for value in checks.values() if value is True)
        artifact["check_count"] = len(checks)
        artifact["passed"] = artifact["passed_check_count"] == artifact["check_count"]
        out = pathlib.Path("docs/ux/tui-sql-reopen-proof-2027-01-01.json")
        out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"artifact": artifact["artifact"], "checks": checks, "passed": artifact["passed"]}, indent=2, sort_keys=True))
        return 0 if artifact["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
