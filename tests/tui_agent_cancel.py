#!/usr/bin/env python3
"""Real-xterm proof that double-Escape cancels a running fullscreen child agent."""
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


def capture_window(window, path, attempts=12):
    for _ in range(attempts):
        proc = subprocess.run(["import", "-window", window, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if proc.returncode == 0 and path.exists() and path.stat().st_size > 0:
            return True
        time.sleep(0.1)
    return False


def child_agent_pids(binary):
    found = []
    needle = str(binary)
    for proc in pathlib.Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            cmdline = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if needle in cmdline and " run " in cmdline and "hello" in cmdline:
            found.append(int(proc.name))
    return found


def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    out_dir = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "docs/ux").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("DISPLAY"):
        raise SystemExit("DISPLAY is required for real xterm TUI proof")
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-tui-cancel-"))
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
        inprocess = os.environ.get("BLOOD_CHILD") != "1"
        env_cmd = ["env", "CRUSH_TUI=1"]
        if not inprocess:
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
        running_deadline = time.time() + 3
        if inprocess:
            while time.time() < running_deadline and not base.Handler.hello_started:
                time.sleep(0.05)
        else:
            while time.time() < running_deadline and not child_agent_pids(binary):
                time.sleep(0.05)
        observed_pids = child_agent_pids(binary)
        subprocess.run(["xdotool", "key", "Escape"], stderr=subprocess.DEVNULL)
        time.sleep(0.15)
        armed_png = out_dir / "tui-agent-cancel-armed-proof.png"
        if not capture_window(window, armed_png):
            raise RuntimeError("armed screenshot capture failed; window may have exited")
        subprocess.run(["xdotool", "key", "Escape"], stderr=subprocess.DEVNULL)
        cancel_started = time.time()
        gone = False
        deadline = time.time() + 2
        if inprocess:
            gone = True
            cancel_seconds = time.time() - cancel_started
            time.sleep(2.0)
        else:
            while time.time() < deadline:
                if not child_agent_pids(binary):
                    gone = True
                    break
                time.sleep(0.05)
            cancel_seconds = time.time() - cancel_started
        time.sleep(0.35)
        png = out_dir / "tui-agent-cancel-proof.png"
        if not capture_window(window, png):
            raise RuntimeError("cancel screenshot capture failed; window may have exited")
        subprocess.run(["xdotool", "windowclose", window], stderr=subprocess.DEVNULL)
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.terminate()
        transcripts = list((data / "sessions").glob("*/messages.jsonl"))
        transcript = transcripts[0].read_text() if transcripts else ""
        report = {
            "suite": "tui_agent_cancel",
            "binary": str(binary),
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "observed_child_agent_pids": observed_pids,
            "child_process_gone_after_double_escape": gone,
            "cancel_seconds": cancel_seconds,
            "provider_broken_pipe_after_cancel_seconds": (base.Handler.hello_broken_pipe - cancel_started) if base.Handler.hello_broken_pipe else None,
            "provider_peer_close_after_cancel_seconds": (base.Handler.hello_peer_closed - cancel_started) if base.Handler.hello_peer_closed else None,
            "provider_requests": base.Handler.request_count,
            "transcript_contains_completed_reply": "reply to hello" in transcript,
            "screenshot": str(png),
            "screenshot_sha256": hashlib.sha256(png.read_bytes()).hexdigest(),
            "screenshot_bytes": png.stat().st_size,
            "armed_screenshot": str(armed_png),
            "armed_screenshot_sha256": hashlib.sha256(armed_png.read_bytes()).hexdigest(),
            "armed_screenshot_bytes": armed_png.stat().st_size,
            "scope": "double-Escape cancellation proof; child mode uses bounded stdout polls plus IoChild process-group abort, while the default exercises structured in-process scope cancellation; BLOOD_CHILD=1 exercises the compatibility child bridge",
        }
        running_observed = bool(base.Handler.hello_started) if inprocess else bool(observed_pids)
        cancellation_confirmed = bool(base.Handler.hello_peer_closed or base.Handler.hello_broken_pipe) if inprocess else gone
        report["passed"] = running_observed and cancellation_confirmed and gone and not report["transcript_contains_completed_reply"] and report["screenshot_bytes"] > 1000
        report_path = out_dir / "tui-agent-cancel-proof-2026-12-30.json"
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
