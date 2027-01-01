#!/usr/bin/env python3
"""Paired physical proof for signal cancellation after a completed tool input."""
import hashlib
import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import session_sqlite_error_finish_settlement as refusal
import tui_agent_subprocess as base
from session_sqlite_live_lifecycle import normalized_rows, raw_rows


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def sse(items):
    return "".join("data: " + json.dumps(item, separators=(",", ":")) + "\n\n" for item in items) + "data: [DONE]\n\n"


def title_body():
    return "".join([
        base.sse_chunk({"role": "assistant"}),
        base.sse_chunk({"content": "title"}),
        base.sse_chunk({}, "stop"),
        "data: [DONE]\n\n",
    ]).encode()


def tool_body(prompt):
    script = "hook_probe.py" if "prehooksig" in prompt else "tool_probe.py"
    args = {"command": f"python3 {script} bash", "description": "Signal cancellation tool"}
    return sse([
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "tool-signal-cancel", "type": "function", "function": {"name": "bash", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}},
    ]).encode()


class ToolSignalHandler(BaseHTTPRequestHandler):
    errors = []
    chat_payloads = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
            type(self).chat_payloads.append(payload)
            if not payload.get("tools"):
                body = title_body()
            else:
                user_text = "".join(str(message.get("content", "")) for message in payload.get("messages", []) if message.get("role") == "user")
                body = tool_body(user_text)
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception as exc:
            type(self).errors.append(repr(exc))


def pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def write_probe_scripts(project):
    (project / "tool-events.log").write_text("")
    (project / "hook-events.log").write_text("")
    (project / "tool_probe.py").write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys, time
log_path = pathlib.Path(__file__).resolve().parent / "tool-events.log"
if sys.argv[1] == "bash":
    with open(log_path, "a") as log:
        log.write(json.dumps({"event":"bash-started","pid":os.getpid()}, separators=(",", ":")) + "\\n")
    time.sleep(10)
''')
    (project / "hook_probe.py").write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys, time
log_path = pathlib.Path(__file__).resolve().parent / "hook-events.log"
def log_event(payload):
    with open(log_path, "a") as log:
        log.write(json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\\n")
mode = sys.argv[1]
if mode == "bash":
    log_event({"event":"bash-started","pid":os.getpid()})
    print("bash should not run")
    sys.exit(0)
payload = json.load(sys.stdin)
log_event({
    "event": "pre-started",
    "pid": os.getpid(),
    "payload": payload,
    "env_event": os.environ.get("CRUSH_EVENT", ""),
    "env_tool": os.environ.get("CRUSH_TOOL_NAME", ""),
    "env_command": os.environ.get("CRUSH_TOOL_INPUT_COMMAND", ""),
})
time.sleep(10)
log_event({"event":"pre-finished","pid":os.getpid()})
print(json.dumps({"context":"hook finished despite cancel"}, separators=(",", ":")))
''')
    (project / "tool_probe.py").chmod(0o755)
    (project / "hook_probe.py").chmod(0o755)


def launch_side(binary, side_root, port, scenario):
    side_root.mkdir(parents=True)
    project = bp.make_project(side_root, port)
    write_probe_scripts(project)
    config = json.loads((project / "crush.json").read_text())
    command = "python3 hook_probe.py bash" if scenario == "prehook" else "python3 tool_probe.py bash"
    config["permissions"]["safe_commands"].append(command)
    if scenario == "prehook":
        config["hooks"] = {
            "PreToolUse": [{"name": "cancel-pre", "matcher": "^bash$", "command": "python3 hook_probe.py pre", "timeout": 30, "on_error": "deny"}],
        }
    (project / "crush.json").write_text(json.dumps(config))
    data = side_root / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    prompt = "prehooksig" if scenario == "prehook" else "bashsig"
    cmd = [binary, "--cwd", str(project), "--data-dir", str(data), "--yolo", "run", "-q", prompt]
    proc = subprocess.Popen(cmd, cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL)
    return proc, project, data


