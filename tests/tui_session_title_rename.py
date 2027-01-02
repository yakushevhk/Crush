#!/usr/bin/env python3
"""Paired physical proof for interactive rename protection during delayed title generation."""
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


class TitleHandler(BaseHTTPRequestHandler):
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
        state = self.state
        with state["lock"]:
            state["payloads"].append(payload)
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        if not payload.get("tools"):
            self.write_piece(base.sse_chunk({"role": "assistant"}))
            if not state["title_release"].wait(7):
                raise TimeoutError("title release timed out")
            self.write_piece(base.sse_chunk({"content": "synthetic-title"}))
            self.write_piece(base.sse_chunk({}, "stop"))
            self.write_piece(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
            self.write_piece("data: [DONE]\n\n")
            return
        with state["lock"]:
            state["main_started"] = time.perf_counter()
        self.write_piece(base.sse_chunk({"role": "assistant"}))
        self.write_piece(base.sse_chunk({"content": "partial-main"}))
        if not state["release"].wait(7):
            raise TimeoutError("main release timed out")
        self.write_piece(base.sse_chunk({"content": " final-token"}))
        self.write_piece(base.sse_chunk({}, "stop"))
        self.write_piece(base.sse_chunk({}, usage={"prompt_tokens": 101, "completion_tokens": 7, "total_tokens": 108}))
        self.write_piece("data: [DONE]\n\n")


def wait_payload_count(state, count, timeout=6):
    deadline = time.time() + timeout
    while time.time() < deadline:
        with state["lock"]:
            if len(state["payloads"]) >= count:
                return True
        time.sleep(0.015)
    return False


def session_rows(data):
    db = data / "crush.db"
    if not db.exists():
        return []
    con = sqlite3.connect(db)
    try:
        return [dict(zip(("title", "prompt_tokens", "completion_tokens", "cost"), row)) for row in con.execute("select title,prompt_tokens,completion_tokens,cost from sessions order by created_at")]
    finally:
        con.close()


def run_side(binary, side, root, out_dir):
    server = ThreadingHTTPServer(("127.0.0.1", 0), TitleHandler)
    server.daemon_threads = True
    server.title_state = {"lock": threading.Lock(), "payloads": [], "release": threading.Event(), "title_release": threading.Event(), "main_started": 0.0}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    shutil.rmtree(root / "project", ignore_errors=True)
    project = bp.make_project(root, server.server_port)
    data = root / f"data-{side}"
    data.mkdir()
    result = {"side": side, "checks": {}}
    session = ""
    try:
        session, _pid = bp.launch(binary, side, project, data, 140, 30, f"titlelive{side}", global_data=root / f"global-{side}")
        result["checks"]["initial_ready"] = bp.wait_text(session, "NORMAL", timeout=8)[0]
        bp.type_prompt(session, "titleprobe")
        result["checks"]["provider_requests_started"] = wait_payload_count(server.title_state, 2, timeout=6)
        result["checks"]["partial_main_visible"] = bp.wait_token(session, "partial-main", timeout=5)[0]
        bp.send(session, "C-s")
        time.sleep(0.35)
        result["picker_open_raw"] = capture_sgr(session, out_dir / f"{side}-picker.sgr.txt")
        result["checks"]["picker_opened"] = "Sessions" in result["picker_open_raw"]
        bp.send(session, "C-r")
        time.sleep(0.2)
        result["rename_raw"] = capture_sgr(session, out_dir / f"{side}-rename.sgr.txt")
        result["checks"]["rename_mode_opened"] = "Rename this session?" in result["rename_raw"]
        bp.send(session, "X")
        time.sleep(0.08)
        bp.send(session, "Enter")
        time.sleep(0.3)
        bp.send(session, "Escape")
        time.sleep(0.25)
        server.title_state["title_release"].set()
        deadline = time.time() + 3
        title_seen = False
        while time.time() < deadline:
            raw = capture_sgr(session, out_dir / f"{side}-mid-candidate.sgr.txt")
            rows_now = session_rows(data)
            if "New SessionX" in raw and rows_now and rows_now[0]["prompt_tokens"] == 4:
                title_seen = True
                break
            time.sleep(0.04)
        result["checks"]["renamed_title_visible_before_turn_end"] = title_seen
        result["mid_raw"] = capture_sgr(session, out_dir / f"{side}-mid.sgr.txt")
        result["mid_rows"] = session_rows(data)
        result["checks"]["mid_single_session_row"] = len(result["mid_rows"]) == 1
        if result["mid_rows"]:
            row = result["mid_rows"][0]
            result["checks"]["mid_title_saved"] = row["title"] == "New SessionX"
            result["checks"]["mid_title_usage_saved"] = row["prompt_tokens"] == 4 and row["completion_tokens"] == 5
        server.title_state["title_release"].set()
        server.title_state["release"].set()
        result["checks"]["final_main_visible"] = bp.wait_token(session, "final-token", timeout=6)[0]
        result["checks"]["final_idle"] = bp.wait_idle(session, timeout=5)
        time.sleep(0.35)
        result["final_raw"] = capture_sgr(session, out_dir / f"{side}-final.sgr.txt")
        result["final_rows"] = session_rows(data)
        with server.title_state["lock"]:
            result["payloads"] = list(server.title_state["payloads"])
        result["checks"]["two_provider_requests"] = len(result["payloads"]) == 2
        kinds = sorted("agent" if payload.get("tools") else "title" for payload in result["payloads"])
        result["checks"]["one_title_one_agent_request"] = kinds == ["agent", "title"]
        result["checks"]["run_passed"] = all(value for key, value in result["checks"].items() if key != "run_passed")
        return result
    finally:
        server.title_state["release"].set()
        if session:
            subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown()
        server.server_close()


def compare_rows(upstream_rows, blood_rows):
    def norm(rows):
        return [{"title": row["title"], "prompt_tokens": row["prompt_tokens"], "completion_tokens": row["completion_tokens"], "cost": row["cost"]} for row in rows]
    return norm(upstream_rows) == norm(blood_rows)


def compare_payloads(upstream, blood):
    def norm(items):
        out = []
        for payload in items:
            copied = json.loads(json.dumps(payload))
            text = json.dumps(copied, sort_keys=True)
            # Project paths differ only by the side suffix. Normalize the common
            # temporary prefix while preserving prompt/system structure exactly.
            text = text.replace(str(upstream["project_marker"]), "<PROJECT>").replace(str(blood["project_marker"]), "<PROJECT>")
            out.append(json.loads(text))
        return sorted(out, key=lambda item: json.dumps(item, sort_keys=True))
    return norm(upstream["payloads"]) == norm(blood["payloads"])


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_session_title_rename.py UPSTREAM_BIN BLOOD_BIN")
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix="tui-title-live-proof-"))
    out_dir = pathlib.Path("docs/ux/tui-session-title-rename")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    try:
        upstream = run_side(upstream_bin, "upstream", root, out_dir)
        blood = run_side(blood_bin, "blood", root, out_dir)
        upstream["project_marker"] = root / "project"
        blood["project_marker"] = root / "project"
        capture_details = {}
        checks = {
            "upstream_run_passed": upstream["checks"].get("run_passed") is True,
            "blood_run_passed": blood["checks"].get("run_passed") is True,
            "mid_sql_rows_exact": compare_rows(upstream["mid_rows"], blood["mid_rows"]),
            "final_sql_rows_exact": compare_rows(upstream["final_rows"], blood["final_rows"]),
            "provider_payloads_exact": compare_payloads(upstream, blood),
        }
        for stage in ("mid", "final"):
            detail = compare_sgr_lines(upstream[f"{stage}_raw"].splitlines(), blood[f"{stage}_raw"].splitlines(), canonical=True, normalize_placeholders=True)
            capture_details[stage] = detail
            checks[f"{stage}_cell_sgr_exact"] = detail["rows"] == 0 and detail["cells"] == 0
        artifact = {
            "artifact": "docs/ux/tui-session-title-rename-proof-2027-01-01.json",
            "suite": "tui_session_title_rename",
            "upstream_sha": UPSTREAM_SHA,
            "upstream_binary": {"path": str(upstream_bin), "sha256": sha256(upstream_bin)},
            "blood_binary": {"path": str(blood_bin), "sha256": sha256(blood_bin)},
            "fixture": "fullscreen tmux 140x30 deterministic loopback; title response is held while the user renames the session, then released while the first main response remains open",
            "checks": checks,
            "upstream_checks": upstream["checks"],
            "blood_checks": blood["checks"],
            "mid_rows": {"upstream": upstream["mid_rows"], "blood": blood["mid_rows"]},
            "final_rows": {"upstream": upstream["final_rows"], "blood": blood["final_rows"]},
            "capture_details": capture_details,
            "scope": "Interactive first-prompt rename race: user-chosen title is preserved while delayed background title generation still saves utility usage mid-turn; sidebar update, final assistant-step ownership, exact provider payload multiset, and canonical terminal cell+SGR comparison after the picker is closed. Cancellation, delayed-title shutdown, picker row visual breadth, and pixel parity remain separate gaps.",
        }
        artifact["passed_check_count"] = sum(1 for value in checks.values() if value is True)
        artifact["check_count"] = len(checks)
        artifact["passed"] = artifact["passed_check_count"] == artifact["check_count"]
        out = pathlib.Path("docs/ux/tui-session-title-rename-proof-2027-01-01.json")
        out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"artifact": artifact["artifact"], "checks": checks, "passed": artifact["passed"], "upstream_checks": upstream["checks"], "blood_checks": blood["checks"], "mid_rows": artifact["mid_rows"], "final_rows": artifact["final_rows"]}, indent=2, sort_keys=True))
        return 0 if artifact["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
