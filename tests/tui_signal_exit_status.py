#!/usr/bin/env python3
"""Paired physical proof for upstream signal-specific interactive exit status."""
import hashlib
import json
import os
import pathlib
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp

UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
EXPECTED = {"TERM": 143, "INT": 130, "HUP": 129}


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_case(binary, side, project, root, sig_name):
    data = root / f"data-{side}-{sig_name}"
    data.mkdir()
    global_data = root / f"global-{side}-{sig_name}"
    global_data.mkdir()
    session = f"sigstatus-{side}-{sig_name}-{os.getpid()}"
    pidfile = root / f"{side}-{sig_name}.pid"
    statusfile = root / f"{side}-{sig_name}.status"
    wrapper = root / f"run-{side}-{sig_name}.sh"
    if side == "upstream":
        env = {
            "TERM": "xterm-256color",
            "CRUSH_DISABLE_METRICS": "1",
            "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "NO_PROXY": "127.0.0.1,localhost",
            "CRUSH_GLOBAL_DATA": str(global_data),
        }
        args = f"{shlex.quote(str(binary))} --cwd {shlex.quote(str(project))} --data-dir {shlex.quote(str(data))}"
    else:
        env = {
            "TERM": "xterm-256color",
            "CRUSH_TUI": "1",
            "CRUSH_GLOBAL_DATA": str(global_data),
        }
        args = f"{shlex.quote(str(binary))} --cwd {shlex.quote(str(project))} --data-dir {shlex.quote(str(data))} --normal interactive"
    env_text = " ".join(f"{key}={shlex.quote(value)}" for key, value in env.items())
    wrapper.write_text(
        "#!/bin/sh\n"
        f"cd {shlex.quote(str(project))} || exit 97\n"
        f"env {env_text} {args}\n"
        "code=$?\n"
        f"printf '%s\\n' \"$code\" > {shlex.quote(str(statusfile))}\n"
        "exit \"$code\"\n"
    )
    wrapper.chmod(0o755)
    result = bp.tmux("new-session", "-d", "-s", session, "-x", 100, "-y", 30, str(wrapper))
    if result.returncode != 0:
        raise RuntimeError(result.stderr)
    try:
        pid = None
        deadline = time.time() + 4
        while time.time() < deadline:
            for proc in pathlib.Path("/proc").iterdir():
                if not proc.name.isdigit():
                    continue
                try:
                    parts = (proc / "cmdline").read_bytes().split(b"\0")
                except (FileNotFoundError, PermissionError):
                    continue
                if parts and parts[0] == str(binary).encode() and str(data).encode() in parts:
                    pid = int(proc.name)
                    break
            if pid is not None:
                break
            time.sleep(0.02)
        if pid is None:
            raise RuntimeError(f"{side} {sig_name}: process not found")
        ready, _ready_wait, _ready_polls = bp.wait_text(session, "NORMAL", timeout=8)
        if not ready:
            time.sleep(0.5)
        os.kill(pid, getattr(signal, "SIG" + sig_name))
        deadline = time.time() + 5
        while time.time() < deadline:
            if statusfile.exists():
                break
            time.sleep(0.02)
        if not statusfile.exists():
            raise RuntimeError(f"{side} {sig_name}: process did not exit after signal")
        status = int(statusfile.read_text().strip())
        return {"signal": sig_name, "ready": ready, "status": status, "expected": EXPECTED[sig_name], "pid": pid}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_side(binary, side, project, root):
    return {sig: run_case(binary, side, project, root, sig) for sig in ("TERM", "INT", "HUP")}


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_signal_exit_status.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="signal-exit-status-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = root / "project"
    project.mkdir()
    (project / "AGENTS.md").write_text("# Synthetic benchmark fixture\n\nNo external data.\n")
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }))
    try:
        upstream = run_side(pathlib.Path(sys.argv[1]), "upstream", project, root)
        blood = run_side(pathlib.Path(sys.argv[2]), "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()
    comparisons = {}
    for sig in EXPECTED:
        comparisons[f"{sig.lower()}_upstream_expected_status"] = upstream[sig]["status"] == EXPECTED[sig]
        comparisons[f"{sig.lower()}_blood_expected_status"] = blood[sig]["status"] == EXPECTED[sig]
        comparisons[f"{sig.lower()}_status_exact"] = upstream[sig]["status"] == blood[sig]["status"]
    artifact = {
        "passed": all(comparisons.values()),
        "purpose": "Prove interactive SIGTERM/SIGINT/SIGHUP exit statuses against upstream " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux fullscreen launches on the same synthetic project. Each process reaches the TUI when possible, receives one external process signal, and its shell wrapper records the exact process exit status.",
        "scope_limitations": ["Covers process-level SIGTERM/SIGINT/SIGHUP while idle at the TUI. It does not cover keyboard Ctrl+C input, in-flight agent cancellation deadlines, second-signal forced exit behavior, server-mode SIGHUP reload, or Windows console signals."],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "expected": EXPECTED,
        "upstream": upstream,
        "blood": blood,
        "comparisons": comparisons,
    }
    out = pathlib.Path("docs/ux/tui-signal-exit-status-proof-2026-12-30.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": artifact["passed"], "failed": sorted(k for k, v in comparisons.items() if not v), "blood": {k: v["status"] for k, v in blood.items()}, "upstream": {k: v["status"] for k, v in upstream.items()}}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
