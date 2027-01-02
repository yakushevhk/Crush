#!/usr/bin/env python3
"""Deterministic max-cost race proof for asynchronous title usage.

`max_cost_usd` is a Blood bootstrap/security extension absent from pinned
upstream. This harness therefore uses upstream only as an explicit unsupported
control and never claims upstream parity for the enforcement result.
"""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class RaceHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    @property
    def state(self):
        return self.server.race_state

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
        if kind == "main" and not self.state["title_complete"].wait(5):
            raise TimeoutError("title did not complete before main race window")
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        if kind == "title":
            pieces = [
                base.sse_chunk({"role": "assistant"}),
                base.sse_chunk({"content": "Race Title"}),
                base.sse_chunk({}, "stop"),
                base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}),
                "data: [DONE]\n\n",
            ]
        else:
            arguments = json.dumps({"command": "printf race > race-created", "description": "synthetic cost race probe"})
            pieces = [
                base.sse_chunk({"role": "assistant"}),
                base.sse_chunk({"tool_calls": [{"index": 0, "id": "call_race", "type": "function", "function": {"name": "bash", "arguments": arguments}}]}),
                base.sse_chunk({}, "tool_calls"),
                base.sse_chunk({}, usage={"prompt_tokens": 101, "completion_tokens": 7, "total_tokens": 108}),
                "data: [DONE]\n\n",
            ]
        for piece in pieces:
            self.write_piece(piece)
        if kind == "title":
            self.state["title_complete"].set()


def make_project(root, port):
    project = root / "project"
    project.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic benchmark fixture\n\nNo external data.\n")
    provider = {
        "type": "openai-compat",
        "base_url": f"http://127.0.0.1:{port}/v1",
        "api_key": "synthetic",
        "system_prompt_prefix": "shared-provider-prefix",
        "models": [
            {"id": "small-model", "pricing": {"input": 10.0, "output": 10.0}},
            {"id": "large-model", "pricing": {"input": 10.0, "output": 10.0}},
        ],
    }
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": provider},
        "models": {"large": {"provider": "local", "model": "large-model"}, "small": {"provider": "local", "model": "small-model"}},
        "options": {"max_cost_usd": 0.0011},
    }))
    return project


def invoke(binary, root, port):
    shutil.rmtree(root / "project", ignore_errors=True)
    project = make_project(root, port)
    data = root / "data"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir()
    env = os.environ.copy()
    env.update({"CRUSH_DISABLE_METRICS": "1", "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1", "NO_PROXY": "127.0.0.1,localhost"})
    started = time.monotonic()
    proc = subprocess.run(
        [str(binary), "--cwd", str(project), "--data-dir", str(data), "--yolo", "run", "-q", "cost race probe"],
        cwd=project, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=8,
    )
    return {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr, "wall_ms": round((time.monotonic() - started) * 1000, 3), "race_file": (project / "race-created").exists()}


def run_side(binary, root):
    server = ThreadingHTTPServer(("127.0.0.1", 0), RaceHandler)
    server.daemon_threads = True
    server.race_state = {"lock": threading.Lock(), "payloads": [], "title_complete": threading.Event()}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        run = invoke(binary, root, server.server_port)
        with server.race_state["lock"]:
            payloads = list(server.race_state["payloads"])
        main_count = sum(1 for entry in payloads if entry["kind"] == "main")
        title_count = sum(1 for entry in payloads if entry["kind"] == "title")
        prefix_exact = bool(payloads) and all(
            entry["payload"].get("messages") and entry["payload"]["messages"][0].get("role") == "system" and entry["payload"]["messages"][0].get("content") == "shared-provider-prefix"
            for entry in payloads
        )
        return {"run": run, "payloads": payloads, "main_count": main_count, "title_count": title_count, "prefix_exact": prefix_exact}
    finally:
        server.race_state["title_complete"].set()
        server.shutdown()
        server.server_close()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_title_cost_race.py UPSTREAM_BIN BLOOD_BIN")
    upstream_bin = pathlib.Path(sys.argv[1]).resolve()
    blood_bin = pathlib.Path(sys.argv[2]).resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-title-cost-race-"))
    try:
        upstream = run_side(upstream_bin, root)
        blood = run_side(blood_bin, root)
        expected_error = "crush: session cost limit reached: 0.00117 of 0.0011\n"
        blood_checks = {
            "same_provider_prefix_on_title_and_main": blood["prefix_exact"],
            "one_title_and_one_main_request": blood["title_count"] == 1 and blood["main_count"] == 1,
            "second_provider_request_stopped": blood["main_count"] == 1,
            "first_tool_already_executed": blood["run"]["race_file"] is True,
            "exact_hard_stop_stderr": blood["run"]["stderr"] == expected_error,
            "nonzero_exit": blood["run"]["returncode"] != 0,
        }
        artifact = {
            "artifact": "docs/ux/session-title-cost-race-proof-2027-01-02.json",
            "suite": "session_title_cost_race",
            "upstream_binary": {"path": str(upstream_bin), "sha256": sha256(upstream_bin)},
            "blood_binary": {"path": str(blood_bin), "sha256": sha256(blood_bin)},
            "fixture": "deterministic threaded loopback provider; large and small models share one provider and one system_prompt_prefix; title completion is guaranteed before the main first response, then the first main response executes one bash tool; pricing is input/output $10/M tokens, title cost 0.00009, first main cost 0.00108, max_cost_usd 0.0011",
            "blood_checks": blood_checks,
            "blood": {"run": blood["run"], "main_count": blood["main_count"], "title_count": blood["title_count"], "prefix_exact": blood["prefix_exact"]},
            "upstream_control": {"run": upstream["run"], "main_count": upstream["main_count"], "title_count": upstream["title_count"], "prefix_exact": upstream["prefix_exact"]},
            "upstream_control_note": "max_cost_usd is a Blood bootstrap/security extension not implemented by pinned upstream b97e2cce1646; upstream is recorded only as an unsupported control, not as a parity oracle for enforcement.",
            "scope": "Deterministic asynchronous title/main cost race at one provider prefix. Proves the process-level title worker's utility cost is atomically visible before the next main provider step and stops the second provider request with exact arithmetic 0.00108 + 0.00009 = 0.00117 >= 0.0011.",
        }
        artifact["passed_check_count"] = sum(1 for value in blood_checks.values() if value is True)
        artifact["check_count"] = len(blood_checks)
        artifact["passed"] = artifact["passed_check_count"] == artifact["check_count"]
        out = pathlib.Path("docs/ux/session-title-cost-race-proof-2027-01-02.json")
        out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"artifact": artifact["artifact"], "passed": artifact["passed"], "blood_checks": blood_checks, "blood": artifact["blood"], "upstream_control": artifact["upstream_control"]}, indent=2, sort_keys=True))
        return 0 if artifact["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
