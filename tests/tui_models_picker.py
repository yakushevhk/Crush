#!/usr/bin/env python3
"""Physical upstream/Blood parity proof for the first-generation rich models picker."""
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


def central_lines(capture, first_row=4, last_row=25, first_col=24, last_col=97):
    rows = capture.splitlines()
    return [row[first_col:last_col] for row in rows[first_row:last_row + 1]]


def run(binary, label, multi=False):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"models-picker-{label}-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = bp.make_project(root, server.server_port)
    if multi:
        cfg = json.loads((project / "crush.json").read_text())
        cfg["providers"]["local"]["models"] = [{"id": "synthetic-model", "name": "Synthetic One"}, {"id": "synthetic-two", "name": "Synthetic Two"}]
        (project / "crush.json").write_text(json.dumps(cfg))
    data = root / "data"
    data.mkdir()
    global_data = root / "global-data"
    session, _pid = bp.launch(binary, label, project, data, 120, 30, f"modelpick{label}", global_data=global_data)
    out = {"label": label, "passed": False}
    try:
        checks = {}
        checks["ready"] = bp.wait_text(session, "NORMAL", timeout=5)[0]
        bp.send(session, "C-l")
        time.sleep(0.55)
        out["initial"] = bp.capture(session)
        checks["initial_seen"] = all(token in out["initial"] for token in ("Switch Model", "Choose a model for large, complex tasks", "synthetic-model", "Charm Hyper", "Prism Core", "Kimi K3"))
        bp.send(session, "prism")
        time.sleep(0.35)
        out["filter"] = bp.capture(session)
        checks["filter_seen"] = all(token in out["filter"] for token in ("> prism", "Prism Core", "AIHubMix", "OpenRouter", "AionLabs: Aion 3.5 Mini"))
        checks["filter_hides_edit_for_unconfigured"] = "ctrl+e edit" not in out["filter"]
        bp.send(session, "Escape")
        time.sleep(0.12)
        bp.send(session, "C-l")
        time.sleep(0.25)
        bp.send(session, "Tab")
        time.sleep(0.2)
        out["small"] = bp.capture(session)
        checks["small_seen"] = "Choose a model for small, simple tasks" in out["small"] and "○ Large Task   ◉ Small Task" in out["small"]
        bp.send(session, "Enter")
        time.sleep(0.35)
        out["after_enter"] = bp.capture(session)
        checks["enter_closes"] = "Switch Model" not in out["after_enter"]
        bp.send(session, "C-l")
        time.sleep(0.2)
        bp.send(session, "Escape")
        time.sleep(0.2)
        out["after_escape"] = bp.capture(session)
        checks["escape_closes"] = "Switch Model" not in out["after_escape"]
        out["passed"] = all(checks.values())
        out["checks"] = checks
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
        server.shutdown()
    return out


