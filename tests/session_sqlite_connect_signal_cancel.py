#!/usr/bin/env python3
"""Paired physical proof for signal cancellation during TCP connection establishment.

The proof re-executes itself inside an unprivileged user+network namespace and
drops only the synthetic loopback provider port there. No host firewall or
external network is touched.
"""
import hashlib
import os
import json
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


class ConnectCancelHandler(BaseHTTPRequestHandler):
    errors = []
    chat_payloads = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
            type(self).chat_payloads.append(payload)
            if not payload.get("tools"):
                body = "".join([
                    base.sse_chunk({"role": "assistant"}),
                    base.sse_chunk({"content": "title"}),
                    base.sse_chunk({}, "stop"),
                    "data: [DONE]\n\n",
                ]).encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            # The namespace firewall drops SYN packets to this port, so a
            # correct test never reaches this branch. If one does, fail it
            # closed by recording the unexpected request and never responding.
            type(self).errors.append("unexpected request reached dropped provider port")
            time.sleep(3.0)
        except Exception as exc:
            type(self).errors.append(repr(exc))


def empty_assistant_state(rows):
    assistant_rows = 0
    saw_empty = False
    for role, parts, *_rest in rows:
        if role != "assistant":
            continue
        assistant_rows += 1
        if json.loads(parts) == []:
            saw_empty = True
    return assistant_rows == 1 and saw_empty


def connect_cancel_settled(rows):
    assistant_rows = 0
    saw_exact_cancel_finish = False
    saw_streamed_content = False
    for role, parts, *_rest in rows:
        if role != "assistant":
            continue
        assistant_rows += 1
        parsed = json.loads(parts)
        if len(parsed) == 1:
            part = parsed[0]
            data = part.get("data", {})
            saw_exact_cancel_finish = part.get("type") == "finish" and data.get("reason") == "canceled" and data.get("message") == "User canceled request"
        for part in parsed:
            if part.get("type") in {"text", "tool_call"}:
                saw_streamed_content = True
    return assistant_rows == 1 and saw_exact_cancel_finish and not saw_streamed_content


def launch_side(binary, side_root, port, title_port):
    side_root.mkdir(parents=True)
    project = bp.make_project(side_root, port)
    config_path = project / "crush.json"
    config = json.loads(config_path.read_text())
    config["providers"]["title"] = {"type": "openai-compat", "base_url": f"http://127.0.0.1:{title_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}
    config["models"]["small"] = {"provider": "title", "model": "synthetic-model"}
    config_path.write_text(json.dumps(config))
    (project / "a.txt").write_text("alpha\nbeta\ngamma\n")
    data = side_root / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    command = [binary, "--cwd", str(project), "--data-dir", str(data), "--yolo", "run", "-q", "errorsql"]
    proc = subprocess.Popen(command, cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL)
    return proc, project, data


def reexec_in_network_namespace():
    if os.environ.get("CRUSH_CONNECT_SIGNAL_NETNS") == "1":
        return
    env = os.environ.copy()
    env["CRUSH_CONNECT_SIGNAL_NETNS"] = "1"
    argv = ["unshare", "-Urn", sys.executable, str(pathlib.Path(__file__).resolve()), *sys.argv[1:]]
    os.execvpe("unshare", argv, env)


def syn_sent_count(port):
    wanted = f"{port:04X}"
    count = 0
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = pathlib.Path(table).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) > 3 and parts[2].rsplit(":", 1)[-1].upper() == wanted and parts[3] == "02":
                count += 1
    return count


