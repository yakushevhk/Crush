#!/usr/bin/env python3
"""Paired physical proof for project default-mode override warnings."""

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


def rows(capture, start, end):
    return [line.rstrip() for line in capture.splitlines()[start:end]]


def run_one(binary, side, project, root):
    data = root / f"data-{side}"
    data.mkdir()
    global_data = root / f"global-{side}"
    global_data.mkdir()
    (global_data / "crush.json").write_text('{"options":{"default_mode":"yolo"}}')
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"projectdefault{side}", global_data=global_data)
    captures = {}
    try:
        bp.wait_text(session, "PLAN", timeout=8)
        time.sleep(0.3)
        bp.send(session, "M-m")
        time.sleep(0.3)
        captures["initial"] = bp.capture(session)
        bp.send(session, "d")
        time.sleep(0.2)
        bp.send(session, "3")
        time.sleep(0.5)
        captures["after_save_yolo"] = bp.capture(session)
        captures["global_json"] = (global_data / "crush.json").read_text() if (global_data / "crush.json").exists() else "<missing>"
        return captures
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_mode_menu_project_default.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="mode-project-default-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        project_config = json.loads((project / "crush.json").read_text())
        project_config["options"] = {"default_mode": "plan"}
        (project / "crush.json").write_text(json.dumps(project_config))
        upstream = run_one(sys.argv[1], "upstream", project, root)
        blood = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()
    states = ["initial", "after_save_yolo"]
    matches = {name: rows(upstream[name], 16, 29) == rows(blood[name], 16, 29) for name in states}
    matches["global_json"] = upstream["global_json"] == blood["global_json"] == '{"options":{"default_mode":"yolo"}}'
    artifact = {
        "passed": all(matches.values()),
        "width": 120,
        "height": 30,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "states": states + ["global_json"],
        "matches": matches,
        "scope": "physical tmux comparison at 120x30 of project options.default_mode=plan winning over a machine-owned yolo default, Plan remaining tagged as effective default after saving YOLO globally, exact override warning footer, byte-exact global JSON, and upstream's rule that explicit --normal does not suppress a plan input-mode default",
        "known_gaps": [
            "upward parent/project layering and crushrc default-mode overrides are not separately proven, invalid default validation, direct startup warning outside the menu, mouse right-click override warning, broad sizes, async failure semantics, and SGR/pixel parity remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-mode-menu-project-default-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": artifact["passed"], "matches": matches}))
    if not artifact["passed"]:
        for name in states:
            print(name, file=sys.stderr)
            print("upstream:", rows(upstream[name], 16, 29), file=sys.stderr)
            print("blood:", rows(blood[name], 16, 29), file=sys.stderr)
        print("json", upstream["global_json"], blood["global_json"], file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
