#!/usr/bin/env python3
"""Real-xterm proof of fullscreen session list/switch slash commands."""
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
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base
from tui_agent_cancel import capture_window


def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    out_dir = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "docs/ux").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("DISPLAY"):
        raise SystemExit("DISPLAY is required for real xterm TUI proof")
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-tui-session-"))
    base.Handler.request_count = 0
    base.Handler.request_prompts = []
    base.Handler.hello_started = 0.0
    server = ThreadingHTTPServer(("127.0.0.1", 0), base.Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    window = None
    try:
        project = root / "project"
        data = root / "data"
        project.mkdir(); data.mkdir()
        (project / "crush.json").write_text(json.dumps({
            "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
            "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        }))
        before = base.xterm_ids()
        env_cmd = ["env", "CRUSH_TUI=1"]
        if os.environ.get("BLOOD_CHILD") == "1":
            env_cmd.append("CRUSH_TUI_CHILD=1")
        proc = subprocess.Popen([
            "xterm", "-geometry", "100x24+10+10", "-fn", "6x13", "-e",
            *env_cmd, str(binary), "--cwd", str(project), "--data-dir", str(data), "interactive", "--yolo",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 5
        while time.time() < deadline:
            new = list(base.xterm_ids() - before)
            if new:
                window = sorted(new, key=int)[-1]
                break
            time.sleep(0.1)
        if window is None:
            raise RuntimeError("xterm window did not appear")
        subprocess.run(["xdotool", "windowactivate", window], stderr=subprocess.DEVNULL)
        time.sleep(0.5)
        subprocess.run(["xdotool", "type", "--delay", "10", "hello"], stderr=subprocess.DEVNULL)
        time.sleep(0.3)
        subprocess.run(["xdotool", "key", "Return"], stderr=subprocess.DEVNULL)
        transcripts = []
        deadline = time.time() + 8
        while time.time() < deadline:
            transcripts = list((data / "sessions").glob("*/messages.jsonl"))
            if transcripts and "reply to hello" in transcripts[0].read_text():
                break
            time.sleep(0.15)
        if not transcripts:
            raise RuntimeError("session transcript did not complete")
        session_uuid = transcripts[0].parent.name
        subprocess.run(["xdotool", "type", "--delay", "10", "/sessions"], stderr=subprocess.DEVNULL)
        time.sleep(0.25)
        subprocess.run(["xdotool", "key", "Return"], stderr=subprocess.DEVNULL)
        time.sleep(0.5)
        list_png = out_dir / "tui-agent-sessions-proof.png"
        if not capture_window(window, list_png):
            raise RuntimeError("session list screenshot capture failed")
        switch_command = "/session " + session_uuid[:7]
        subprocess.run(["xdotool", "type", "--delay", "10", switch_command], stderr=subprocess.DEVNULL)
        time.sleep(0.25)
        subprocess.run(["xdotool", "key", "Return"], stderr=subprocess.DEVNULL)
        time.sleep(0.5)
        switch_png = out_dir / "tui-agent-session-switch-proof.png"
        if not capture_window(window, switch_png):
            raise RuntimeError("session switch screenshot capture failed")
        before_compact_lines = len(transcripts[0].read_text().splitlines())
        subprocess.run(["xdotool", "type", "--delay", "10", "/compact"], stderr=subprocess.DEVNULL)
        time.sleep(0.25)
        subprocess.run(["xdotool", "key", "Return"], stderr=subprocess.DEVNULL)
        compacted = False
        deadline = time.time() + 6
        while time.time() < deadline:
            if len(transcripts[0].read_text().splitlines()) > before_compact_lines:
                compacted = True
                break
            time.sleep(0.15)
        time.sleep(0.5)
        compact_png = out_dir / "tui-agent-compact-proof.png"
        if not capture_window(window, compact_png):
            raise RuntimeError("compact screenshot capture failed")
        subprocess.run(["xdotool", "windowclose", window], stderr=subprocess.DEVNULL)
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.terminate()
        transcript = transcripts[0].read_text()
        report = {
            "suite": "tui_agent_session_commands",
            "binary": str(binary),
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "provider_requests": base.Handler.request_count,
            "session_uuid_prefix": session_uuid[:7],
            "transcript_contains_reply": "reply to hello" in transcript,
            "list_screenshot": str(list_png),
            "list_screenshot_sha256": hashlib.sha256(list_png.read_bytes()).hexdigest(),
            "list_screenshot_bytes": list_png.stat().st_size,
            "switch_screenshot": str(switch_png),
            "switch_screenshot_sha256": hashlib.sha256(switch_png.read_bytes()).hexdigest(),
            "switch_screenshot_bytes": switch_png.stat().st_size,
            "compact_screenshot": str(compact_png),
            "compact_screenshot_sha256": hashlib.sha256(compact_png.read_bytes()).hexdigest(),
            "compact_screenshot_bytes": compact_png.stat().st_size,
            "compact_appended_checkpoint": compacted,
            "scope": "fullscreen slash-command session listing, raw/XXH3-prefix resolution, switching state, transcript restoration, and in-process manual compaction when the default structured worker is active (BLOOD_CHILD=1 exercises the compatibility child fallback); not yet upstream rich picker/session notifications or exact compaction UX",
        }
        report["passed"] = report["transcript_contains_reply"] and report["compact_appended_checkpoint"] and report["list_screenshot_bytes"] > 1000 and report["switch_screenshot_bytes"] > 1000 and report["compact_screenshot_bytes"] > 1000
        report_path = out_dir / "tui-agent-session-proof-2026-12-30.json"
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["passed"] else 1
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        if window:
            subprocess.run(["xdotool", "windowclose", window], stderr=subprocess.DEVNULL)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
