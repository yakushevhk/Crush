#!/usr/bin/env python3
"""Paired physical proof for restoring precise SQL tool timestamps in the TUI."""
import hashlib
import json
import os
import pathlib
import shutil
import sqlite3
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
SESSION_ID = "018f3100-0000-7000-8000-000000000102"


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
        raise RuntimeError(f"schema initialization failed for {binary}: {proc.stderr!r}")


def seed(data, project):
    created = 1_798_825_000
    started_ms = created * 1000 + 500
    finished_ms = started_ms + 3_200
    file_path = project / "a.txt"
    tool_input = json.dumps({"file_path": "a.txt"}, separators=(",", ":"))
    metadata = json.dumps({"file_path": str(file_path)}, separators=(",", ":"))
    content = "<file>\n     1|alpha\n     2|beta\n     3|gamma\n     4|\n</file>\n"
    assistant_parts = json.dumps([
        {"type": "tool_call", "data": {"id": "timingcall_0", "name": "view", "input": tool_input, "provider_executed": False, "finished": True, "started_at_ms": started_ms}},
        {"type": "finish", "data": {"reason": "tool_use", "time": created + 4}},
    ], separators=(",", ":"))
    result_parts = json.dumps([
        {"type": "tool_result", "data": {"tool_call_id": "timingcall_0", "name": "view", "content": content, "data": "", "mime_type": "", "metadata": metadata, "is_error": False, "finished_at_ms": finished_ms}},
        {"type": "finish", "data": {"reason": "stop", "time": 0}},
    ], separators=(",", ":"))
    user_parts = json.dumps([
        {"type": "text", "data": {"text": "inspect"}},
        {"type": "finish", "data": {"reason": "stop", "time": 0}},
    ], separators=(",", ":"))
    final_parts = json.dumps([
        {"type": "text", "data": {"text": "done"}},
        {"type": "finish", "data": {"reason": "end_turn", "time": created + 5}},
    ], separators=(",", ":"))
    rows = [
        ("message-0", "user", user_parts, None, None, created, created, None),
        ("message-1", "assistant", assistant_parts, "synthetic-model", "local", created + 1, created + 4, created + 4),
        ("message-2", "tool", result_parts, None, None, created + 4, created + 4, None),
        ("message-3", "assistant", final_parts, "synthetic-model", "local", created + 5, created + 5, created + 5),
    ]
    con = sqlite3.connect(data / "crush.db")
    try:
        for message_id, role, parts, model, provider, message_created, updated, finished in rows:
            con.execute(
                "insert into messages (id,session_id,role,parts,model,provider,created_at,updated_at,finished_at) values (?,?,?,?,?,?,?,?,?)",
                (message_id, SESSION_ID, role, parts, model, provider, message_created, updated, finished),
            )
        con.execute(
            "insert into sessions (id,parent_session_id,title,message_count,prompt_tokens,completion_tokens,cost,updated_at,created_at) values (?,?,?,?,?,?,?,?,?)",
            (SESSION_ID, None, "timing restore", 4, 10, 4, 0.0, created + 5, created),
        )
        con.commit()
    finally:
        con.close()


def run_side(binary, side, root, out_dir, port):
    project = bp.make_project(root / f"project-{side}", port)
    (project / "a.txt").write_text("alpha\nbeta\ngamma\n")
    data = root / f"data-{side}"
    initialize(binary, project, data)
    seed(data, project)
    session = ""
    try:
        session, _pid = bp.launch(binary, side, project, data, 100, 30, f"sqltime{side}", global_data=root / f"global-{side}", extra_args="--continue")
        ready = bp.wait_text(session, "NORMAL", timeout=8)[0]
        took = bp.wait_text(session, "took=3s", timeout=5)[0]
        time.sleep(0.35)
        raw = capture_sgr(session, out_dir / f"{side}-restored.sgr.txt")
        return {"ready": ready, "took_visible": took, "raw": raw, "plain": bp.capture(session)}
    finally:
        if session:
            subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_sql_tool_timing_restore.py UPSTREAM_BIN BLOOD_BIN")
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix="tui-sql-tool-restore-"))
    out_dir = pathlib.Path("docs/ux/tui-sql-tool-timing-restore")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        upstream = run_side(upstream_bin, "upstream", root, out_dir, server.server_port)
        blood = run_side(blood_bin, "blood", root, out_dir, server.server_port)
    finally:
        server.shutdown()
        server.server_close()
    cells = compare_sgr_lines(upstream["raw"].splitlines(), blood["raw"].splitlines(), canonical=True, normalize_placeholders=True)
    checks = {
        "upstream_ready": upstream["ready"],
        "blood_ready": blood["ready"],
        "upstream_took_visible": upstream["took_visible"],
        "blood_took_visible": blood["took_visible"],
        "restored_terminal_cells_exact": cells["rows"] == 0 and cells["cells"] == 0,
    }
    artifact = {
        "artifact": "docs/ux/tui-sql-tool-timing-restore-proof-2027-01-01.json",
        "upstream_sha": UPSTREAM_SHA,
        "upstream_binary": {"path": str(upstream_bin), "sha256": sha256(upstream_bin)},
        "blood_binary": {"path": str(blood_bin), "sha256": sha256(blood_bin)},
        "checks": checks,
        "cell_detail": cells,
        "fixture": "SQL-only restarted 100x30 fullscreen session; one view tool_call has only started_at_ms and its tool_result has only finished_at_ms, with no bash-style metadata timing fallback",
        "upstream_plain": upstream["plain"],
        "blood_plain": blood["plain"],
        "notes": [
            "The fixture uses a view call so bash metadata cannot mask the structured-part restoration path.",
            "Canonical cell+SGR equality is not pixel parity.",
        ],
    }
    artifact["passed"] = all(checks.values())
    out = pathlib.Path("docs/ux/tui-sql-tool-timing-restore-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": artifact["passed"], "failed": sorted(k for k, v in checks.items() if not v), "cell_rows": cells["rows"], "cell_diffs": cells["cells"]}))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