def read_events(path):
    events = []
    for line in path.read_text().splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return events


def normalized_hook_payloads(events):
    payloads = []
    for event in events:
        if event.get("event") != "pre-started":
            continue
        payload = dict(event.get("payload", {}))
        payload["session_id"] = "<session>"
        payload["cwd"] = "<project>"
        payloads.append(payload)
    return payloads


def observe(binary, root, port, sig, scenario, payload_start):
    started = time.monotonic()
    proc, project, data = launch_side(binary, root, port, scenario)
    probe = project / ("hook-events.log" if scenario == "prehook" else "tool-events.log")
    expected_event = "pre-started" if scenario == "prehook" else "bash-started"
    start_ok = False
    deadline = time.monotonic() + 2.5
    events = []
    while time.monotonic() < deadline:
        events = read_events(probe)
        if any(event.get("event") == expected_event for event in events):
            start_ok = True
            break
        time.sleep(0.02)
    time.sleep(0.1)
    signal_started = time.monotonic()
    if start_ok:
        proc.send_signal(sig)
    try:
        stdout, stderr = proc.communicate(timeout=2.5)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
    cancel_latency = time.monotonic() - signal_started
    elapsed = time.monotonic() - started
    events = read_events(probe)
    started_event = next((event for event in events if event.get("event") == expected_event), {})
    target_pid = int(started_event.get("pid", 0) or 0)
    return {
        "proc": proc,
        "stdout": stdout,
        "stderr": stderr,
        "start_ok": start_ok,
        "request_count": sum(1 for payload in ToolSignalHandler.chat_payloads[payload_start:] if payload.get("tools")),
        "cancel_latency": cancel_latency,
        "elapsed": elapsed,
        "events": events,
        "hook_payloads": normalized_hook_payloads(events),
        "target_pid": target_pid,
        "target_alive": pid_alive(target_pid),
        "final_rows": raw_rows(data / "crush.db"),
        "final_normalized": normalized_rows(data / "crush.db", project),
        "session_usage": refusal.session_usage(data / "crush.db"),
        "cancel_file_leftovers": len(list(data.glob("run-signal-cancel-*"))),
    }


