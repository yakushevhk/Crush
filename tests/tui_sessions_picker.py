#!/usr/bin/env python3
"""Physical upstream/Blood parity proof for the rich sessions picker."""
import hashlib
import json
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp

TITLES = ["Alpha work", "Bravo debugging", "Charlie long session title"]
OFFSETS = [130, 3700, 90000]


def central_lines(capture, first_row=4, last_row=25, first_col=25, last_col=95):
    rows = capture.splitlines()
    return [row[first_col:last_col] for row in rows[first_row:last_row + 1]]


def rewrite_upstream(data, now):
    con = sqlite3.connect(data / "crush.db")
    rows = list(con.execute("select id from sessions order by created_at, rowid"))
    if len(rows) != 3:
        raise RuntimeError(f"expected 3 upstream sessions, got {len(rows)}")
    for index, (session_id,) in enumerate(rows):
        con.execute("update sessions set title=?, updated_at=? where id=?", (TITLES[index], now - OFFSETS[index], session_id))
    con.commit()
    con.close()


def rewrite_blood(data, now):
    con = sqlite3.connect(data / "crush.db")
    rows = list(con.execute("select id from sessions order by created_at, rowid"))
    if len(rows) != 3:
        con.close()
        raise RuntimeError(f"expected 3 Blood SQL sessions, got {len(rows)}")
    for index, (session_id,) in enumerate(rows):
        con.execute("update sessions set title=?, updated_at=? where id=?", (TITLES[index], now - OFFSETS[index], session_id))
    con.commit()
    con.close()
    root = data / "sessions"
    metas = sorted(root.glob("*/session.json"), key=lambda path: json.loads(path.read_text()).get("created_unix_ms", 0))
    if len(metas) != 3:
        raise RuntimeError(f"expected 3 Blood sessions, got {len(metas)}")
    for index, path in enumerate(metas):
        meta = json.loads(path.read_text())
        meta["title"] = TITLES[index]
        meta["updated_unix_ms"] = (now - OFFSETS[index]) * 1000
        path.write_text(json.dumps(meta))


