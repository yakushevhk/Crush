#!/usr/bin/env python3
"""Paired proof that a late title settles into its original session after Ctrl+N."""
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


def without_cell_rows(detail, masked):
    copied = json.loads(json.dumps(detail))
    copied["details"] = [row for row in copied.get("details", []) if row.get("row") not in masked]
    copied["rows"] = len(copied["details"])
    copied["cells"] = sum(row.get("count", 0) for row in copied["details"])
    return copied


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

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
        kind = "main" if payload.get("tools") else "title"
        with self.state["lock"]:
            self.state["payloads"].append({"kind": kind, "model": payload.get("model", ""), "payload": payload})
        if kind == "title" and not self.state["title_release"].wait(7):
            raise TimeoutError("title release timed out")
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        if kind == "title":
            pieces = [
                base.sse_chunk({"role": "assistant"}),
                base.sse_chunk({"content": "Alpha Late Title"}),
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
    pricing = {"input": 1.0, "output": 2.0}
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {
            "type": "openai-compat", "base_url": f"http://127.0.0.1:{port}/v1", "api_key": "synthetic",
            "models": [dict({"id": "small-model"}, pricing=pricing), dict({"id": "large-model"}, pricing=pricing)],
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
        return [dict(zip(("id", "title", "prompt_tokens", "completion_tokens", "cost"), row)) for row in con.execute("select id,title,prompt_tokens,completion_tokens,cost from sessions order by created_at")]
    finally:
        con.close()


def wait_payloads(state, count, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        with state["lock"]:
            if len(state["payloads"]) >= count:
                return True
        time.sleep(0.015)
    return False


def run_side(binary, side, root, out_dir):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.title_state = {"lock": threading.Lock(), "payloads": [], "title_release": threading.Event()}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    shutil.rmtree(root / "project", ignore_errors=True)
    project = make_project(root, server.server_port)
    data = root / f"data-switch-{side}"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir()
    result = {"side": side, "checks": {}, "project": project}
    session = ""
    try:
        session, _pid = bp.launch(binary, side, project, data, 140, 30, f"titlesw{side}", global_data=root / f"global-switch-{side}")
        result["checks"]["initial_ready"] = bp.wait_text(session, "NORMAL", timeout=8)[0]
        bp.type_prompt(session, "alpha title probe")
        result["checks"]["two_provider_requests"] = wait_payloads(server.title_state, 2, timeout=5)
        result["checks"]["main_answer_visible"] = bp.wait_token(session, "answer", timeout=5)[0]
        result["checks"]["main_idle"] = bp.wait_idle(session, timeout=5)
        bp.send(session, "C-n")
        time.sleep(0.5)
        result["switch_raw"] = capture_sgr(session, out_dir / f"{side}-switch.sgr.txt")
        rows_before = session_rows(data)
        result["checks"]["new_session_not_persisted"] = len(rows_before) == 1
        server.title_state["title_release"].set()
        deadline = time.time() + 5
        title_settled = False
        while time.time() < deadline:
            rows = session_rows(data)
            if rows and rows[0]["title"] == "Alpha Late Title":
                title_settled = True
                break
            time.sleep(0.03)
        result["checks"]["late_title_settles_original_session"] = title_settled
        time.sleep(0.3)
        result["final_raw"] = capture_sgr(session, out_dir / f"{side}-final.sgr.txt")
        result["rows"] = session_rows(data)
        if result["rows"]:
            row = result["rows"][0]
            result["checks"]["post_turn_title_usage_additive"] = row["prompt_tokens"] == 105 and row["completion_tokens"] == 12
            result["checks"]["multi_session_cost_positive"] = row["cost"] > 0.0
        result["checks"]["only_original_session_exists"] = len(result["rows"]) == 1
        result["checks"]["late_title_not_visible_on_new_session"] = "Alpha Late Title" not in result["final_raw"]
        with server.title_state["lock"]:
            result["payloads"] = list(server.title_state["payloads"])
        result["checks"]["run_passed"] = all(value for key, value in result["checks"].items() if key != "run_passed")
        return result
    finally:
        server.title_state["title_release"].set()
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
            text = json.dumps(entry, sort_keys=True).replace(str(item["project"]), "<PROJECT>")
            out.append(json.loads(text))
        return sorted(out, key=lambda entry: json.dumps(entry, sort_keys=True))
    return norm(upstream) == norm(blood)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_session_title_switch_cost.py UPSTREAM_BIN BLOOD_BIN")
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix="tui-title-switch-cost-proof-"))
    out_dir = pathlib.Path("docs/ux/tui-session-title-switch-cost")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    try:
        upstream = run_side(upstream_bin, "upstream", root, out_dir)
        blood = run_side(blood_bin, "blood", root, out_dir)
        capture_details = {}
        checks = {
            "upstream_run_passed": upstream["checks"].get("run_passed") is True,
            "blood_run_passed": blood["checks"].get("run_passed") is True,
            "final_sql_rows_exact": compare_rows(upstream["rows"], blood["rows"]),
            "provider_payloads_exact": compare_payloads(upstream, blood),
        }
        for stage in ("switch", "final"):
            raw = compare_sgr_lines(upstream[f"{stage}_raw"].splitlines(), blood[f"{stage}_raw"].splitlines(), canonical=True, normalize_placeholders=True)
            # The user never sends a beta prompt, so both switch and final
            # captures are the unpersisted landing. Rows 1-4 are upstream's
            # process-random logo variant mask; every other cell is strict.
            detail = without_cell_rows(raw, {1, 2, 3, 4})
            capture_details[stage] = detail
            checks[f"{stage}_cell_sgr_exact"] = detail["rows"] == 0 and detail["cells"] == 0
        artifact = {
            "artifact": "docs/ux/tui-session-title-switch-cost-proof-2027-01-02.json",
            "suite": "tui_session_title_switch_cost",
            "upstream_sha": UPSTREAM_SHA,
            "upstream_binary": {"path": str(upstream_bin), "sha256": sha256(upstream_bin)},
            "blood_binary": {"path": str(blood_bin), "sha256": sha256(blood_bin)},
            "fixture": "fullscreen tmux 140x30 deterministic loopback with priced small/large models; alpha title response is held until after the main turn and Ctrl+N switches to an unpersisted new session",
            "checks": checks,
            "upstream_checks": upstream["checks"],
            "blood_checks": blood["checks"],
            "rows": {"upstream": upstream["rows"], "blood": blood["rows"]},
            "capture_details": capture_details,
            "scope": "Late post-turn title completion across interactive session switch: the title worker is not canceled by turn end, SQL title/token/cost settlement mutates only the original alpha session, Ctrl+N remains unpersisted, additive post-turn usage is exact, and the alpha title event does not hijack the visible new session. Switch/final landing captures exclude only rows 1-4 as the documented process-random landing-logo mask.",
            "known_gaps": ["multiple simultaneous titled sessions, max-cost race breadth, shell-generated title replacement, and pixel parity remain open"],
        }
        artifact["passed_check_count"] = sum(1 for value in checks.values() if value is True)
        artifact["check_count"] = len(checks)
        artifact["passed"] = artifact["passed_check_count"] == artifact["check_count"]
        out = pathlib.Path("docs/ux/tui-session-title-switch-cost-proof-2027-01-02.json")
        out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"artifact": artifact["artifact"], "checks": checks, "passed": artifact["passed"], "rows": artifact["rows"], "upstream_checks": upstream["checks"], "blood_checks": blood["checks"], "capture_details": capture_details}, indent=2, sort_keys=True))
        return 0 if artifact["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
