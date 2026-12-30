#!/usr/bin/env python3
"""Paired physical proof for upstream-shaped expanded help footer."""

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


def run_one(binary, side, width=120, height=30):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"help-{side}-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = bp.make_project(root, server.server_port)
    data = root / "data"
    data.mkdir()
    global_data = root / "global"
    session, _pid = bp.launch(binary, side, project, data, width, height, f"help{side}", global_data=global_data)
    try:
        ready = bp.wait_text(session, "NORMAL", timeout=8)[0]
        time.sleep(0.35)
        before = bp.capture(session).splitlines()
        bp.send(session, "C-g")
        time.sleep(0.35)
        expanded = bp.capture(session).splitlines()
        bp.send(session, "C-g")
        time.sleep(0.3)
        collapsed = bp.capture(session).splitlines()
        return {"ready": ready, "before": before, "expanded": expanded, "collapsed": collapsed}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
        server.shutdown()


def footer_rows(lines, count):
    return [line.rstrip() for line in lines[-count:]]


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_help_toggle.py UPSTREAM_BIN BLOOD_BIN")
    upstream = run_one(sys.argv[1], "upstream")
    blood = run_one(sys.argv[2], "blood")

    checks = {}
    for name in ["before", "expanded", "collapsed"]:
        count = 7 if name == "expanded" else 1
        checks[name] = footer_rows(upstream[name], count) == footer_rows(blood[name], count)
    # The palette action must use the same toggle rather than a separate path.
    artifact = {
        "passed": upstream["ready"] and blood["ready"] and all(checks.values()),
        "width": 120,
        "height": 30,
        "checks": checks,
        "upstream_tail": footer_rows(upstream["expanded"], 7),
        "blood_tail": footer_rows(blood["expanded"], 7),
        "scope": "physical tmux comparison of ctrl+g collapsed/expanded/collapsed editor help footer at 120x30; random editor placeholders are outside the compared footer rows",
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-help-toggle-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "checks": checks}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
