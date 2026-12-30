#!/usr/bin/env python3
"""Paired physical proof for @ file completions in the fullscreen editor."""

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


def rows(capture, start, end=None):
    lines = capture.splitlines()
    return [line.rstrip() for line in lines[start:end]]


def run_one(binary, side, project, root):
    data = root / f"data-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"completion{side}", global_data=root / f"global-{side}")
    captures = {}
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        time.sleep(0.3)
        for name, keys in [("open", ["@"]), ("filter", list("a")), ("select", ["Enter"])]:
            for key in keys:
                bp.send(session, key)
                time.sleep(0.08)
            time.sleep(0.35)
            captures[name] = bp.capture(session)
        return captures
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def compare_state(name, upstream, blood):
    if name in {"open", "filter"}:
        return rows(upstream, 17, 29) == rows(blood, 17, 29)
    return rows(upstream, 23, 29) == rows(blood, 23, 29)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_file_completions.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="file-completion-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        (project / "src").mkdir()
        (project / "src" / "main.py").write_text("x\n")
        for name in ("alpha.txt", "beta.py", "README.md"):
            (project / name).write_text("x\n")
        upstream = run_one(sys.argv[1], "upstream", project, root)
        blood = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()
    states = ["open", "filter", "select"]
    matches = {name: compare_state(name, upstream[name], blood[name]) for name in states}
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
        "scope": "physical tmux comparison at 120x30 of opening @ file completions, reverse-displayed project file ordering, typed fuzzy/name-priority filtering, inline editor text replacement, and the first attachment pill after Enter selection in a deterministic synthetic project",
        "known_gaps": [
            "actual attachment bytes/model support deduplication/removal, directories, escaped-space paths, cursor-middle editing, multiline caret positioning, MCP resources, ctrl+n/ctrl+p keep-open insertion, scrolling beyond ten entries, match highlighting SGR, mouse behavior, narrow widths, and pixel parity remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-file-completions-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "matches": matches}))
    if not artifact["passed"]:
        for name in states:
            print(name, file=sys.stderr)
            print("upstream rows:", rows(upstream[name], 17 if name != "select" else 23, 29), file=sys.stderr)
            print("blood rows:", rows(blood[name], 17 if name != "select" else 23, 29), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