def run_multi(binary, label):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"models-switch-{label}-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = bp.make_project(root, server.server_port)
    cfg = json.loads((project / "crush.json").read_text())
    cfg["providers"]["local"]["models"] = [{"id": "synthetic-model", "name": "Synthetic One"}, {"id": "synthetic-two", "name": "Synthetic Two"}]
    (project / "crush.json").write_text(json.dumps(cfg))
    data = root / "data"
    data.mkdir()
    global_data = root / "global-data"
    session, _pid = bp.launch(binary, label, project, data, 120, 30, f"modelsw{label}", global_data=global_data)
    out = {"label": label, "passed": False}
    try:
        checks = {}
        checks["ready"] = bp.wait_text(session, "NORMAL", timeout=5)[0]
        bp.send(session, "C-l")
        time.sleep(0.55)
        out["initial"] = bp.capture(session)
        checks["configured_rows_seen"] = "Synthetic One" in out["initial"] and "Synthetic Two" in out["initial"]
        bp.send(session, "Down")
        time.sleep(0.08)
        bp.send(session, "Enter")
        time.sleep(0.55)
        out["after"] = bp.capture(session)
        checks["sidebar_model_switched"] = "◇ Synthetic Two via local" in out["after"]
        checks["notice_seen"] = "OKAY!  Large model changed to Synthetic Two" in out["after"]
        bp.send(session, "C-l")
        time.sleep(0.5)
        out["reopen_models"] = bp.capture(session)
        checks["reopen_models_open"] = "Switch Model" in out["reopen_models"]
        checks["same_process_recent_row_seen"] = "Synthetic Two" in out["reopen_models"] and " local" in out["reopen_models"]
        bp.send(session, "Escape")
        time.sleep(0.15)
        out["passed"] = all(checks.values())
        out["checks"] = checks
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
        global_file = global_data / "crush.json"
        out["global_config_text"] = global_file.read_text() if global_file.exists() else ""
        try:
            out["global_config"] = json.loads(out["global_config_text"])
        except Exception:
            out["global_config"] = {}
        session2, _pid2 = bp.launch(binary, label, project, data, 120, 30, f"modelre{label}", global_data=global_data)
        try:
            checks["restart_ready"] = bp.wait_text(session2, "NORMAL", timeout=5)[0]
            time.sleep(0.35)
            out["restart"] = bp.capture(session2)
            # The project fixture explicitly pins models.large, so upstream's
            # higher-priority project config intentionally overrides the
            # machine-owned preference on restart. This check is therefore a
            # precedence check, not a failure of persistence.
            checks["restart_project_precedence"] = "◇ Synthetic One via local" in out["restart"]
            bp.send(session2, "C-l")
            time.sleep(0.5)
            out["restart_models"] = bp.capture(session2)
            checks["global_large_saved"] = out["global_config"].get("models", {}).get("large", {}).get("model") == "synthetic-two"
            checks["global_recent_saved"] = (out["global_config"].get("recent_models", {}).get("large") or [{}])[0].get("model") == "synthetic-two"
            checks["project_config_untouched"] = cfg == json.loads((project / "crush.json").read_text())
            out["passed"] = all(checks.values())
            out["checks"] = checks
        finally:
            subprocess.run(["tmux", "kill-session", "-t", session2], capture_output=True)
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
        server.shutdown()
    return out


def run_small(binary, label):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"models-small-{label}-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = bp.make_project(root, server.server_port)
    cfg = json.loads((project / "crush.json").read_text())
    cfg["providers"]["local"]["models"] = [{"id": "synthetic-model", "name": "Synthetic One"}, {"id": "synthetic-two", "name": "Synthetic Two"}]
    (project / "crush.json").write_text(json.dumps(cfg))
    data = root / "data"
    data.mkdir()
    global_data = root / "global-data"
    session, _pid = bp.launch(binary, label, project, data, 120, 30, f"small{label}", global_data=global_data)
    out = {"label": label, "passed": False}
    try:
        checks = {}
        checks["ready"] = bp.wait_text(session, "Ready", timeout=8)[0]
        bp.send(session, "C-l")
        time.sleep(0.55)
        bp.send(session, "Tab")
        time.sleep(0.25)
        out["small_before"] = bp.capture(session)
        bp.send(session, "Down")
        time.sleep(0.08)
        bp.send(session, "Enter")
        time.sleep(0.55)
        out["after_select"] = bp.capture(session)
        checks["sidebar_large_unchanged"] = "◇ Synthetic One via local" in out["after_select"]
        checks["small_notice_seen"] = "Small model changed to Synthetic Two" in out["after_select"]
        global_file = global_data / "crush.json"
        out["global_config"] = json.loads(global_file.read_text()) if global_file.exists() else {}
        checks["global_small_saved"] = out["global_config"].get("models", {}).get("small", {}) == {"model": "synthetic-two", "provider": "local"}
        checks["global_small_recent_saved"] = (out["global_config"].get("recent_models", {}).get("small") or [{}])[0] == {"model": "synthetic-two", "provider": "local"}
        bp.BenchHandler.request_models = []
        bp.type_prompt(session, "small-proof")
        checks["agent_response_seen"] = bp.wait_token(session, "bench-response-small-proof", timeout=8)[0]
        time.sleep(0.35)
        out["provider_request_models"] = list(bp.BenchHandler.request_models)
        title_requests = [row for row in out["provider_request_models"] if not row.get("has_tools")]
        agent_requests = [row for row in out["provider_request_models"] if row.get("has_tools")]
        checks["small_model_used_for_title"] = bool(title_requests) and title_requests[0].get("model") == "synthetic-two"
        checks["large_model_used_for_agent"] = bool(agent_requests) and agent_requests[0].get("model") == "synthetic-model"
        out["passed"] = all(checks.values())
        out["checks"] = checks
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
        server.shutdown()
    return out


