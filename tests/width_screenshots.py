#!/usr/bin/env python3
"""Capture real X11 xterm screenshots of the current line-oriented interactive UI.

The harness is local-evidence only: CI runners ordinarily have no X display. It
uses exact xterm column geometry, a synthetic project, and no provider traffic.
"""
import hashlib
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


def run(cmd, **kwargs):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15, **kwargs)


def xterm_ids():
    proc = run(["xdotool", "search", "--class", "xterm"])
    return {line.strip() for line in proc.stdout.splitlines() if line.strip()}


def capture_width(binary, root, width, out_dir):
    project = root / f"project-{width}"
    data = root / f"data-{width}"
    (project / "src").mkdir(parents=True)
    data.mkdir()
    (project / "src" / "deep_fuzzy_target.txt").write_text("synthetic\n")
    (project / "README.md").write_text("synthetic\n")
    (project / "crush.json").write_text(json.dumps({"providers": {}, "models": {}}))
    input_text = "/files dfzt\\n/model\\n/session\\n/exit\\n"
    shell = (
        f"printf {shlex.quote(input_text)} | {shlex.quote(str(binary))} "
        f"--cwd {shlex.quote(str(project))} --data-dir {shlex.quote(str(data))} interactive --yolo; "
        "printf '\\nterminal-geometry: '; stty size; "
        "echo screenshot-complete; sleep 30"
    )
    before = xterm_ids()
    proc = subprocess.Popen([
        "xterm", "-geometry", f"{width}x24+5+5", "-fn", "6x13",
        "-e", "bash", "-lc", shell,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    window = None
    try:
        deadline = time.time() + 8
        while time.time() < deadline:
            new_ids = xterm_ids() - before
            if new_ids:
                window = sorted(new_ids, key=int)[-1]
                break
            time.sleep(0.1)
        if window is None:
            raise RuntimeError("xterm window did not appear")
        time.sleep(1.8)
        png = out_dir / f"interactive-{width}-cols.png"
        shot = subprocess.run(["import", "-window", window, str(png)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        if shot.returncode != 0:
            raise RuntimeError("import failed: " + shot.stderr)
        identify = run(["identify", str(png)])
        parts = identify.stdout.split()
        dimensions = parts[2] if len(parts) > 2 else "unknown"
        px_w, px_h = [int(x) for x in dimensions.split("x")[:2]] if "x" in dimensions else (0, 0)
        # xterm's 6x13 font plus its small border gives width*6+4 pixels.
        expected_width = width * 6 + 4
        passed = px_w == expected_width and px_h >= 24 * 13 and png.stat().st_size > 1000
        return {
            "passed": passed,
            "columns": width,
            "rows": 24,
            "font": "6x13",
            "png": str(png),
            "sha256": hashlib.sha256(png.read_bytes()).hexdigest(),
            "pixels": {"width": px_w, "height": px_h},
            "expected_pixel_width": expected_width,
            "window": window,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()


def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    out_dir = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "docs/ux").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("DISPLAY"):
        raise SystemExit("DISPLAY is required for real xterm screenshots")
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-width-shots-"))
    try:
        results = {str(width): capture_width(binary, root, width, out_dir) for width in (80, 120, 160)}
        report = {
            "suite": "width_screenshots",
            "binary": str(binary),
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "display": os.environ.get("DISPLAY"),
            "terminal": "xterm",
            "scope": "line-oriented interactive bootstrap; full-screen TUI is still missing",
            "passed": all(item["passed"] for item in results.values()),
            "widths": results,
        }
        report_path = out_dir / "width-screenshots-2026-12-30.json"
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["passed"] else 1
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
