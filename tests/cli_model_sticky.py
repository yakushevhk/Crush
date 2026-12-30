#!/usr/bin/env python3
"""Paired non-interactive proof for sticky last-reply model selection."""
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp


def write_project(root, port):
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


def run(binary, label, remove_picked_before_follow):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"cli-sticky-{label}-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = write_project(root, server.server_port)
    data = root / "data"
    data.mkdir()
    global_data = root / "global-data"
    global_data.mkdir()
    env = os.environ.copy()
    env.update({
        "CRUSH_GLOBAL_DATA": str(global_data),
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })

    def invoke(args):
        return subprocess.run(
            [binary, "--cwd", str(project), "--data-dir", str(data), "run", "--quiet", *args],
            capture_output=True,
            text=True,
            timeout=15,
            env=env,
        )

    out = {"label": label, "passed": False}
    try:
        first = invoke(["--model", "local/synthetic-two", "pin-cli"])
        if remove_picked_before_follow:
            cfg = json.loads((project / "crush.json").read_text())
            cfg["providers"]["local"]["models"] = cfg["providers"]["local"]["models"][:1]
            (project / "crush.json").write_text(json.dumps(cfg))
        bp.BenchHandler.request_models = []
        follow = invoke(["--continue", "pin-cli-follow"])
        out.update({
            "first_returncode": first.returncode,
            "follow_returncode": follow.returncode,
            "first_stdout": first.stdout,
            "follow_stdout": follow.stdout,
            "first_stderr": first.stderr,
            "follow_stderr": follow.stderr,
            "provider_models": list(bp.BenchHandler.request_models),
        })
        expected = "synthetic-model" if remove_picked_before_follow else "synthetic-two"
        checks = {
            "first_succeeded": first.returncode == 0 and "bench-response-pin-cli" in first.stdout,
            "follow_succeeded": follow.returncode == 0 and "bench-response-pin-cli-follow" in follow.stdout,
            "follow_model_expected": tool_models(out["provider_models"]) == [expected],
        }
        out["checks"] = checks
        out["passed"] = all(checks.values())
    finally:
        server.shutdown()
    return out


def scenario_report(name, upstream, blood):
    return {
        f"{name}_upstream_passed": upstream["passed"],
        f"{name}_blood_passed": blood["passed"],
        f"{name}_provider_sequence_equal": upstream["provider_models"] == blood["provider_models"],
    }


def main():
    upstream_bin = sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin"
    blood_bin = sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-current"
    sticky_upstream = run(upstream_bin, "upstream", False)
    sticky_blood = run(blood_bin, "blood", False)
    unavailable_upstream = run(upstream_bin, "upstream", True)
    unavailable_blood = run(blood_bin, "blood", True)
    checks = {}
    checks.update(scenario_report("sticky", sticky_upstream, sticky_blood))
    checks.update(scenario_report("unavailable", unavailable_upstream, unavailable_blood))
    report = {
        "suite": "cli_model_sticky",
        "upstream_binary": upstream_bin,
        "upstream_binary_sha256": hashlib.sha256(pathlib.Path(upstream_bin).read_bytes()).hexdigest(),
        "blood_binary": blood_bin,
        "blood_binary_sha256": hashlib.sha256(pathlib.Path(blood_bin).read_bytes()).hexdigest(),
        "passed": all(checks.values()),
        "checks": checks,
        "sticky_upstream": sticky_upstream,
        "sticky_blood": sticky_blood,
        "unavailable_upstream": unavailable_upstream,
        "unavailable_blood": unavailable_blood,
        "scope_note": "non-interactive process restart semantics: a resumed session follows its last available assistant reply model; when that model is removed from configuration, it falls back to the configured default",
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