def prepare_namespace_firewall(port):
    subprocess.run(["ip", "link", "set", "lo", "up"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["iptables", "-A", "OUTPUT", "-p", "tcp", "--dport", str(port), "-j", "DROP"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def observe(binary, root, port, title_port, sig, payload_start):
    started = time.monotonic()
    proc, project, data = launch_side(binary, root, port, title_port)
    db = data / "crush.db"
    assistant_ok = False
    connect_ok = False
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        try:
            if empty_assistant_state(raw_rows(db)):
                assistant_ok = True
        except Exception:
            pass
        connect_ok = syn_sent_count(port) > 0
        if assistant_ok and connect_ok:
            break
        time.sleep(0.02)
    # Stay far inside the kernel's dropped-SYN retry window while giving
    # upstream's asynchronous database writer time to publish the row.
    time.sleep(0.15)
    signal_started = time.monotonic()
    if assistant_ok and connect_ok:
        proc.send_signal(sig)
    try:
        stdout, stderr = proc.communicate(timeout=2.5)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
    cancel_latency = time.monotonic() - signal_started
    elapsed = time.monotonic() - started
    rows = raw_rows(db)
    return {
        "proc": proc,
        "stdout": stdout,
        "stderr": stderr,
        "assistant_ok": assistant_ok,
        "connect_ok": connect_ok,
        "cancel_latency": cancel_latency,
        "elapsed": elapsed,
        "final_rows": rows,
        "final_normalized": normalized_rows(db, project),
        "session_usage": refusal.session_usage(db),
        "cancel_file_leftovers": len(list(data.glob("run-signal-cancel-*"))),
    }


def main():
    reexec_in_network_namespace()
    if len(sys.argv) != 3:
        print("usage: session_sqlite_connect_signal_cancel.py UPSTREAM_BIN BLOOD_BIN", file=sys.stderr)
        return 2
    upstream_bin, blood_bin = sys.argv[1:3]
    ConnectCancelHandler.errors = []
    ConnectCancelHandler.chat_payloads = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), ConnectCancelHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    title_server = ThreadingHTTPServer(("127.0.0.1", 0), ConnectCancelHandler)
    title_server.daemon_threads = True
    title_thread = threading.Thread(target=title_server.serve_forever, daemon=True)
    title_thread.start()
    prepare_namespace_firewall(server.server_port)
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-connect-signal-cancel-proof-"))
    cases = [
        ("sigint", signal.SIGINT, 130),
        ("sigterm", signal.SIGTERM, 143),
        ("sighup", signal.SIGHUP, 129),
    ]
    results = {}
    for key, sig, _status in cases:
        payload_start = len(ConnectCancelHandler.chat_payloads)
        results[key] = {
            "upstream": observe(upstream_bin, root / key / "upstream", server.server_port, title_server.server_port, sig, payload_start),
        }
        payload_start = len(ConnectCancelHandler.chat_payloads)
        results[key]["blood"] = observe(blood_bin, root / key / "blood", server.server_port, title_server.server_port, sig, payload_start)
    server.shutdown()
    server.server_close()
    title_server.shutdown()
    title_server.server_close()

    comparisons = []
    def check(name, ok, detail=None):
        comparisons.append({"name": name, "pass": bool(ok), "detail": detail})

    for key, _sig, expected_status in cases:
        upstream = results[key]["upstream"]
        blood = results[key]["blood"]
        for side, item in (("upstream", upstream), ("blood", blood)):
            check(f"{key} {side} empty prepare-step assistant row visible", item["assistant_ok"])
            check(f"{key} {side} connect remains blocked in SYN-SENT before signal", item["connect_ok"])
            check(f"{key} {side} no provider request reaches dropped server", sum(1 for payload in ConnectCancelHandler.chat_payloads[payload_start:] if payload.get("tools")) == 0)
            check(f"{key} {side} exits with 128 plus signal", item["proc"].returncode == expected_status, item["proc"].returncode)
            check(f"{key} {side} cancellation settles assistant row without streamed content", connect_cancel_settled(item["final_rows"]))
            check(f"{key} {side} stdout is final newline", item["stdout"] == "\n", repr(item["stdout"]))
            check(f"{key} {side} stderr empty", not item["stderr"], item["stderr"][-500:])
            usage_rows = item["session_usage"]
            usage_exact = len(usage_rows) == 1 and (usage_rows[0][0], usage_rows[0][1]) == (0, 0)
            check(f"{key} {side} canceled attempt contributes zero usage", usage_exact, usage_rows)
            check(f"{key} {side} blocked connect cancels promptly", item["cancel_latency"] < 1.0, item["cancel_latency"])
            check(f"{key} {side} process exits before TCP SYN retry timeout", item["elapsed"] < 2.5, item["elapsed"])
            check(f"{key} {side} internal cancel file is cleaned up", item["cancel_file_leftovers"] == 0, item["cancel_file_leftovers"])
        check(f"{key} upstream and blood final normalized SQL rows exactly match", upstream["final_normalized"] == blood["final_normalized"], {"upstream": upstream["final_normalized"], "blood": blood["final_normalized"]})
    check("mock server errors empty", not ConnectCancelHandler.errors, ConnectCancelHandler.errors)

    artifact = {
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "comparisons": comparisons,
        "passed": sum(1 for item in comparisons if item["pass"]),
        "total": len(comparisons),
        "cases": {
            key: {
                side: {field: results[key][side][field] for field in ("stdout", "cancel_latency", "elapsed", "session_usage", "cancel_file_leftovers", "final_normalized")}
                for side in ("upstream", "blood")
            }
            for key, _sig, _status in cases
        },
        "scope": "Paired non-interactive loopback proof. The mock provider never receives the provider request because an isolated network-namespace firewall drops SYN packets to the synthetic loopback provider port. The harness keeps small-model title generation on a separate live loopback provider, waits for the PrepareStep empty assistant row and SYN-SENT large-model connection state, then sends SIGINT/SIGTERM/SIGHUP, and verifies SYN-SENT connection state, prompt cancellation of blocked TCP connection establishment, durable canceled settlement without streamed content, exact stdout/stderr, zero usage, 128+signal statuses, and exact final normalized SQL rows.",
        "known_gaps": [
            "signal delivery races in the first asynchronous output milliseconds, second-signal/forced-quit behavior, DNS/proxy connection establishment, interactive Escape before the first chunk, asynchronous title-generation ordering when the small model itself is unreachable, crash/power-loss repair, and pixel parity remain open",
        ],
    }
    out = pathlib.Path("docs/ux/session-sqlite-connect-signal-cancel-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    failed = [item for item in comparisons if not item["pass"]]
    print(json.dumps({"passed": not failed, "failed": failed, "artifact": str(out)}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
