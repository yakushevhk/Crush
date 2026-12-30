"""Paired dynamic-resize proof for the fullscreen transcript workflow.

Both binaries start in the same constant synthetic project at 80x24, complete
one deterministic mock-provider turn, resize to 120x30 and then to 60x20.
The assertion is canonical tmux cell+SGR equality after every resize.
"""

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
import benchmark_parity as bp
import visual_parity as vp
from cell_sgr_compare import compare_sgr_lines

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "docs" / "ux" / "tui-dynamic-resize-proof-2026-12-30.json"


def tmux(*args):
    return subprocess.run(["tmux", *map(str, args)], capture_output=True, text=True)


def capture(session):
    return tmux("capture-pane", "-t", session, "-e", "-p").stdout


def probe(binary, label, server):
    root = pathlib.Path("/tmp/crush-resize-fixture")
    shutil.rmtree(root, ignore_errors=True)
    project = root / "project"
    project.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    (project / "crush.json").write_text(json.dumps({
        "providers": {
            "local": {
                "type": "openai-compat",
                "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                "api_key": "synthetic",
                "models": [{"id": "synthetic-model"}],
            }
        },
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }))
    data = pathlib.Path(tempfile.mkdtemp(prefix="resizechat-data-"))
    if label == "upstream":
        cmd = (
            f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 "
            f"CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 "
            f"NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}' --yolo"
        )
    else:
        cmd = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' interactive --yolo"
    session = f"rzproof-{label}-{os.getpid()}"
    subprocess.run(["tmux", "new-session", "-d", "-s", session, "-x", "80", "-y", "24", cmd], capture_output=True)
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, "hello")
        reply = bp.wait_token(session, "reply to", timeout=8)[0]
        time.sleep(0.7)
        before = capture(session)
        tmux("resize-window", "-t", session, "-x", "120", "-y", "30")
        time.sleep(0.7)
        wide = capture(session)
        tmux("resize-window", "-t", session, "-x", "60", "-y", "20")
        time.sleep(0.7)
        narrow = capture(session)
        return {"reply": reply, "captures": {"before": before, "wide": wide, "narrow": narrow}}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def compare(upstream, blood):
    out = {}
    for name in ("before", "wide", "narrow"):
        result = compare_sgr_lines(
            upstream["captures"][name].splitlines(),
            blood["captures"][name].splitlines(),
            canonical=True,
            normalize_placeholders=True,
        )
        out[name] = {
            "rows": result["rows"],
            "cells": result["cells"],
            "upstream_lines": len(upstream["captures"][name].splitlines()),
            "blood_lines": len(blood["captures"][name].splitlines()),
        }
    return out


def main():
    upstream_bin = sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin"
    blood_bin = sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-dev17"
    server = ThreadingHTTPServer(("127.0.0.1", 0), vp.VisualHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        upstream = probe(upstream_bin, "upstream", server)
        blood = probe(blood_bin, "blood", server)
    finally:
        server.shutdown()
    comparisons = compare(upstream, blood)
    passed = (
        upstream["reply"]
        and blood["reply"]
        and all(row["rows"] == 0 and row["cells"] == 0 for row in comparisons.values())
    )
    artifact = {
        "name": "paired dynamic resize canonical cell+SGR proof",
        "date": "2026-12-30",
        "upstream_binary": upstream_bin,
        "blood_binary": blood_bin,
        "sizes": {"start": "80x24", "wide": "120x30", "narrow": "60x20"},
        "replies": {"upstream": upstream["reply"], "blood": blood["reply"]},
        "comparisons": comparisons,
        "passed": passed,
        "scope": "deterministic markdown transcript resize lifecycle; canonical tmux cell+SGR, not pixel parity",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "comparisons": comparisons}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
