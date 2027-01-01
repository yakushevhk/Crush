#!/usr/bin/env python3
"""Real-xterm terminal background lifecycle proof for the Blood fullscreen shell."""
import hashlib
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base
from PIL import Image

ORIGINAL = (255, 255, 170)
CHANGED = (170, 255, 255)
CRUSH_DARK = (32, 31, 38)


def top_color(path):
    image = Image.open(path).convert("RGB")
    colors = sorted(image.getcolors(image.width * image.height), reverse=True)
    return colors[0][1], colors[0][0] / float(image.width * image.height)


def crush_pids(binary, marker):
    out = []
    for proc in pathlib.Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            parts = (proc / "cmdline").read_bytes().split(b"\0")
        except (FileNotFoundError, PermissionError):
            continue
        if parts and parts[0] == str(binary).encode() and marker.encode() in parts:
            out.append(int(proc.name))
    return out


def run_case(binary, out_dir, kind, expected_after=ORIGINAL, prefix=""):
    root = pathlib.Path(f"/tmp/crush-terminal-bg-{kind}-{os.getpid()}")
    shutil.rmtree(root, ignore_errors=True)
    (root / "data").mkdir(parents=True)
    (root / "project").mkdir()
    before = base.xterm_ids()
    command = prefix + (
        f"cd '{root}/project' && env TERM=xterm-256color CRUSH_TUI=1 '{binary}' "
        f"--cwd '{root}/project' --data-dir '{root}/data' --normal interactive; echo RESTORED; sleep 20"
    )
    process = subprocess.Popen([
        "xterm", "-geometry", "80x24+40+40", "-fn", "6x13", "-bg", "#ffffaa",
        "-e", "sh", "-c", command,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    window = None
    deadline = time.time() + 5
    while time.time() < deadline:
        new = list(base.xterm_ids() - before)
        if new:
            window = sorted(new, key=int)[-1]
            break
        time.sleep(0.05)
    if window is None:
        process.terminate()
        raise RuntimeError("xterm window did not appear")
    try:
        time.sleep(2.0)
        during = out_dir / f"terminal-bg-{kind}-during.png"
        after = out_dir / f"terminal-bg-{kind}-after.png"
        subprocess.run(["import", "-window", window, str(during)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        if kind == "ctrlc":
            subprocess.run(["xdotool", "windowactivate", window], stderr=subprocess.DEVNULL)
            time.sleep(0.2)
            subprocess.run(["xdotool", "key", "ctrl+c"], stderr=subprocess.DEVNULL)
        else:
            pids = crush_pids(binary, str(root / "data"))
            if not pids:
                raise RuntimeError("could not find crush process for SIGINT")
            for pid in pids:
                os.kill(pid, signal.SIGINT)
        time.sleep(1.5)
        subprocess.run(["import", "-window", window, str(after)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        during_color, during_fraction = top_color(during)
        after_color, after_fraction = top_color(after)
        return {
            "kind": kind,
            "window": window,
            "during_png": str(during),
            "after_png": str(after),
            "during_sha256": hashlib.sha256(during.read_bytes()).hexdigest(),
            "after_sha256": hashlib.sha256(after.read_bytes()).hexdigest(),
            "during_color": during_color,
            "after_color": after_color,
            "during_fraction": during_fraction,
            "after_fraction": after_fraction,
            "dark_during": during_color == CRUSH_DARK and during_fraction > 0.9,
            "original_after": after_color == expected_after and after_fraction > 0.9,
        }
    finally:
        try:
            process.terminate()
        except ProcessLookupError:
            pass
        shutil.rmtree(root, ignore_errors=True)


def main():
    binary = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-dev").resolve()
    out_dir = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "docs/ux").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cases = [
        run_case(binary, out_dir, "ctrlc"),
        run_case(binary, out_dir, "sigint"),
        run_case(binary, out_dir, "changedctrlc", CHANGED, "printf '\\033]11;#aaffff\\007'; "),
    ]
    report = {
        "suite": "terminal_background_restore_real_xterm",
        "binary": str(binary),
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "fixture": "real xterm 80x24, font 6x13; default background #ffffaa plus one runtime-changed #aaffff case; dominant full-window pixel color sampled before/after ctrl-c key quit and external SIGINT",
        "cases": cases,
        "passed": all(case["dark_during"] and case["original_after"] for case in cases),
    }
    report_path = out_dir / "terminal-background-restore-proof.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True))
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
