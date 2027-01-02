#!/usr/bin/env python3
"""Paired upstream/Blood proof for markdown heading rendering and hit/copy."""

import base64
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from cell_sgr_compare import compare_sgr_lines
from tui_main_editor_cursor import cursor_state

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "docs" / "ux" / "tui-markdown-headings-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "markdown-headings"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
OSC52 = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x07")
GEOMETRIES = [(80, 24), (100, 30), (120, 30), (160, 40)]
MOUSE_STATES = ["mouse_down", "drag", "release", "copied"]


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def capture(session, path):
    result = bp.tmux("capture-pane", "-t", session, "-p", "-e")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout)
    return result.stdout


def mouse_sequence(button, x, y, release=False):
    return f"\x1b[<{button};{x + 1};{y + 1}{'m' if release else 'M'}"


def send_mouse(session, sequence):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def compare_lines(upstream, blood):
    return compare_sgr_lines(upstream.splitlines(), blood.splitlines(), canonical=True, normalize_placeholders=True)


def run_final_geometry(binary, side, width, height, root, server):
    project = root / "project"
    if not project.exists():
        project = bp.make_project(root, server.server_port)
    data = root / f"data-{width}-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, width, height, f"hd{width}{side[:2]}", global_data=root / f"global-{width}-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.type_prompt(session, "headings")
        bp.wait_token(session, "Hsix", timeout=8)
        bp.wait_token(session, "synthetic-model", timeout=8)
        time.sleep(0.5)
        return capture(session, RAW_DIR / f"final-{width}x{height}-{side}.sgr.txt")
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_streaming_h1(binary, side, root, server):
    project = root / "project"
    if not project.exists():
        project = bp.make_project(root, server.server_port)
    data = root / f"data-stream-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 100, 30, "hstream" + side[:2], global_data=root / f"global-stream-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.type_prompt(session, "openpartial")
        time.sleep(0.45)
        return capture(session, RAW_DIR / f"streaming-h1-{side}.sgr.txt")
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_mouse_h1(binary, side, root, server):
    project = root / "project"
    if not project.exists():
        project = bp.make_project(root, server.server_port)
    data = root / f"data-mouse-{side}"
    data.mkdir()
    wire_path = root / f"wire-{side}.bin"
    session, _pid = bp.launch(binary, side, project, data, 100, 30, "hmouse" + side[:2], global_data=root / f"global-mouse-{side}")
    snaps = {}
    cursors = {}
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.type_prompt(session, "headings")
        bp.wait_token(session, "Hsix", timeout=8)
        bp.wait_token(session, "synthetic-model", timeout=8)
        time.sleep(0.5)
        subprocess.run(["tmux", "pipe-pane", "-t", session, "-o", f"cat >> {wire_path}"], check=True)
        send_mouse(session, mouse_sequence(0, 5, 5))
        time.sleep(0.12)
        snaps["mouse_down"] = capture(session, RAW_DIR / f"mouse-down-{side}.sgr.txt")
        cursors["mouse_down"] = cursor_state(session)
        send_mouse(session, mouse_sequence(32, 8, 5))
        time.sleep(0.12)
        snaps["drag"] = capture(session, RAW_DIR / f"mouse-drag-{side}.sgr.txt")
        cursors["drag"] = cursor_state(session)
        send_mouse(session, mouse_sequence(0, 8, 5, release=True))
        time.sleep(0.12)
        snaps["release"] = capture(session, RAW_DIR / f"mouse-release-{side}.sgr.txt")
        cursors["release"] = cursor_state(session)
        time.sleep(0.6)
        snaps["copied"] = capture(session, RAW_DIR / f"mouse-copied-{side}.sgr.txt")
        cursors["copied"] = cursor_state(session)
        subprocess.run(["tmux", "pipe-pane", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.08)
        wire = wire_path.read_bytes() if wire_path.exists() else b""
        payloads = [match.group(1).decode("ascii") for match in OSC52.finditer(wire)]
        return {"snaps": snaps, "cursors": cursors, "payloads": payloads}
    finally:
        subprocess.run(["tmux", "pipe-pane", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_markdown_headings.py UPSTREAM_BIN BLOOD_BIN")
    upstream_bin = pathlib.Path(sys.argv[1])
    blood_bin = pathlib.Path(sys.argv[2])
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="markdown-headings-proof-"))
    shutil.rmtree(RAW_DIR, ignore_errors=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    comparisons = 0
    errors = []
    geometry_results = {}
    try:
        for width, height in GEOMETRIES:
            geo_root = root / f"geo-{width}"
            up = run_final_geometry(upstream_bin, "upstream", width, height, geo_root, server)
            blood = run_final_geometry(blood_bin, "blood", width, height, geo_root, server)
            comparison = compare_lines(up, blood)
            comparisons += 1
            geometry_results[f"{width}x{height}"] = {"rows": comparison["rows"], "cells": comparison["cells"]}
            if comparison["rows"] or comparison["cells"]:
                errors.append(f"final {width}x{height}: {comparison['rows']} rows/{comparison['cells']} cells differ")

        stream_root = root / "stream"
        up_stream = run_streaming_h1(upstream_bin, "upstream", stream_root, server)
        blood_stream = run_streaming_h1(blood_bin, "blood", stream_root, server)
        up_lines = up_stream.splitlines()
        blood_lines = blood_stream.splitlines()
        comparisons += 1
        h1_comparison = compare_sgr_lines([up_lines[3] if len(up_lines) > 3 else ""], [blood_lines[3] if len(blood_lines) > 3 else ""], canonical=True, normalize_placeholders=True)
        streaming = {"row": 3, "rows": h1_comparison["rows"], "cells": h1_comparison["cells"]}
        if h1_comparison["rows"] or h1_comparison["cells"]:
            errors.append(f"streaming H1 row: {h1_comparison['rows']} rows/{h1_comparison['cells']} cells differ")

        mouse_root = root / "mouse"
        up_mouse = run_mouse_h1(upstream_bin, "upstream", mouse_root, server)
        blood_mouse = run_mouse_h1(blood_bin, "blood", mouse_root, server)
        expected_payload = base64.b64encode(b"one").decode("ascii")
        comparisons += 1
        if up_mouse["payloads"] != blood_mouse["payloads"]:
            errors.append(f"OSC52 payloads {up_mouse['payloads']!r} != {blood_mouse['payloads']!r}")
        comparisons += 1
        if blood_mouse["payloads"] != [expected_payload]:
            errors.append(f"Blood OSC52 payloads {blood_mouse['payloads']!r} != expected {[expected_payload]!r}")
        mouse_states = {}
        for state in MOUSE_STATES:
            comparison = compare_lines(up_mouse["snaps"][state], blood_mouse["snaps"][state])
            comparisons += 1
            mouse_states[state] = {"rows": comparison["rows"], "cells": comparison["cells"]}
            if comparison["rows"] or comparison["cells"]:
                errors.append(f"mouse {state}: {comparison['rows']} rows/{comparison['cells']} cells differ")
            comparisons += 1
            up_cursor = up_mouse["cursors"][state]
            blood_cursor = blood_mouse["cursors"][state]
            if up_cursor.get("visible") or blood_cursor.get("visible"):
                if up_cursor != blood_cursor:
                    errors.append(f"mouse {state} cursor {up_cursor!r} != {blood_cursor!r}")

        passed = not errors
        artifact = {
            "passed": passed,
            "upstream_sha": UPSTREAM_SHA,
            "upstream_binary": str(upstream_bin),
            "upstream_binary_sha256": sha256(upstream_bin),
            "blood_binary": str(blood_bin),
            "blood_binary_sha256": sha256(blood_bin),
            "comparisons": comparisons,
            "geometry_results": geometry_results,
            "streaming_h1": streaming,
            "mouse_h1": {
                "states": mouse_states,
                "upstream_payloads": up_mouse["payloads"],
                "blood_payloads": blood_mouse["payloads"],
                "expected_decoded_payload": "one",
            },
            "errors": errors,
            "scope": "physical tmux comparison against the pinned upstream binary using the deterministic loopback provider. Completed markdown H1-H6 final transcripts are compared as full canonical cell+SGR screens at 80x24, 100x30, 120x30, and 160x40. A held-open streaming H1 row is compared at 100x30. A forward H1 mouse drag is compared for mouse-down/drag/release/copied screens, cursor state, and exact delayed OSC52 payload.",
            "known_gaps": [
                "long/wrapped headings, Unicode headings, headings inside lists/quotes/code blocks, alternate themes, reversed drags, double/triple click, scrolled transcript hit recovery, native clipboard integration, and pixel parity remain open",
                "canonical cell+SGR equality is terminal-cell evidence, not pixel parity",
            ],
        }
        ARTIFACT.write_text(json.dumps(artifact, indent=2) + "\n")
        print(json.dumps({"passed": passed, "comparisons": comparisons, "errors": errors[:8], "geometry_results": geometry_results, "mouse_payloads": blood_mouse["payloads"]}))
        if not passed:
            raise SystemExit(1)
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
