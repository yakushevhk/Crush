#!/usr/bin/env python3
"""Paired upstream/Blood terminal cell+SGR capture harness.

Uses deterministic loopback provider traffic and identical terminal dimensions.
The artifacts are terminal grids with SGR state, not font-dependent screenshots.
"""
import difflib
from cell_sgr_compare import compare_sgr_lines
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base


class VisualHandler(base.BaseHTTPRequestHandler):
    request_count = 0
    request_prompts = []
    hello_started = 0.0

    def log_message(self, *args):
        pass

    def do_POST(self):
        type(self).request_count += 1
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        contents = [str(m.get("content", "")) for m in payload.get("messages", [])]
        joined = "\n".join(contents)
        prompt = "hello" if payload.get("tools") and "hello" in joined else ""
        type(self).request_prompts.append(prompt or "other")
        if prompt == "hello":
            type(self).hello_started = time.time()
            reply = "reply to **hello** with `code` and [link](https://example.com)\n\n- item *italic*\n> quote ~~old~~"
        else:
            reply = "reply to request"
        body = (
            base.sse_chunk({"role": "assistant"})
            + base.sse_chunk({"content": reply})
            + base.sse_chunk({}, "stop")
            + base.sse_chunk({}, usage={"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3})
            + "data: [DONE]\n\n"
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def tmux(*args, check=True):
    return subprocess.run(["tmux", *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=check)


def capture(session, path):
    proc = tmux("capture-pane", "-t", session, "-e", "-p")
    path.write_text(proc.stdout)
    plain = tmux("capture-pane", "-t", session, "-p")
    path.with_suffix(".plain.txt").write_text(plain.stdout)
    return proc.stdout


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-dev").resolve()
    out_dir = pathlib.Path(sys.argv[3] if len(sys.argv) > 3 else "docs/visual-parity").resolve()
    width = int(os.environ.get("PARITY_WIDTH", "80"))
    height = int(os.environ.get("PARITY_HEIGHT", "24"))
    out_dir.mkdir(parents=True, exist_ok=True)
    root = pathlib.Path("/tmp/crush-visual-parity-fixture")
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    VisualHandler.request_count = 0
    VisualHandler.request_prompts = []
    VisualHandler.hello_started = 0.0
    server = ThreadingHTTPServer(("127.0.0.1", 0), VisualHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    sessions = []
    try:
        project = root / "project"
        project.mkdir(parents=True)
        (project / "AGENTS.md").write_text("# Synthetic fixture\n\nDeterministic visual parity fixture.\n")
        (project / "crush.json").write_text(json.dumps({
            "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
            "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        }))
        for side in ("upstream", "blood"):
            (root / side / "data").mkdir(parents=True)
        commands = {
            "upstream": f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{upstream}' --cwd '{project}' --data-dir '{root}/upstream/data' --yolo",
            "blood": f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1{' CRUSH_TUI_CHILD=1' if os.environ.get('BLOOD_CHILD') == '1' else ''} '{blood}' --cwd '{project}' --data-dir '{root}/blood/data' interactive --yolo",
        }
        for side in ("upstream", "blood"):
            session = f"crush-{side}-{os.getpid()}"
            sessions.append(session)
            tmux("new-session", "-d", "-s", session, "-x", width, "-y", height, commands[side] + "; printf '\\n[exit]\\n'; sleep 3600")
        time.sleep(2.0)
        artifacts = {}
        for side in ("upstream", "blood"):
            session = f"crush-{side}-{os.getpid()}"
            initial = out_dir / f"{side}-initial-{width}x{height}.sgr.txt"
            artifacts[f"{side}_initial"] = capture(session, initial)
            tmux("send-keys", "-t", session, "hello")
            tmux("send-keys", "-t", session, "Enter")
        time.sleep(0.6)
        for side in ("upstream", "blood"):
            session = f"crush-{side}-{os.getpid()}"
            mid = out_dir / f"{side}-mid-{width}x{height}.sgr.txt"
            artifacts[f"{side}_mid"] = capture(session, mid)
        time.sleep(4.0)
        for side in ("upstream", "blood"):
            session = f"crush-{side}-{os.getpid()}"
            final = out_dir / f"{side}-final-{width}x{height}.sgr.txt"
            artifacts[f"{side}_final"] = capture(session, final)
        diff = list(difflib.unified_diff(
            artifacts["upstream_final"].splitlines(), artifacts["blood_final"].splitlines(),
            fromfile="upstream", tofile="blood", lineterm="",
        ))
        diff_path = out_dir / f"final-diff-{width}x{height}.txt"
        diff_path.write_text("\n".join(diff) + ("\n" if diff else ""))
        files = sorted(out_dir.glob(f"*{width}x{height}*"))
        upstream_sgr_lines = artifacts["upstream_final"].splitlines()
        blood_sgr_lines = artifacts["blood_final"].splitlines()
        raw_sgr = compare_sgr_lines(upstream_sgr_lines, blood_sgr_lines, canonical=False)
        canonical_sgr = compare_sgr_lines(upstream_sgr_lines, blood_sgr_lines, canonical=True, normalize_placeholders=True)
        report = {
            "suite": "visual_parity_cell_sgr",
            "width": width,
            "height": height,
            "upstream_binary": str(upstream),
            "blood_binary": str(blood),
            "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
            "blood_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
            "provider_requests": VisualHandler.request_count,
            "request_prompts": VisualHandler.request_prompts,
            "files": {p.name: {"sha256": sha(p), "bytes": p.stat().st_size} for p in files},
            "final_diff_lines": len(diff),
            "raw_sgr_mismatch_rows": raw_sgr["rows"],
            "raw_sgr_mismatch_cells": raw_sgr["cells"],
            "canonical_sgr_mismatch_rows": canonical_sgr["rows"],
            "canonical_sgr_mismatch_cells": canonical_sgr["cells"],
            "canonical_sgr_details": canonical_sgr["details"],
            "passed": (
                canonical_sgr["rows"] == 0 and canonical_sgr["cells"] == 0
                and VisualHandler.request_count == 4
                and sorted(VisualHandler.request_prompts) == ["hello", "hello", "other", "other"]
            ),
            "scope": "paired deterministic terminal cell+SGR capture; PASS means the final visually significant cell+SGR grid and provider interaction counts match; cross-side startup request ordering is asynchronous, so prompt kinds are compared as a multiset; visually irrelevant foreground/bold/italic pen state on blank cells is excluded by the canonical comparator",
        }
        report_path = out_dir / f"visual-parity-{width}x{height}.json"
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    finally:
        for session in sessions:
            subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