def run(binary, label):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"sessions-picker-{label}-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = bp.make_project(root, server.server_port)
    data = root / "data"
    data.mkdir()
    session, _pid = bp.launch(binary, label, project, data, 120, 30, f"sesspick{label}")
    out = {"label": label, "passed": False}
    try:
        checks = {}
        checks["ready"] = bp.wait_text(session, "NORMAL", timeout=5)[0]
        for index, token in enumerate(("one", "two", "three")):
            bp.type_prompt(session, f"stream{token}")
            checks[f"stream_{token}_seen"] = bp.wait_token(session, f"stream-token-{token}", timeout=5)[0]
            bp.wait_text(session, "synthetic-model", timeout=3)
            if index != 2:
                bp.send(session, "C-n")
                time.sleep(0.25)
        time.sleep(0.5)
        now = int(time.time())
        if label == "upstream":
            rewrite_upstream(data, now)
        else:
            rewrite_blood(data, now)
        bp.send(session, "C-s")
        time.sleep(0.4)
        out["dialog"] = bp.capture(session)
        checks["dialog_seen"] = "Sessions" in out["dialog"] and "Enter session name" in out["dialog"]
        checks["rows_seen"] = all(title in out["dialog"] for title in TITLES)
        checks["times_seen"] = all(text in out["dialog"] for text in ("2 minutes ago", "1 hour ago", "1 day ago"))
        bp.send(session, "bravo")
        time.sleep(0.22)
        out["filter"] = bp.capture(session)
        checks["filter_seen"] = "Bravo debugging" in out["filter"] and "Alpha work" not in out["filter"]
        bp.send(session, "Escape")
        time.sleep(0.12)
        bp.send(session, "C-s")
        time.sleep(0.2)
        bp.send(session, "Up")
        time.sleep(0.06)
        bp.send(session, "Enter")
        time.sleep(0.55)
        out["after_select"] = bp.capture(session)
        checks["select_switches_session"] = "stream-token-two" in "".join(out["after_select"].split())
        checks["select_is_silent"] = "switched to session" not in out["after_select"] and "new session" not in out["after_select"]
        bp.send(session, "C-s")
        time.sleep(0.25)
        bp.send(session, "C-r")
        time.sleep(0.18)
        out["rename_mode"] = bp.capture(session)
        checks["rename_mode_seen"] = "Rename this session?" in out["rename_mode"] and "enter confirm" in out["rename_mode"]
        bp.send(session, "X")
        time.sleep(0.08)
        bp.send(session, "Enter")
        time.sleep(0.35)
        out["after_rename"] = bp.capture(session)
        renamed_title = "Bravo debuggingX"
        checks["rename_updates_row"] = renamed_title in out["after_rename"]
        if label == "upstream":
            con = sqlite3.connect(data / "crush.db")
            rows = list(con.execute("select title from sessions where title=?", (renamed_title,)))
            con.close()
            checks["rename_persisted"] = len(rows) == 1
        else:
            con = sqlite3.connect(data / "crush.db")
            rows = list(con.execute("select title from sessions where title=?", (renamed_title,)))
            con.close()
            metas = list((data / "sessions").glob("*/session.json"))
            checks["rename_persisted"] = len(rows) == 1 and any(json.loads(path.read_text()).get("title") == renamed_title for path in metas)
        bp.send(session, "C-x")
        time.sleep(0.18)
        out["delete_mode"] = bp.capture(session)
        checks["delete_mode_seen"] = "Delete this session?" in out["delete_mode"] and "y delete" in out["delete_mode"]
        bp.send(session, "y")
        time.sleep(0.45)
        out["after_delete"] = bp.capture(session)
        checks["delete_removes_row"] = renamed_title not in out["after_delete"] and "Alpha work" in out["after_delete"] and "Charlie long session title" in out["after_delete"]
        if label == "upstream":
            con = sqlite3.connect(data / "crush.db")
            rows = list(con.execute("select title from sessions where title=?", (renamed_title,)))
            con.close()
            checks["delete_persisted"] = len(rows) == 0
        else:
            con = sqlite3.connect(data / "crush.db")
            rows = list(con.execute("select title from sessions where title=?", (renamed_title,)))
            con.close()
            metas = list((data / "sessions").glob("*/session.json"))
            checks["delete_persisted"] = len(rows) == 0 and not any(json.loads(path.read_text()).get("title") == renamed_title for path in metas)
        out["passed"] = all(checks.values())
        out["checks"] = checks
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
        server.shutdown()
    return out


def compare(upstream, blood):
    return {
        "dialog_central_equal": central_lines(upstream["dialog"]) == central_lines(blood["dialog"]),
        "filter_central_equal": central_lines(upstream["filter"]) == central_lines(blood["filter"]),
        "rename_mode_central_equal": central_lines(upstream["rename_mode"]) == central_lines(blood["rename_mode"]),
        "after_rename_central_equal": central_lines(upstream["after_rename"]) == central_lines(blood["after_rename"]),
        "delete_mode_central_equal": central_lines(upstream["delete_mode"]) == central_lines(blood["delete_mode"]),
        "after_delete_central_equal": central_lines(upstream["after_delete"]) == central_lines(blood["after_delete"]),
        "upstream_passed": upstream["passed"],
        "blood_passed": blood["passed"],
    }


def main():
    upstream_bin = sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin"
    blood_bin = sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-current"
    upstream = run(upstream_bin, "upstream")
    blood = run(blood_bin, "blood")
    checks = compare(upstream, blood)
    report = {
        "suite": "tui_sessions_picker",
        "upstream_binary": upstream_bin,
        "upstream_binary_sha256": hashlib.sha256(pathlib.Path(upstream_bin).read_bytes()).hexdigest(),
        "blood_binary": blood_bin,
        "blood_binary_sha256": hashlib.sha256(pathlib.Path(blood_bin).read_bytes()).hexdigest(),
        "passed": all(checks.values()),
        "checks": checks,
        "upstream_checks": upstream["checks"],
        "blood_checks": blood["checks"],
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
