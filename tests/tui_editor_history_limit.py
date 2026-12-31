#!/usr/bin/env python3
"""Paired physical proof for the 200-entry prompt-history limit."""
import hashlib
import json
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
import tui_runtime_block_wire as runtime
from tui_editor_history import snapshot, type_text
from tui_main_editor_cursor import compare_rows

UPSTREAM_SHA = runtime.UPSTREAM_SHA
RAW_DIR = pathlib.Path("docs/ux/editor-history-limit")
ARTIFACT = pathlib.Path("docs/ux/tui-editor-history-limit-proof-2026-12-31.json")
SESSION_ID = "historylimitseed"
BASE_UNIX = 1_800_000_000


def seed_upstream(data, project):
    # Start once so upstream runs its real migrations, then seed deterministic
    # rows directly in the schema those migrations created.
    session, _pid = bp.launch(pathlib.Path(sys.argv[1]).resolve(), "upstream", project, data, 100, 30, "histlimitinitup", global_data=data.parent / "global-init-upstream")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError("upstream schema-initialization launch failed")
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.3)
    db = data / "crush.db"
    con = sqlite3.connect(db)
    try:
        con.execute(
            "insert into sessions(id,title,message_count,prompt_tokens,completion_tokens,cost,updated_at,created_at) values(?,?,?,?,?,?,?,?)",
            (SESSION_ID, "history seed", 201, 0, 0, 0.0, BASE_UNIX + 200, BASE_UNIX),
        )
        for index in range(1, 202):
            text = f"m{index:03d}"
            created = BASE_UNIX + index
            parts = json.dumps([{"type": "text", "data": {"text": text}}], separators=(",", ":"))
            con.execute(
                "insert into messages(id,session_id,role,parts,created_at,updated_at,is_summary_message) values(?,?,?,?,?,?,?)",
                (f"msg{index:03d}", SESSION_ID, "user", parts, created, created, 0),
            )
        con.commit()
    finally:
        con.close()


def seed_blood(data):
    root = data / "sessions" / SESSION_ID
    root.mkdir(parents=True)
    meta = {
        "id": SESSION_ID,
        "title": "history seed",
        "cwd": str(data.parent),
        "created_unix_ms": BASE_UNIX * 1000,
        "updated_unix_ms": (BASE_UNIX + 200) * 1000,
        "message_count": 201,
        "large_model": "",
        "small_model": "",
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cost": 0.0,
        "estimated_usage": False,
    }
    (root / "session.json").write_text(json.dumps(meta, separators=(",", ":")))
    lines = []
    for index in range(1, 202):
        text = f"m{index:03d}"
        created = (BASE_UNIX + index) * 1000
        lines.append(json.dumps({
            "id": f"msg{index:03d}",
            "session_id": SESSION_ID,
            "role": "user",
            "content": text,
            "created_unix_ms": created,
            "provider": "",
            "model": "",
            "tool_call_id": "",
            "tool_name": "",
            "metadata_json": "",
            "tool_started_unix_ms": 0,
            "tool_finished_unix_ms": 0,
        }, separators=(",", ":")))
    (root / "messages.jsonl").write_text("\n".join(lines) + "\n")


def run_side(binary, side, project, root, out_dir):
    data = root / f"data-history-limit-{side}"
    data.mkdir()
    if side == "upstream":
        seed_upstream(data, project)
    else:
        seed_blood(data)
    session, _pid = bp.launch(binary, side, project, data, 100, 30, f"histlimit{side}", global_data=root / f"global-history-limit-{side}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} final landing did not start")
        type_text(session, "d")
        time.sleep(0.2)
        # The first Up only moves the draft caret to line start. The next 200
        # recall the complete newest-first cap: m201 through m002. m001 must
        # remain unreachable.
        bp.send(session, *(["Up"] * 201))
        time.sleep(1.2)
        states = {"at_200_entry_oldest": snapshot(session, out_dir, side, "m002-boundary", "m002")}
        bp.send(session, "Up")
        time.sleep(0.25)
        states["oldest_clamped"] = snapshot(session, out_dir, side, "m002-clamped", "m002")
        return states
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_history_limit.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-history-limit-proof-"))
    shutil.rmtree(RAW_DIR, ignore_errors=True)
    RAW_DIR.mkdir(parents=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_side(pathlib.Path(sys.argv[1]).resolve(), "upstream", project, root, RAW_DIR)
        blood = run_side(pathlib.Path(sys.argv[2]).resolve(), "blood", project, root, RAW_DIR)
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(root, ignore_errors=True)

    comparisons = {}
    errors = []
    for state, up in upstream.items():
        blood_state = blood.get(state, {})
        comparisons[f"{state}_cursor_exact"] = up["cursor"] == blood_state.get("cursor")
        if not comparisons[f"{state}_cursor_exact"]:
            errors.append(f"{state}: cursor {up['cursor']!r} != {blood_state.get('cursor')!r}")
        comparisons[f"{state}_row_index_exact"] = up["row_index"] == blood_state.get("row_index")
        if not comparisons[f"{state}_row_index_exact"]:
            errors.append(f"{state}: row index {up['row_index']!r} != {blood_state.get('row_index')!r}")
        cmp = compare_rows(up["row"] or [], blood_state.get("row") or [])
        comparisons[f"{state}_canonical_cell_sgr_exact"] = cmp["cells"] == 0
        if cmp["cells"] != 0:
            errors.append(f"{state}: canonical row differs by {cmp['cells']} cells: {up['plain']!r} vs {blood_state.get('plain')!r}")
        comparisons[f"{state}_row_is_m002"] = up["row_index"] is not None and "m002" in (up["plain"] or "")
        if not comparisons[f"{state}_row_is_m002"]:
            errors.append(f"{state}: upstream measured row is not m002: {up['plain']!r}")
    report = {
        "proof": "paired upstream/Blood 200-entry prompt-history limit",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 100, "rows": 30, "type": "tmux canonical cells+SGR for measured editor rows"},
        "method": "Seed 201 user messages m001..m201 with distinct increasing creation times into a real migrated upstream SQLite database and into Blood's session journal. Start a fresh landing process without --continue, type a one-character draft, send the first line-start Up plus exactly 200 history-recall Up keys in one batch, capture the oldest reachable entry, then send one extra Up to prove clamping. The boundary row must be m002, meaning newest m201 through m002 are retained and oldest m001 is outside the upstream LIMIT 200.",
        "scope": "Directly seeded single-line ASCII user text messages in one parent session at 100x30, distinct seconds, fresh cross-session landing. Timestamp ties, child-session exclusion, shell bang entries, hidden/generated messages, malformed rows, large-history loading performance, and pixel parity remain open.",
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "states_upstream": upstream,
        "states_blood": blood,
        "comparisons": comparisons,
        "comparison_count": len(comparisons),
        "errors": errors,
        "pass": all(comparisons.values()),
    }
    ARTIFACT.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"pass": report["pass"], "comparisons": len(comparisons), "errors": errors[:20], "artifact": str(ARTIFACT)}, indent=2))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
