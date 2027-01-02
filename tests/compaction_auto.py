#!/usr/bin/env python3
"""Synthetic interactive automatic-compaction evidence for the Blood binary."""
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
from mock_edit_test_resume import sse_response_body


def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-auto-compaction-e2e-"))
    ready = threading.Event(); done = threading.Event()
    requests = []; errors = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
                requests.append(body)
                if body.get("tools"):
                    agent_count = sum(1 for q in requests if q.get("tools"))
                    if agent_count == 1:
                        msg = {"role": "assistant", "content": "first-answer-complete"}
                    elif agent_count == 2:
                        rendered = json.dumps(body)
                        assert "blood compaction summary" in rendered, rendered
                        assert "after compaction" in rendered, rendered
                        assert "original hidden task" not in rendered, rendered
                        msg = {"role": "assistant", "content": "post-compaction-complete"}
                    else:
                        raise AssertionError("unexpected agent request")
                else:
                    # As in the manual-compaction scenario, asynchronous title generation
                    # makes no-tools request order nondeterministic under piped input.
                    text = json.dumps(body)
                    if "You will generate a short title" in text:
                        content = "synthetic-title"
                    elif "Write the checkpoint for the conversation above" in text:
                        assert "original hidden task" in text, text
                        assert "first-answer-complete" in text, text
                        content = "blood compaction summary"
                    else:
                        raise AssertionError("unexpected utility request")
                    msg = {"role": "assistant", "content": content}
                count = len(requests)
                raw = sse_response_body(msg, body["model"], count)
                if body.get("tools") and sum(1 for q in requests if q.get("tools")) == 1:
                    # Automatic compaction must not depend on whether the asynchronous
                    # title request reached the one-threaded mock first. Pin the first
                    # coding turn at the exact threshold the scenario is testing.
                    text = raw.decode().replace('"prompt_tokens":11', '"prompt_tokens":12').replace('"total_tokens":13', '"total_tokens":14')
                    raw = text.encode()
                if body.get("tools") and sum(1 for q in requests if q.get("tools")) == 2:
                    # Keep the synthetic post-compaction round trip small. Otherwise a
                    # deliberately tiny 15-token test window legitimately asks for
                    # compaction after every later turn too, which is not the behavior
                    # this regression test is isolating.
                    text = raw.decode().replace('"prompt_tokens":14', '"prompt_tokens":1').replace('"total_tokens":16', '"total_tokens":3')
                    raw = text.encode()
                self.send_response(200); self.send_header("content-type", "text/event-stream"); self.send_header("content-length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
                if body.get("tools") and sum(1 for q in requests if q.get("tools")) == 2:
                    done.set()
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
            "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model", "pricing": {"input": 1.0, "output": 2.0}, "context_window": 15}]}},
            "models": {"large": {"provider": "local", "model": "synthetic-model"}, "small": {"provider": "local", "model": "synthetic-model"}},
        }))
        env = os.environ.copy()
        proc = subprocess.run(
            [str(binary), "--cwd", str(project), "--data-dir", str(data), "interactive", "--yolo"],
            input="original hidden task\nafter compaction\n/exit\n",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, timeout=40,
        )
        thread.join(8)
        session_dirs = [p for p in (data / "sessions").iterdir() if p.is_dir()] if (data / "sessions").exists() else []
        journal_entries = []
        if session_dirs:
            journal_entries = [json.loads(line) for line in (session_dirs[0] / "messages.jsonl").read_text().splitlines() if line.strip()]
        checkpoints = [m for m in journal_entries if "crush_compaction_checkpoint" in m.get("metadata_json", "")]
        meta_cost = 0.0
        if session_dirs:
            meta_cost = json.loads((session_dirs[0] / "session.json").read_text()).get("cost", 0.0)
        checks = {
            "exit_zero": proc.returncode == 0,
            "compact_printed": "auto-compacted session" in proc.stderr and "messages summarized" in proc.stderr,
            "post_compact_answer": "post-compaction-complete" in proc.stdout,
            "checkpoint_written": len(checkpoints) == 1 and "blood compaction summary" in checkpoints[0].get("content", ""),
            "cost_accounted": meta_cost > 0.0,
            "no_provider_errors": not errors,
        }
        report = {"suite": "compaction_auto", "passed": all(checks.values()), "checks": checks, "run": {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}, "provider_errors": errors, "request_count": len(requests), "journal_messages": len(journal_entries), "cost": meta_cost}
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)

if __name__ == "__main__":
    raise SystemExit(main())