def compare(upstream, blood, upstream_multi, blood_multi, upstream_small, blood_small):
    return {
        "initial_central_equal": central_lines(upstream["initial"]) == central_lines(blood["initial"]),
        "small_central_equal": central_lines(upstream["small"]) == central_lines(blood["small"]),
        "filter_central_equal": central_lines(upstream["filter"]) == central_lines(blood["filter"]),
        "multi_initial_central_equal": central_lines(upstream_multi["initial"]) == central_lines(blood_multi["initial"]),
        "restart_models_central_equal": central_lines(upstream_multi["restart_models"]) == central_lines(blood_multi["restart_models"]),
        "reopen_models_central_equal": central_lines(upstream_multi["reopen_models"]) == central_lines(blood_multi["reopen_models"]),
        "upstream_multi_passed": upstream_multi["passed"],
        "blood_multi_passed": blood_multi["passed"],
        "global_large_equal": upstream_multi["global_config"].get("models", {}).get("large") == blood_multi["global_config"].get("models", {}).get("large"),
        "global_recent_large_equal": upstream_multi["global_config"].get("recent_models", {}).get("large") == blood_multi["global_config"].get("recent_models", {}).get("large"),
        "upstream_passed": upstream["passed"],
        "blood_passed": blood["passed"],
        "small_before_central_equal": central_lines(upstream_small["small_before"]) == central_lines(blood_small["small_before"]),
        "small_selection_passed": upstream_small["passed"] and blood_small["passed"],
        "small_provider_sequence_equal": upstream_small["provider_request_models"] == blood_small["provider_request_models"],
        "global_small_equal": upstream_small["global_config"].get("models", {}).get("small") == blood_small["global_config"].get("models", {}).get("small"),
        "global_recent_small_equal": upstream_small["global_config"].get("recent_models", {}).get("small") == blood_small["global_config"].get("recent_models", {}).get("small"),
    }


def main():
    upstream_bin = sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin"
    blood_bin = sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-current"
    upstream = run(upstream_bin, "upstream")
    blood = run(blood_bin, "blood")
    upstream_multi = run_multi(upstream_bin, "upstream")
    blood_multi = run_multi(blood_bin, "blood")
    upstream_small = run_small(upstream_bin, "upstream")
    blood_small = run_small(blood_bin, "blood")
    checks = compare(upstream, blood, upstream_multi, blood_multi, upstream_small, blood_small)
    report = {
        "suite": "tui_models_picker",
        "upstream_binary": upstream_bin,
        "upstream_binary_sha256": hashlib.sha256(pathlib.Path(upstream_bin).read_bytes()).hexdigest(),
        "blood_binary": blood_bin,
        "blood_binary_sha256": hashlib.sha256(pathlib.Path(blood_bin).read_bytes()).hexdigest(),
        "passed": all(checks.values()),
        "checks": checks,
        "upstream_checks": upstream["checks"],
        "blood_checks": blood["checks"],
        "upstream_multi_checks": upstream_multi["checks"],
        "blood_multi_checks": blood_multi["checks"],
        "upstream_small_checks": upstream_small["checks"],
        "blood_small_checks": blood_small["checks"],
        "upstream_small_provider_models": upstream_small["provider_request_models"],
        "blood_small_provider_models": blood_small["provider_request_models"],
        "upstream_small_central": central_lines(upstream["small"]),
        "blood_small_central": central_lines(blood["small"]),
        "upstream_restart_models_central": central_lines(upstream_multi["restart_models"]),
        "blood_restart_models_central": central_lines(blood_multi["restart_models"]),
        "upstream_reopen_models_central": central_lines(upstream_multi["reopen_models"]),
        "blood_reopen_models_central": central_lines(blood_multi["reopen_models"]),
        "upstream_small_before_central": central_lines(upstream_small["small_before"]),
        "blood_small_before_central": central_lines(blood_small["small_before"]),
        "scope_note": "configured local fixture plus compact Catwalk v3.14.11 catalog; initial, small-mode, and measured prism filter rows are covered, while auth/actions/recents/mouse remain open",
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
