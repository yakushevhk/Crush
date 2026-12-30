#!/usr/bin/env python3
"""Physical paired proof for per-session large-model pinning and sticky restore."""
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp


def make_multi_project(root, port):
    project = bp.make_project(root, port)
    cfg = json.loads((project / "crush.json").read_text())
    cfg["providers"]["local"]["models"] = [
        {"id": "synthetic-model", "name": "Synthetic One"},
        {"id": "synthetic-two", "name": "Synthetic Two"},
    ]
    (project / "crush.json").write_text(json.dumps(cfg))
    return project


def tool_models(rows):
    return [row.get("model") for row in rows if row.get("has_tools")]


def run(binary, label):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"model-pins-{label}-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = make_multi_project(root, server.server_port)
    data = root / "data"
    data.mkdir()
    global_data = root / "global-data"
    session, _pid = bp.launch(binary, label, project, data, 120, 30, f"pin{label}", global_data=global_data)
    out = {"label": label, "passed": False}
    try:
        checks = {}
        checks["ready"] = bp.wait_text(session, "Ready", timeout=8)[0]
        bp.type_prompt(session, "pin-a")
        checks["first_a_response"] = bp.wait_token(session, "bench-response-pin-a", timeout=8)[0]
        time.sleep(0.4)
        bp.send(session, "C-n")
        time.sleep(0.4)
        bp.send(session, "C-l")
        time.sleep(0.5)
        bp.send(session, "Down")
        time.sleep(0.08)
        bp.send(session, "Enter")
        time.sleep(0.5)
        bp.type_prompt(session, "pin-b")
        checks["first_b_response"] = bp.wait_token(session, "bench-response-pin-b", timeout=8)[0]
        time.sleep(0.5)

        bp.send(session, "C-s")
        time.sleep(0.45)
        bp.send(session, "Down")
        time.sleep(0.08)
        bp.send(session, "Enter")
        time.sleep(0.6)
        out["after_switch_a"] = bp.capture(session)
        checks["switch_a_sidebar_uses_original_model"] = "◇ Synthetic One via local" in out["after_switch_a"] and "◇ Synthetic Two via local" not in out["after_switch_a"]
        bp.BenchHandler.request_models = []
        bp.type_prompt(session, "pin-a2")
        checks["second_a_response"] = bp.wait_token(session, "bench-response-pin-a2", timeout=8)[0]
        time.sleep(0.4)
        out["a2_provider_models"] = list(bp.BenchHandler.request_models)
        checks["second_a_uses_original_model"] = tool_models(out["a2_provider_models"]) == ["synthetic-model"]

        bp.send(session, "C-s")
        time.sleep(0.45)
        bp.send(session, "Down")
        time.sleep(0.08)
        bp.send(session, "Enter")
        time.sleep(0.6)
        out["after_switch_b"] = bp.capture(session)
        checks["switch_b_sidebar_uses_picked_model"] = "◇ Synthetic Two via local" in out["after_switch_b"] and "◇ Synthetic One via local" not in out["after_switch_b"]
        bp.BenchHandler.request_models = []
        bp.type_prompt(session, "pin-b2")
        checks["second_b_response"] = bp.wait_token(session, "bench-response-pin-b2", timeout=8)[0]
        time.sleep(0.4)
        out["b2_provider_models"] = list(bp.BenchHandler.request_models)
        checks["second_b_uses_picked_model"] = tool_models(out["b2_provider_models"]) == ["synthetic-two"]
        out["passed"] = all(checks.values())
        out["checks"] = checks
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
        server.shutdown()
    return out


def main():
    upstream_bin = sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin"
    blood_bin = sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-current"
    upstream = run(upstream_bin, "upstream")
    blood = run(blood_bin, "blood")
    checks = {
        "upstream_passed": upstream["passed"],
        "blood_passed": blood["passed"],
        "a2_provider_sequence_equal": upstream["a2_provider_models"] == blood["a2_provider_models"],
        "b2_provider_sequence_equal": upstream["b2_provider_models"] == blood["b2_provider_models"],
    }
    report = {
        "suite": "tui_model_session_pins",
        "upstream_binary": upstream_bin,
        "upstream_binary_sha256": hashlib.sha256(pathlib.Path(upstream_bin).read_bytes()).hexdigest(),
        "blood_binary": blood_bin,
        "blood_binary_sha256": hashlib.sha256(pathlib.Path(blood_bin).read_bytes()).hexdigest(),
        "passed": all(checks.values()),
        "checks": checks,
        "upstream_checks": upstream["checks"],
        "blood_checks": blood["checks"],
        "upstream_a2_provider_models": upstream["a2_provider_models"],
        "blood_a2_provider_models": blood["a2_provider_models"],
        "upstream_b2_provider_models": upstream["b2_provider_models"],
        "blood_b2_provider_models": blood["b2_provider_models"],
        "scope_note": "measured two-session in-process fullscreen workflow: first session remains pinned/sticky to its original model after global preference changes, while the second session uses the picked model",
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
