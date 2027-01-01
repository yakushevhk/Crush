#!/usr/bin/env python3
"""Paired physical proof that crush.db initialization honors migrate.lock."""
import fcntl
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import coder_file_tool_wire as ft


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def one_run(binary, base, port):
    ft.FileToolHandler.chat_payloads = []
    ft.FileToolHandler.tool_name = "view"
    ft.FileToolHandler.tool_args = {"file_path": "a.txt"}
    ft.FileToolHandler.tool_chain = []
    project = bp.make_project(base, port)
    (project / "a.txt").write_text("alpha\n")
    data = base / "data"
    data.mkdir()
    lock_file = open(data / "migrate.lock", "w")
    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    proc = subprocess.Popen([binary, "--cwd", str(project), "--data-dir", str(data), "run", "-q", "x"], cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL)
    time.sleep(0.5)
    running_while_locked = proc.poll() is None
    db_absent_while_locked = not (data / "crush.db").exists()
    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
    lock_file.close()
    try:
        stdout, stderr = proc.communicate(timeout=12)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
    return {
        "running_while_locked": running_while_locked,
        "db_absent_while_locked": db_absent_while_locked,
        "returncode": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "db_exists_after_release": (data / "crush.db").exists(),
        "gitignore_exact": (data / ".gitignore").read_bytes() == b"*\n" if (data / ".gitignore").exists() else False,
        "migrate_lock_exists": (data / "migrate.lock").exists(),
    }


def one_relock_run(binary, base):
    project = base / "project"
    data = base / "data"
    lock_file = open(data / "migrate.lock", "w")
    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    proc = subprocess.Popen([binary, "--cwd", str(project), "--data-dir", str(data), "run", "-q", "x"], cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL)
    time.sleep(0.5)
    running_while_locked = proc.poll() is None
    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
    lock_file.close()
    try:
        stdout, stderr = proc.communicate(timeout=12)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
    return {
        "running_while_locked": running_while_locked,
        "returncode": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
    }


def one_timeout_run(binary, base, port):
    ft.FileToolHandler.chat_payloads = []
    ft.FileToolHandler.tool_name = "view"
    ft.FileToolHandler.tool_args = {"file_path": "a.txt"}
    ft.FileToolHandler.tool_chain = []
    project = bp.make_project(base, port)
    (project / "a.txt").write_text("alpha\n")
    data = base / "data"
    data.mkdir()
    lock_file = open(data / "migrate.lock", "w")
    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    started = time.monotonic()
    proc = subprocess.Popen([binary, "--cwd", str(project), "--data-dir", str(data), "run", "-q", "x"], cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL)
    try:
        stdout, stderr = proc.communicate(timeout=18)
        timed_out_waiting = False
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        timed_out_waiting = True
    elapsed = time.monotonic() - started
    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
    lock_file.close()
    return {
        "elapsed_seconds": elapsed,
        "hung_past_18_seconds": timed_out_waiting,
        "returncode": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "db_exists": (data / "crush.db").exists(),
    }


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_migration_lock.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-session-lock-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), ft.FileToolHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        upstream = one_run(upstream_bin, root / "up", server.server_port)
        blood = one_run(blood_bin, root / "bl", server.server_port)
        upstream_relock = one_relock_run(upstream_bin, root / "up")
        blood_relock = one_relock_run(blood_bin, root / "bl")
        upstream_timeout = one_timeout_run(upstream_bin, root / "up-timeout", server.server_port)
        blood_timeout = one_timeout_run(blood_bin, root / "bl-timeout", server.server_port)
    finally:
        server.shutdown()
    comparisons = {
        "both_block_while_migration_lock_held": upstream["running_while_locked"] and blood["running_while_locked"],
        "neither_creates_database_while_locked": upstream["db_absent_while_locked"] and blood["db_absent_while_locked"],
        "both_succeed_after_lock_release": upstream["returncode"] == blood["returncode"] == 0,
        "stdout_exact_after_release": upstream["stdout"] == blood["stdout"] == "done\n",
        "stderr_empty_exact": upstream["stderr"] == blood["stderr"] == "",
        "both_create_database_after_release": upstream["db_exists_after_release"] and blood["db_exists_after_release"],
        "gitignore_exact_both": upstream["gitignore_exact"] and blood["gitignore_exact"],
        "migrate_lock_remains_both": upstream["migrate_lock_exists"] and blood["migrate_lock_exists"],
        "both_relock_existing_database_on_second_process": upstream_relock["running_while_locked"] and blood_relock["running_while_locked"],
        "both_second_processes_succeed_after_release": upstream_relock["returncode"] == blood_relock["returncode"] == 0,
        "second_process_stdout_exact": upstream_relock["stdout"] == blood_relock["stdout"] == "done\n",
        "second_process_stderr_empty_exact": upstream_relock["stderr"] == blood_relock["stderr"] == "",
        "both_timeout_waiting_for_contended_lock": not upstream_timeout["hung_past_18_seconds"] and not blood_timeout["hung_past_18_seconds"],
        "timeout_duration_near_15_seconds_both": all(14.0 <= item["elapsed_seconds"] <= 17.5 for item in [upstream_timeout, blood_timeout]),
        "timeout_fallback_succeeds_both": upstream_timeout["returncode"] == blood_timeout["returncode"] == 0,
        "timeout_stdout_done_exact": upstream_timeout["stdout"] == blood_timeout["stdout"] == "done\n",
        "timeout_stderr_empty_exact": upstream_timeout["stderr"] == blood_timeout["stderr"] == "",
        "timeout_creates_database_both": upstream_timeout["db_exists"] and blood_timeout["db_exists"],
    }
    artifact = {
        "proof": "session-sqlite-migration-lock",
        "upstream_revision": "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9",
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "scenario": "parent process holds an flock on migrate.lock for 500ms, then releases it before the mock-provider run can proceed",
        "comparisons": comparisons,
        "detail": {"upstream": upstream, "blood": blood, "upstream_relock": upstream_relock, "blood_relock": blood_relock, "upstream_timeout": upstream_timeout, "blood_timeout": blood_timeout},
        "notes": [
            "This proves cross-process exclusion, recovery, and the upstream 15-second migration-lock timeout lifecycle; upstream measured behavior is warn-and-continue after the timeout, so the successful output is compared exactly.",
            "Blood uses a nonblocking flock retry loop over the same migrate.lock pathname with a 15-second timeout while schema initialization and legacy import run; ordinary SQL writes intentionally occur after migration lock release, matching upstream.",
        ],
    }
    artifact["passed"] = all(comparisons.values())
    artifact["passed_comparison_count"] = sum(1 for value in comparisons.values() if value)
    artifact["comparison_count"] = len(comparisons)
    out = pathlib.Path("docs/ux/session-sqlite-migration-lock-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": artifact["passed"], "comparisons": comparisons, "artifact": str(out)}, indent=2, sort_keys=True))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
