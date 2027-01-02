#!/usr/bin/env python3
"""Paired proof that resumed sessions generate titles only before the first real user-text turn."""
import hashlib
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_agent_subprocess as base

UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
IDS = {
    "empty_placeholder": "018f3100-0000-7000-8000-000000000001",
    "empty_user_named": "018f3100-0000-7000-8000-000000000002",
    "existing_user_text": "018f3100-0000-7000-8000-000000000003",
}
TITLES = {
    "empty_placeholder": "New Session",
    "empty_user_named": "Fix the flaky test",
    "existing_user_text": "Earlier Title",
}


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    @property
    def state(self):
        return self.server.title_state

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
        kind = "main" if payload.get("tools") else "title"
        with self.state["lock"]:
            self.state["payloads"].append({"kind": kind, "payload": payload})
        text = "Generated Title" if kind == "title" else "answer"
        usage = {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14} if kind == "title" else {"prompt_tokens": 101, "completion_tokens": 7, "total_tokens": 108}
        body = (
            base.sse_chunk({"role": "assistant"})
            + base.sse_chunk({"content": text})
            + base.sse_chunk({}, "stop")
            + base.sse_chunk({}, usage=usage)
            + "data: [DONE]\n\n"
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def invoke(binary, project, data, args, timeout=10):
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    return subprocess.run([binary, "--cwd", str(project), "--data-dir", str(data)] + args, cwd=project, env=env, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)


def seed(db_path, scenario):
    session_id = IDS[scenario]
    title = TITLES[scenario]
    # The upstream messages trigger maintains message_count. Seed the base
    # counter at zero even when inserting one pre-existing message row.
    message_count = 0
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "INSERT INTO sessions (id,parent_session_id,title,message_count,prompt_tokens,completion_tokens,cost,updated_at,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (session_id, None, title, message_count, 0, 0, 0.0, 2000, 1000),
        )
        if scenario == "existing_user_text":
            con.execute(
                "INSERT INTO messages (id,session_id,role,parts,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                ("seed-user-text", session_id, "user", '[{"type":"text","data":{"text":"earlier real prompt"}}]', 1000, 1000),
            )
        con.commit()
    finally:
        con.close()


def session_row(db_path, scenario):
    con = sqlite3.connect(db_path)
    try:
        return con.execute("SELECT title,message_count,prompt_tokens,completion_tokens,cost FROM sessions WHERE id=?", (IDS[scenario],)).fetchone()
    finally:
        con.close()


def run_case(binary, side, scenario, root, port):
    case_root = root / scenario / side
    case_root.mkdir(parents=True)
    project = bp.make_project(case_root, port)
    data = case_root / "data"
    data.mkdir()
    init = invoke(binary, project, data, ["session", "list"])
    db = data / "crush.db"
    if db.exists():
        seed(db, scenario)
    server = run_case.current_server
    with server.title_state["lock"]:
        before = len(server.title_state["payloads"])
    started = time.monotonic()
    proc = invoke(binary, project, data, ["run", "--yolo", "--session", IDS[scenario], "-q", "titleprobe"])
    elapsed = time.monotonic() - started
    time.sleep(0.2)
    with server.title_state["lock"]:
        payloads = list(server.title_state["payloads"][before:])
    return {
        "init": init,
        "proc": proc,
        "elapsed": elapsed,
        "payloads": payloads,
        "row": session_row(db, scenario) if db.exists() else None,
        "project": project,
    }


def normalized_payloads(item, project):
    out = []
    for entry in item["payloads"]:
        text = json.dumps(entry["payload"], sort_keys=True).replace(str(project), "<PROJECT>")
        out.append({"kind": entry["kind"], "payload": json.loads(text)})
    return sorted(out, key=lambda entry: json.dumps(entry, sort_keys=True))


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_title_resume_first_text.py UPSTREAM_BIN BLOOD_BIN")
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.title_state = {"lock": threading.Lock(), "payloads": []}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    run_case.current_server = server
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-title-resume-first-text-"))
    results = {}
    try:
        for scenario in IDS:
            results[scenario] = {
                "upstream": run_case(upstream_bin, "upstream", scenario, root, server.server_port),
                "blood": run_case(blood_bin, "blood", scenario, root, server.server_port),
            }
    finally:
        server.shutdown()
        server.server_close()

    comparisons = []
    def check(name, ok, detail=None):
        comparisons.append({"name": name, "pass": bool(ok), "detail": detail})

    expected = {
        "empty_placeholder": ("Generated Title", 1),
        "empty_user_named": ("Fix the flaky test", 0),
        "existing_user_text": ("Earlier Title", 0),
    }
    for scenario in IDS:
        want_title, want_title_requests = expected[scenario]
        for side in ("upstream", "blood"):
            item = results[scenario][side]
            kinds = [entry["kind"] for entry in item["payloads"]]
            check(f"{scenario} {side} schema initialization succeeds", item["init"].returncode == 0, item["init"].stderr[-400:])
            check(f"{scenario} {side} run exits zero", item["proc"].returncode == 0, {"stdout": item["proc"].stdout, "stderr": item["proc"].stderr})
            check(f"{scenario} {side} stdout exact", item["proc"].stdout == "answer\n", repr(item["proc"].stdout))
            check(f"{scenario} {side} title request count exact", kinds.count("title") == want_title_requests, kinds)
            check(f"{scenario} {side} exactly one main request", kinds.count("main") == 1, kinds)
            row = item["row"]
            check(f"{scenario} {side} final title exact", row is not None and row[0] == want_title, row)
            check(f"{scenario} {side} final main usage ownership exact", row is not None and row[2] == 101 and row[3] == 7, row)
        up = results[scenario]["upstream"]
        blood = results[scenario]["blood"]
        check(f"{scenario} provider payload multisets exact", normalized_payloads(up, up["project"]) == normalized_payloads(blood, blood["project"]))
        check(f"{scenario} final session rows exact", up["row"] == blood["row"], {"upstream": up["row"], "blood": blood["row"]})

    artifact = {
        "artifact": "docs/ux/session-title-resume-first-text-proof-2027-01-02.json",
        "suite": "session_title_resume_first_text",
        "upstream_sha": UPSTREAM_SHA,
        "upstream_binary": {"path": str(upstream_bin), "sha256": sha256(upstream_bin)},
        "blood_binary": {"path": str(blood_bin), "sha256": sha256(blood_bin)},
        "checks": comparisons,
        "passed": sum(1 for item in comparisons if item["pass"]),
        "total": len(comparisons),
        "rows": {scenario: {side: results[scenario][side]["row"] for side in ("upstream", "blood")} for scenario in IDS},
        "scope": "Seeded resumed SQL sessions prove upstream hasUserTextMessage title semantics: an empty placeholder session still generates a title on its first real prompt, an empty user-named session is protected before any provider request, and a session with prior user text never starts a duplicate title request. The proof compares exact request kinds/counts, stdout/status, normalized provider payload multisets, and final SQL rows.",
        "known_gaps": [
            "shell-generated title replacement across the first real prompt, shell-only typed SQL parts, interactive resume/session-switch visual breadth, narrow end-of-turn races, and pixel parity remain open",
        ],
    }
    out = pathlib.Path("docs/ux/session-title-resume-first-text-proof-2027-01-02.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    failed = [item for item in comparisons if not item["pass"]]
    print(json.dumps({"passed": not failed, "failed": failed, "artifact": str(out), "counts": [artifact["passed"], artifact["total"]]}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
