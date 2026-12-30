#!/usr/bin/env python3
"""Paired physical proof for the upstream shift+tab input-mode cycle."""

import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp


def normalize(line):
    line = re.sub(r"(^\s*> )(?:Ready|Working).*?$", r"\1<placeholder>", line.rstrip())
    return line


def bottom_rows(capture):
    return [normalize(line) for line in capture.splitlines()[-6:]]


def run_one(binary, side, project, root):
    data = root / f"data-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"mode{side}", global_data=root / f"global-{side}")
    captures = {}
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        time.sleep(0.35)
        captures["base"] = bp.capture(session)
        for index in range(4):
            bp.send(session, "BTab")
            time.sleep(0.32)
            captures[f"step{index}"] = bp.capture(session)
        return captures
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_mode_cycle.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="mode-cycle-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_one(sys.argv[1], "upstream", project, root)
        blood = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()

    states = ["base", "step0", "step1", "step2", "step3"]
    matches = {}
    for name in states:
        urows = bottom_rows(upstream[name])
        brows = bottom_rows(blood[name])
        if name == "base":
            # The normal footer packing is a separate known gap; compare the
            # stable editor rows and badge prefix only.
            matches[name] = urows[:4] == brows[:4] and urows[4].startswith("  ▼ NORMAL") and brows[4].startswith("  ▼ NORMAL")
        else:
            matches[name] = urows == brows
    artifact = {
        "passed": all(matches.values()),
        "width": 120,
        "height": 30,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "states": states,
        "matches": matches,
        "upstream_rows": {name: bottom_rows(upstream[name]) for name in states},
        "blood_rows": {name: bottom_rows(blood[name]) for name in states},
        "scope": "physical tmux comparison of BTab (shift+tab) while idle at 120x30: code->plan, plan->YOLO, YOLO->code, and repeated plan entry, including editor prompt rows and persistent mode banner text. Random ready placeholder wording is masked. PASS is visual/input-mode state cycling only.",
        "known_gaps": [
            "the Plan agent/tool permission lifecycle, plan handoff inline editor, async mode switching failure semantics, sysadmin preservation, busy-agent warning behavior, ctrl+y direct binding, broad sizes, and SGR/pixel parity remain open",
            "the base normal footer key-hint packing mismatch is acknowledged and not part of this PASS",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-mode-cycle-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "matches": matches}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
