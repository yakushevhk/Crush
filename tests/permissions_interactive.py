#!/usr/bin/env python3
"""Synthetic interactive permission ask/session-grant workflow evidence."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from mock_edit_test_resume import sse_response_body, tool_message


def run_case(binary, answer, expect_second_execution):
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-permission-e2e-"))
    ready = threading.Event(); done = threading.Event()
    requests = []; errors = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
                requests.append(body)
                if not body.get("tools"):
                    msg = {"role": "assistant", "content": "synthetic-title"}; count = 0
                else:
                    count = sum(1 for q in requests if q.get("tools"))
                    if count == 1:
                        msg = tool_message("bash1", "bash", {"description": "synthetic permission probe", "command": "printf permission-hit"})
                    elif count == 2 and not expect_second_execution:
                        transcript = json.dumps(body)
                        assert "User denied permission" in transcript, transcript
                        msg = {"role": "assistant", "content": "permission-workflow-complete"}
                    elif count == 2:
                        msg = tool_message("bash2", "bash", {"description": "synthetic permission probe", "command": "printf permission-hit"})
                    elif count == 3:
                        transcript = json.dumps(body)
                        assert transcript.count("permission-hit") >= 2, transcript
                        msg = {"role": "assistant", "content": "permission-workflow-complete"}
                    else:
                        raise AssertionError("unexpected agent request")
                raw = sse_response_body(msg, body["model"], count)
                self.send_response(200); self.send_header("content-type", "text/event-stream"); self.send_header("content-length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
                if count == (2 if not expect_second_execution else 3): done.set()
            except Exception as exc:
                errors.append(repr(exc)); done.set()
                try:
                    raw = json.dumps({"error": {"message": repr(exc)}}).encode()
                    self.send_response(500); self.send_header("content-length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
                except Exception: pass
        def log_message(self, *args): pass
    server = HTTPServer(("127.0.0.1", 0), Handler)
    def serve():
        ready.set()
        while not done.is_set(): server.handle_request()
        server.server_close()
    thread = threading.Thread(target=serve, daemon=True); thread.start(); ready.wait(5)
    try:
        project = root / "project"; project.mkdir()
        data = root / "data"; data.mkdir()
        (project / "crush.json").write_text(json.dumps({
            "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
            "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        }))
        env = os.environ.copy()
        repeated_answer = (answer + "\n") if answer == "y" else ""
        followup = "continue\n" if answer == "n" else ""
        interactive_input = f"run permission probe\n{answer}\n{repeated_answer}{followup}/exit\n"
        proc = subprocess.run(
            [str(binary), "--cwd", str(project), "--data-dir", str(data), "interactive"],
            input=interactive_input,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, timeout=35,
        )
        thread.join(8)
        return {
            "returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr,
            "prompt_count": proc.stdout.count("Permission required"),
            "agent_requests": sum(1 for q in requests if q.get("tools")), "errors": errors,
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    session = run_case(binary, "s", True)
    once = run_case(binary, "y", True)
    deny = run_case(binary, "n", False)
    checks = {
        "session_case_exit_zero": session["returncode"] == 0,
        "session_case_one_prompt": session["prompt_count"] == 1,
        "session_case_completed": "permission-workflow-complete" in session["stdout"],
        "session_case_no_errors": not session["errors"],
        "once_case_exit_zero": once["returncode"] == 0,
        "once_case_two_prompts": once["prompt_count"] == 2,
        "once_case_completed": "permission-workflow-complete" in once["stdout"],
        "once_case_no_errors": not once["errors"],
        "deny_case_exit_zero": deny["returncode"] == 0,
        "deny_case_one_prompt": deny["prompt_count"] == 1,
        "deny_case_two_agent_requests": deny["agent_requests"] == 2,
        "deny_case_completed": "permission-workflow-complete" in deny["stdout"],
        "deny_case_no_errors": not deny["errors"],
    }
    report = {"suite": "permissions_interactive", "passed": all(checks.values()), "checks": checks, "session": session, "once": once, "deny": deny}
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
