#!/usr/bin/env python3
"""Paired physical proof for the configured-provider ctrl+e API-key dialog."""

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

SPINNERS = "⣷⣯⣟⡿⢿⣻⣽⣾"


def normalize_region(line):
    chars = list(line)
    chars = ["<spin>" if ch in SPINNERS else ch for ch in chars]
    return "".join(chars)


def dialog_rows(capture):
    lines = capture.splitlines()
    return [normalize_region((lines[row][30:90] if len(lines) > row else "")) for row in range(10, 19)]


def run_one(binary, side, project, root):
    data = root / f"data-{side}"
    data.mkdir()
    global_data = root / "global-shared"
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"apikey{side}", global_data=global_data)
    captures = {}
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.send(session, "C-l")
        time.sleep(0.45)
        validation_start_count = bp.BenchHandler.request_count
        bp.send(session, "C-e")
        time.sleep(0.45)
        captures["initial"] = bp.capture(session)
        bp.send(session, "x")
        time.sleep(0.2)
        captures["typed"] = bp.capture(session)
        bp.send(session, "Enter")
        time.sleep(0.35)
        captures["verifying"] = bp.capture(session)
        time.sleep(0.75)
        captures["error"] = bp.capture(session)
        bp.send(session, "Enter")
        time.sleep(0.35)
        captures["reverify"] = bp.capture(session)
        captures["validation_request_delta"] = bp.BenchHandler.request_count - validation_start_count
        return captures, (global_data / "crush.json").exists()
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_api_key_dialog.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="api-key-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream, upstream_saved = run_one(sys.argv[1], "upstream", project, root)
        blood, blood_saved = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()

    states = ["initial", "typed", "verifying", "error", "reverify"]
    matches = {name: dialog_rows(upstream[name]) == dialog_rows(blood[name]) for name in states}
    artifact = {
        "passed": all(matches.values()) and not upstream_saved and not blood_saved and upstream["validation_request_delta"] == 0 and blood["validation_request_delta"] == 0,
        "width": 120,
        "height": 30,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "states": states,
        "dialog_region": "rows 10..18, columns 30..89",
        "matches": matches,
        "upstream_rows": {name: dialog_rows(upstream[name]) for name in states},
        "blood_rows": {name: dialog_rows(blood[name]) for name in states},
        "upstream_global_key_saved": upstream_saved,
        "blood_global_key_saved": blood_saved,
        "upstream_loopback_validation_request_delta": upstream["validation_request_delta"],
        "blood_loopback_validation_request_delta": blood["validation_request_delta"],
        "scope": "physical tmux comparison of ctrl+e on the configured custom local provider: dialog opening, exact title/input/note/path/help rows, typed key echo, verifying spinner lifecycle, deterministic invalid-key error, re-entry into verification, and no machine-owned key write. Spinner glyphs are masked because frame timing is intentionally nondeterministic. PASS is the upstream custom-provider invalid-key lifecycle only; it is not live credential validation parity.",
        "known_gaps": [
            "Blood currently models the measured custom-provider invalid-key outcome deterministically and does not perform live provider validation network probes",
            "verified/save-and-continue, OAuth methods, known-provider endpoint validation, paste/mouse behavior, broader terminal sizes, SGR/pixel equality, and exact spinner frame timing remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-api-key-dialog-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "matches": matches, "saved": [upstream_saved, blood_saved]}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
