#!/usr/bin/env python3
"""Paired proof that shutdown-cancelled late titles never overwrite a user rename."""
import json
import os
import pathlib
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_session_title_rename as title_rename
from session_sqlite_live_lifecycle import normalized_rows
from tui_main_editor_cursor import capture_sgr

UPSTREAM_SHA = title_rename.UPSTREAM_SHA


def wait_process_exit(pid, timeout=6):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pid is None or not pathlib.Path(f"/proc/{pid}").exists():
            return True
        time.sleep(0.03)
    return False


def run_side(binary, side, root, out_dir):
    server = ThreadingHTTPServer(("127.0.0.1", 0), title_rename.TitleHandler)
    server.daemon_threads = True
    server.title_state = {"lock": threading.Lock(), "payloads": [], "release": threading.Event(), "title_release": threading.Event(), "main_started": 0.0}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    shutil.rmtree(root / "project", ignore_errors=True)
    project = bp.make_project(root, server.server_port)
    data = root / f"data-{side}"
    data.mkdir()
    result = {"side": side, "checks": {}}
    session = ""
    pid = None
    try:
        session, pid = bp.launch(binary, side, project, data, 140, 30, f"titlecancel{side}", global_data=root / f"global-{side}")
        result["checks"]["initial_ready"] = bp.wait_text(session, "NORMAL", timeout=8)[0]
        bp.type_prompt(session, "titleprobe")
        result["checks"]["provider_requests_started"] = title_rename.wait_payload_count(server.title_state, 2, timeout=6)
        result["checks"]["partial_main_visible"] = bp.wait_token(session, "partial-main", timeout=5)[0]
        bp.send(session, "C-s")
        time.sleep(0.35)
        bp.send(session, "C-r")
        time.sleep(0.2)
        bp.send(session, "X")
        time.sleep(0.08)
        bp.send(session, "Enter")
        time.sleep(0.3)
        bp.send(session, "Escape")
        time.sleep(0.25)
        result["pre_cancel_raw"] = capture_sgr(session, out_dir / f"{side}-pre-cancel.sgr.txt")
        result["checks"]["rename_visible_before_cancel"] = "New SessionX" in result["pre_cancel_raw"]
        if pid is not None:
            os.kill(pid, signal.SIGINT)
        result["checks"]["process_exits_after_sigint"] = wait_process_exit(pid, timeout=6)
        time.sleep(0.35)
        result["rows"] = title_rename.session_rows(data)
        result["messages"] = normalized_rows(data / "crush.db", project) if (data / "crush.db").exists() else []
        with server.title_state["lock"]:
            result["payloads"] = list(server.title_state["payloads"])
        kinds = sorted("agent" if payload.get("tools") else "title" for payload in result["payloads"])
        result["checks"]["one_title_one_agent_request"] = kinds == ["agent", "title"]
        if result["rows"]:
            row = result["rows"][0]
            result["checks"]["user_rename_survives_title_cancellation"] = row["title"] == "New SessionX"
            result["checks"]["generated_title_not_written"] = row["title"] != "synthetic-title"
            result["checks"]["cancelled_title_contributes_zero_usage"] = row["prompt_tokens"] == 0 and row["completion_tokens"] == 0
        result["checks"]["run_passed"] = all(value for key, value in result["checks"].items() if key != "run_passed")
        return result
    finally:
        server.title_state["title_release"].set()
        server.title_state["release"].set()
        if session:
            subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown()
        server.server_close()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_session_title_rename_cancel.py UPSTREAM_BIN BLOOD_BIN")
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix="tui-title-rename-cancel-proof-"))
    out_dir = pathlib.Path("docs/ux/tui-session-title-rename-cancel")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    try:
        upstream = run_side(upstream_bin, "upstream", root, out_dir)
        blood = run_side(blood_bin, "blood", root, out_dir)
        upstream["project_marker"] = root / "project"
        blood["project_marker"] = root / "project"
        checks = {
            "upstream_run_passed": upstream["checks"].get("run_passed") is True,
            "blood_run_passed": blood["checks"].get("run_passed") is True,
            "final_sql_rows_exact": title_rename.compare_rows(upstream["rows"], blood["rows"]),
            "normalized_sql_messages_exact": upstream["messages"] == blood["messages"],
            "provider_payloads_exact": title_rename.compare_payloads(upstream, blood),
        }
        artifact = {
            "artifact": "docs/ux/tui-session-title-rename-cancel-proof-2027-01-02.json",
            "suite": "tui_session_title_rename_cancel",
            "upstream_sha": UPSTREAM_SHA,
            "upstream_binary": {"path": str(upstream_bin), "sha256": title_rename.sha256(upstream_bin)},
            "blood_binary": {"path": str(blood_bin), "sha256": title_rename.sha256(blood_bin)},
            "fixture": "fullscreen tmux 140x30 deterministic loopback; title and main responses are held, the user renames the session, then SIGINT cancels the turn before either response completes",
            "checks": checks,
            "upstream_checks": upstream["checks"],
            "blood_checks": blood["checks"],
            "rows": {"upstream": upstream["rows"], "blood": blood["rows"]},
            "messages": {"upstream": upstream["messages"], "blood": blood["messages"]},
            "scope": "Interactive shutdown cancellation during delayed title generation after a user rename. Proves upstream userTitle protection in the cancellation/fallback path: the late canceled title neither overwrites the rename nor writes the generated title or utility usage. Compares per-side behavior, exact final session rows, normalized SQL messages, and provider payload multisets.",
            "known_gaps": ["exact tmux exit status is covered by non-interactive signal proofs, session-switch abandonment, shell-generated title replacement, and pixel parity remain open"],
        }
        artifact["passed_check_count"] = sum(1 for value in checks.values() if value is True)
        artifact["check_count"] = len(checks)
        artifact["passed"] = artifact["passed_check_count"] == artifact["check_count"]
        out = pathlib.Path("docs/ux/tui-session-title-rename-cancel-proof-2027-01-02.json")
        out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"artifact": artifact["artifact"], "checks": checks, "passed": artifact["passed"], "rows": artifact["rows"], "upstream_checks": upstream["checks"], "blood_checks": blood["checks"]}, indent=2, sort_keys=True))
        return 0 if artifact["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
