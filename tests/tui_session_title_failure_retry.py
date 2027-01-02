#!/usr/bin/env python3
"""Paired interactive proof for failed and small-to-large-retried session titles."""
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_agent_subprocess as base
from tui_main_editor_cursor import capture_sgr
from cell_sgr_compare import compare_sgr_lines

UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    @property
    def state(self):
        return self.server.title_state

    def write_piece(self, text):
        try:
            self.wfile.write(text.encode())
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def error(self, status=400):
        body = json.dumps({"error": {"message": "synthetic title failure", "type": "invalid_request_error"}}).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
        kind = "main" if payload.get("tools") else "title"
        model = payload.get("model", "")
        with self.state["lock"]:
            self.state["payloads"].append({"kind": kind, "model": model, "payload": payload})
        if kind == "title":
            failed = self.state["scenario"] == "failed" or (self.state["scenario"].startswith("retry") and model == "small-model")
            if failed:
                self.error()
                return
            if self.state["scenario"].startswith("retry") and model == "large-model":
                if not self.state["title_release"].wait(7):
                    raise TimeoutError("title release timed out")
        elif self.state["scenario"].startswith("retry"):
            if not self.state["main_release"].wait(7):
                raise TimeoutError("main release timed out")
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        if kind == "title":
            pieces = [
                base.sse_chunk({"role": "assistant"}),
                base.sse_chunk({"content": "Recovered Title"}),
                base.sse_chunk({}, "stop"),
                base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}),
                "data: [DONE]\n\n",
            ]
        else:
            pieces = [
                base.sse_chunk({"role": "assistant"}),
                base.sse_chunk({"content": "answer"}),
                base.sse_chunk({}, "stop"),
                base.sse_chunk({}, usage={"prompt_tokens": 101, "completion_tokens": 7, "total_tokens": 108}),
                "data: [DONE]\n\n",
            ]
        for piece in pieces:
            self.write_piece(piece)


def make_project(root, port):
    project = root / "project"
    project.mkdir(parents=True, exist_ok=True)
    (project / "AGENTS.md").write_text("# Synthetic benchmark fixture\n\nNo external data.\n")
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {
            "type": "openai-compat",
            "base_url": f"http://127.0.0.1:{port}/v1",
            "api_key": "synthetic",
            "models": [{"id": "small-model"}, {"id": "large-model"}],
        }},
        "models": {"large": {"provider": "local", "model": "large-model"}, "small": {"provider": "local", "model": "small-model"}},
    }))
    return project


def session_rows(data):
    db = data / "crush.db"
    if not db.exists():
        return []
    con = sqlite3.connect(db)
    try:
        return [dict(zip(("title", "prompt_tokens", "completion_tokens", "cost"), row)) for row in con.execute("select title,prompt_tokens,completion_tokens,cost from sessions order by created_at")]
    finally:
        con.close()


def run_side(binary, side, scenario, root, out_dir):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.title_state = {"lock": threading.Lock(), "payloads": [], "scenario": scenario, "title_release": threading.Event(), "main_release": threading.Event()}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    shutil.rmtree(root / "project", ignore_errors=True)
    project = make_project(root, server.server_port)
    data = root / f"data-{scenario}-{side}"
    data.mkdir()
    result = {"side": side, "scenario": scenario, "checks": {}, "project": project}
    session = ""
    try:
        session, _pid = bp.launch(binary, side, project, data, 140, 30, f"titlefr{scenario}{side}", global_data=root / f"global-{scenario}-{side}")
        result["checks"]["initial_ready"] = bp.wait_text(session, "NORMAL", timeout=8)[0]
        bp.type_prompt(session, "titleprobe")
        if scenario.startswith("retry"):
            deadline = time.time() + 5
            while time.time() < deadline:
                with server.title_state["lock"]:
                    request_count = len(server.title_state["payloads"])
                if request_count >= 3:
                    break
                time.sleep(0.015)
            result["checks"]["three_provider_requests_started"] = request_count >= 3
            if scenario == "retry_after":
                server.title_state["main_release"].set()
                result["checks"]["main_answer_visible"] = bp.wait_token(session, "answer", timeout=6)[0]
                result["checks"]["main_idle_before_title"] = bp.wait_idle(session, timeout=5)
                server.title_state["title_release"].set()
            else:
                server.title_state["title_release"].set()
                deadline = time.time() + 4
                while time.time() < deadline:
                    rows = session_rows(data)
                    if rows and rows[0]["title"] == "Recovered Title":
                        break
                    time.sleep(0.02)
                server.title_state["main_release"].set()
                result["checks"]["main_answer_visible"] = bp.wait_token(session, "answer", timeout=6)[0]
        else:
            result["checks"]["main_answer_visible"] = bp.wait_token(session, "answer", timeout=6)[0]
        expected_title = "Recovered Title" if scenario.startswith("retry") else "Untitled Session"
        deadline = time.time() + 5
        title_seen = False
        while time.time() < deadline:
            raw = capture_sgr(session, out_dir / f"{scenario}-{side}-candidate.sgr.txt")
            if expected_title in raw:
                title_seen = True
                break
            time.sleep(0.04)
        result["checks"]["expected_title_visible"] = title_seen
        result["checks"]["final_idle"] = bp.wait_idle(session, timeout=5)
        time.sleep(0.25)
        result["final_raw"] = capture_sgr(session, out_dir / f"{scenario}-{side}-final.sgr.txt")
        result["rows"] = session_rows(data)
        if result["rows"]:
            result["checks"]["final_sql_title_exact"] = result["rows"][0]["title"] == expected_title
        with server.title_state["lock"]:
            result["payloads"] = list(server.title_state["payloads"])
        kinds_models = sorted((entry["kind"], entry["model"]) for entry in result["payloads"])
        expected_wire = sorted([("main", "large-model"), ("title", "small-model"), ("title", "large-model")])
        result["checks"]["title_retry_wire_exact"] = kinds_models == expected_wire
        result["checks"]["run_passed"] = all(value for key, value in result["checks"].items() if key != "run_passed")
        return result
    finally:
        if session:
            subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown()
        server.server_close()