def main():
    if len(sys.argv) != 3:
        print("usage: session_sqlite_tool_signal_cancel.py UPSTREAM_BIN BLOOD_BIN", file=sys.stderr)
        return 2
    upstream_bin, blood_bin = sys.argv[1:3]
    ToolSignalHandler.errors = []
    ToolSignalHandler.chat_payloads = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), ToolSignalHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-tool-signal-cancel-proof-"))
    scenarios = ["prehook", "bash"]
    signals = [("sigint", signal.SIGINT, 130), ("sigterm", signal.SIGTERM, 143), ("sighup", signal.SIGHUP, 129)]
    results = {}
    for scenario in scenarios:
        results[scenario] = {}
        for key, sig, _status in signals:
            payload_start = len(ToolSignalHandler.chat_payloads)
            results[scenario][key] = {"upstream": observe(upstream_bin, root / scenario / key / "upstream", server.server_port, sig, scenario, payload_start)}
            payload_start = len(ToolSignalHandler.chat_payloads)
            results[scenario][key]["blood"] = observe(blood_bin, root / scenario / key / "blood", server.server_port, sig, scenario, payload_start)
    server.shutdown()
    server.server_close()
    thread.join(3)

    comparisons = []
    def check(name, ok, detail=None):
        comparisons.append({"name": name, "pass": bool(ok), "detail": detail})

    for scenario in scenarios:
        for key, _sig, expected_status in signals:
            upstream = results[scenario][key]["upstream"]
            blood = results[scenario][key]["blood"]
            for side, item in (("upstream", upstream), ("blood", blood)):
                prefix = f"{scenario} {key} {side}"
                check(f"{prefix} execution boundary reached before signal", item["start_ok"])
                check(f"{prefix} exactly one provider tool request", item["request_count"] == 1, item["request_count"])
                check(f"{prefix} exits with 128 plus signal", item["proc"].returncode == expected_status, item["proc"].returncode)
                check(f"{prefix} stdout is final newline", item["stdout"] == "\n", repr(item["stdout"]))
                check(f"{prefix} stderr empty", not item["stderr"], item["stderr"][-500:])
                usage_rows = item["session_usage"]
                usage_exact = len(usage_rows) == 1 and (usage_rows[0][0], usage_rows[0][1]) == (0, 0)
                check(f"{prefix} canceled in-flight step contributes zero usage", usage_exact, usage_rows)
                check(f"{prefix} cancellation is prompt", item["cancel_latency"] < 1.0, item["cancel_latency"])
                check(f"{prefix} process does not wait for ten-second child", item["elapsed"] < 2.5, item["elapsed"])
                check(f"{prefix} child process is gone", item["target_pid"] > 0 and not item["target_alive"], {"pid": item["target_pid"], "alive": item["target_alive"]})
                check(f"{prefix} internal cancel file is cleaned up", item["cancel_file_leftovers"] == 0, item["cancel_file_leftovers"])
                if scenario == "prehook":
                    check(f"{prefix} blocked prehook does not finish", not any(event.get("event") == "pre-finished" for event in item["events"]))
                    check(f"{prefix} bash behind prehook never starts", not any(event.get("event") == "bash-started" for event in item["events"]))
                    hook_env = next((event for event in item["events"] if event.get("event") == "pre-started"), {})
                    env_exact = hook_env.get("env_event") == "PreToolUse" and hook_env.get("env_tool") == "bash" and hook_env.get("env_command") == "python3 hook_probe.py bash"
                    check(f"{prefix} prehook environment exact", env_exact, hook_env)
            check(f"{scenario} {key} upstream and blood final normalized SQL rows exactly match", upstream["final_normalized"] == blood["final_normalized"], {"upstream": upstream["final_normalized"], "blood": blood["final_normalized"]})
            if scenario == "prehook":
                check(f"{scenario} {key} prehook payload exact", upstream["hook_payloads"] == blood["hook_payloads"], {"upstream": upstream["hook_payloads"], "blood": blood["hook_payloads"]})
    check("mock server errors empty", not ToolSignalHandler.errors, ToolSignalHandler.errors)

    artifact = {
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "comparisons": comparisons,
        "passed": sum(1 for item in comparisons if item["pass"]),
        "total": len(comparisons),
        "cases": {
            scenario: {
                key: {
                    side: {field: results[scenario][key][side][field] for field in ("stdout", "cancel_latency", "elapsed", "session_usage", "cancel_file_leftovers", "hook_payloads", "final_normalized")}
                    for side in ("upstream", "blood")
                }
                for key, _sig, _status in signals
            }
            for scenario in scenarios
        },
        "scope": "Paired non-interactive loopback proof. The mock provider completes one bash tool input in a single stream. In the prehook variant a fail-closed PreToolUse hook starts and sleeps before the bash command can execute; in the bash variant the bash child itself starts and sleeps. The harness then sends SIGINT/SIGTERM/SIGHUP and verifies durable canceled settlement, no hook metadata leakage, zero in-flight usage, process cleanup, exact stdout/stderr, 128+signal statuses, and exact final normalized SQL rows.",
        "known_gaps": [
            "cancellation while response headers or connection establishment are still blocked, signal delivery races in the first asynchronous output milliseconds, second-signal/forced-quit behavior, interactive Escape timing breadth, cancellation after some parallel tool results but before others, crash/power-loss repair, and pixel parity remain open",
        ],
    }
    out = pathlib.Path("docs/ux/session-sqlite-tool-signal-cancel-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    failed = [item for item in comparisons if not item["pass"]]
    print(json.dumps({"passed": not failed, "failed": failed, "artifact": str(out)}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
