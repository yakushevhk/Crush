#!/usr/bin/env python3
"""Paired physical proof for collapsed footer hint packing."""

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


def footer_line(capture):
    for line in capture.splitlines():
        if "▼ NORMAL" in line:
            return line.rstrip()
    return "<missing>"


def run_one(binary, side, project, root, width, height):
    data = root / f"data-{side}-{width}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, width, height, f"footer{side}{width}", global_data=root / f"global-{side}-{width}")
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            return "<missing>"
        time.sleep(0.25)
        return footer_line(bp.capture(session))
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_footer_hints.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="footer-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    sizes = [(80, 24), (100, 24), (120, 30), (140, 30), (160, 40)]
    upstream = {}
    blood = {}
    try:
        project = bp.make_project(root, server.server_port)
        for width, height in sizes:
            upstream[f"{width}x{height}"] = run_one(sys.argv[1], "upstream", project, root, width, height)
            blood[f"{width}x{height}"] = run_one(sys.argv[2], "blood", project, root, width, height)
    finally:
        server.shutdown()
    matches = {name: upstream[name] == blood[name] and upstream[name] != "<missing>" for name in upstream}
    artifact = {
        "passed": all(matches.values()),
        "sizes": [f"{width}x{height}" for width, height in sizes],
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "matches": matches,
        "upstream_rows": upstream,
        "blood_rows": blood,
        "scope": "physical tmux comparison of the collapsed landing footer NORMAL row at five widths. PASS covers adaptive key-hint packing, separators, truncation ellipsis, and exact row text in the idle landing state.",
        "known_gaps": [
            "transcript/running-mode footer packing is not covered by this artifact",
            "narrow 60x20 landing footer placement is separately unresolved because upstream startup is intermittent in this fixture",
            "SGR and pixel parity remain outside this plain-row proof",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-footer-hints-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "matches": matches}))
    if not artifact["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