def compare_rows(left, right):
    def norm(rows):
        return [{"title": row["title"], "prompt_tokens": row["prompt_tokens"], "completion_tokens": row["completion_tokens"], "cost": row["cost"]} for row in rows]
    return norm(left) == norm(right)


def compare_payloads(upstream, blood):
    def norm(item):
        out = []
        for entry in item["payloads"]:
            copied = json.loads(json.dumps(entry))
            text = json.dumps(copied, sort_keys=True)
            text = text.replace(str(upstream["project"]), "<PROJECT>").replace(str(blood["project"]), "<PROJECT>")
            out.append(json.loads(text))
        return sorted(out, key=lambda entry: json.dumps(entry, sort_keys=True))
    return norm(upstream) == norm(blood)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_session_title_failure_retry.py UPSTREAM_BIN BLOOD_BIN")
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix="tui-title-failure-retry-proof-"))
    out_dir = pathlib.Path("docs/ux/tui-session-title-failure-retry")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    try:
        checks = {}
        scenarios = {}
        capture_details = {}
        for scenario in ("retry_before", "retry_after", "failed"):
            upstream = run_side(upstream_bin, "upstream", scenario, root, out_dir)
            blood = run_side(blood_bin, "blood", scenario, root, out_dir)
            scenarios[scenario] = {"upstream": upstream, "blood": blood}
            detail = compare_sgr_lines(upstream["final_raw"].splitlines(), blood["final_raw"].splitlines(), canonical=True, normalize_placeholders=True)
            capture_details[scenario] = detail
            checks[f"{scenario}_upstream_run_passed"] = upstream["checks"].get("run_passed") is True
            checks[f"{scenario}_blood_run_passed"] = blood["checks"].get("run_passed") is True
            checks[f"{scenario}_final_sql_rows_exact"] = compare_rows(upstream["rows"], blood["rows"])
            checks[f"{scenario}_provider_payloads_exact"] = compare_payloads(upstream, blood)
            checks[f"{scenario}_cell_sgr_exact"] = detail["rows"] == 0 and detail["cells"] == 0
        artifact = {
            "artifact": "docs/ux/tui-session-title-retry-failure-proof-2027-01-02.json",
            "suite": "tui_session_title_failure_retry",
            "upstream_sha": UPSTREAM_SHA,
            "upstream_binary": {"path": str(upstream_bin), "sha256": sha256(upstream_bin)},
            "blood_binary": {"path": str(blood_bin), "sha256": sha256(blood_bin)},
            "fixture": "fullscreen tmux 140x30 deterministic loopback; small title request fails with HTTP 400; controlled releases place the successful large title before or after main-turn completion; failed scenario both attempts fail",
            "checks": checks,
            "scenario_checks": {scenario: {side: scenarios[scenario][side]["checks"] for side in ("upstream", "blood")} for scenario in scenarios},
            "rows": {scenario: {side: scenarios[scenario][side]["rows"] for side in ("upstream", "blood")} for scenario in scenarios},
            "capture_details": capture_details,
            "scope": "Interactive title failure, ordered small-to-large retry, and both sides of the end-of-turn usage race: exact visible final sidebar state, SQL title/usage rows, provider request sequence multiset, payload shapes, and canonical cell+SGR captures for pre-turn recovery, post-turn recovery, and fully failed generation.",
            "known_gaps": ["retry after finish_reason=length is proven non-interactively but this interactive slice uses HTTP failure, provider-specific title options, cancellation during retry, narrow end-of-turn races, and pixel parity remain open"],
        }
        artifact["passed_check_count"] = sum(1 for value in checks.values() if value is True)
        artifact["check_count"] = len(checks)
        artifact["passed"] = artifact["passed_check_count"] == artifact["check_count"]
        out = pathlib.Path("docs/ux/tui-session-title-retry-failure-proof-2027-01-02.json")
        out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"artifact": artifact["artifact"], "checks": checks, "passed": artifact["passed"], "scenario_checks": artifact["scenario_checks"], "rows": artifact["rows"], "capture_details": capture_details}, indent=2, sort_keys=True))
        return 0 if artifact["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
