#!/usr/bin/env python3
"""Paired physical proof for upstream sidebar focus, mouse routing, and scrolling."""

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

UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
ARTIFACT = pathlib.Path("docs/ux/sidebar-scroll-focus-milestone-evidence-2027-01-02.json")


def raw(session, sequence):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def key(session, name):
    subprocess.run(["tmux", "send-keys", "-t", session, name], check=True)


def click(session, x, y):
    raw(session, f"\x1b[<0;{x + 1};{y + 1}M")
    time.sleep(0.05)
    raw(session, f"\x1b[<0;{x + 1};{y + 1}m")
    time.sleep(0.14)


def wheel(session, direction, x=100, y=10):
    button = 64 if direction == "up" else 65
    raw(session, f"\x1b[<{button};{x + 1};{y + 1}M")
    time.sleep(0.09)


def capture(session):
    return subprocess.run(["tmux", "capture-pane", "-t", session, "-p", "-e"], capture_output=True, text=True, check=True).stdout


def wait_final_sidebar_usage(session, timeout=5.0):
    # Streamed text can become visible before either implementation applies the
    # final usage event. Wait for the idle editor prompt instead of racing that
    # provider-event settlement.
    deadline = time.time() + timeout
    while time.time() < deadline:
        text = plain(capture(session))
        if re.search(r"(?:^|\n)\s*(?:>|:::) Ready", text):
            return
        time.sleep(0.05)
    raise AssertionError("idle editor prompt did not settle")


def plain(capture_text):
    return re.sub(r"\x1b\[[0-9;]*m", "", capture_text)


def make_project(root, server_port, skill_count):
    project = bp.make_project(root, server_port)
    for index in range(skill_count):
        directory = project / ".crush/skills" / f"zz-skill-{index:02d}"
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text(
            f"---\nname: zz-skill-{index:02d}\ndescription: Synthetic scroll fixture {index}.\n---\n# Skill {index}\n"
        )
    return project


def run_scenario(binary, side, project, root, scenario, server, skill_count):
    data = root / f"{scenario}-{side}-data"
    data.mkdir()
    global_data = root / f"{scenario}-{side}-global"
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"sb{scenario[:3]}{side[:2]}", global_data=global_data)
    captures = {}
    try:
        bp.wait_token(session, ":::", timeout=8)
        bp.type_prompt(session, "hello")
        bp.wait_token(session, "bench-response-hello", timeout=8)
        wait_final_sidebar_usage(session)
        time.sleep(0.2)

        def cap(name):
            captures[name] = capture(session)

        if scenario == "mouse":
            cap("base")
            click(session, 100, 10)
            cap("clicked")
            wheel(session, "down")
            cap("wheeldown1")
            wheel(session, "down")
            cap("wheeldown2")
            wheel(session, "up")
            cap("wheelup")
        elif scenario == "keyboard":
            click(session, 100, 10)
            key(session, "Down")
            time.sleep(0.1)
            cap("key_down1")
            key(session, "Down")
            time.sleep(0.1)
            cap("key_down2")
            key(session, "End")
            time.sleep(0.1)
            cap("key_end")
            key(session, "Up")
            time.sleep(0.1)
            cap("key_up")
            key(session, "Home")
            time.sleep(0.1)
            cap("key_home")
            key(session, "h")
            time.sleep(0.1)
            cap("key_h_chat")
            key(session, "l")
            time.sleep(0.1)
            cap("key_l_sidebar")
            key(session, "Tab")
            time.sleep(0.1)
            cap("key_tab_editor")
        elif scenario == "bounds":
            click(session, 87, 10)
            cap("outside_left_click")
            click(session, 88, 10)
            cap("left_boundary_click")
            for _ in range(20):
                wheel(session, "down")
            cap("bottom_clamped")
            click(session, 50, 5)
            cap("chat_click")
            click(session, 88, 10)
            click(session, 20, 25)
            cap("editor_click")
            click(session, 119, 10)
            cap("right_outside_click")
        elif scenario == "static":
            cap("base")
            click(session, 100, 10)
            cap("nonscrollable_click")
        else:
            raise AssertionError(scenario)
        return captures
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def compare_state(upstream_caps, blood_caps, state):
    result = compare_sgr_lines(
        upstream_caps[state].splitlines(),
        blood_caps[state].splitlines(),
        canonical=True,
        normalize_placeholders=True,
    )
    errors = []
    if result["rows"] != 0 or result["cells"] != 0:
        errors.append(f"canonical mismatch rows={result['rows']} cells={result['cells']}")
    return {"pass": not errors, "canonical_cell_sgr": result, "errors": errors}


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin")
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-sidebar3")
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="sidebar-scroll-proof-"))
    results = {}
    errors = []
    comparisons = 0
    semantic_checks = {}
    try:
        scroll_project = make_project(root / "scroll", server.server_port, 16)
        static_project = make_project(root / "static", server.server_port, 0)
        for scenario, project in [("mouse", scroll_project), ("keyboard", scroll_project), ("bounds", scroll_project), ("static", static_project)]:
            scenario_root = root / f"run-{scenario}"
            scenario_root.mkdir()
            up = run_scenario(upstream, "upstream", project, scenario_root, scenario, server, 16 if scenario != "static" else 0)
            candidate = run_scenario(blood, "blood", project, scenario_root, scenario, server, 16 if scenario != "static" else 0)
            states = {}
            scenario_errors = []
            for state in up:
                comparisons += 1
                compared = compare_state(up, candidate, state)
                states[state] = compared
                scenario_errors.extend(f"{state}: {x}" for x in compared["errors"])
            results[scenario] = {"pass": not scenario_errors, "states": states, "errors": scenario_errors}
            errors.extend(f"{scenario}: {x}" for x in scenario_errors)
            if scenario == "mouse":
                semantic_checks["project_skill_visible"] = "zz-skill-00" in plain(up["base"]) and "zz-skill-00" in plain(candidate["base"])
                semantic_checks["focus_scrollbar_visible"] = "┃" in plain(up["clicked"]) and "┃" in plain(candidate["clicked"])
            if scenario == "bounds":
                semantic_checks["bottom_skill_visible"] = "zz-skill-15" in plain(up["bottom_clamped"]) and "zz-skill-15" in plain(candidate["bottom_clamped"])
            if scenario == "static":
                semantic_checks["nonscrollable_no_focus_scrollbar"] = "┃" not in plain(up["nonscrollable_click"]) and "┃" not in plain(candidate["nonscrollable_click"])
        for name, ok in semantic_checks.items():
            comparisons += 1
            if not ok:
                errors.append(f"semantic {name} failed")
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)

    passed = not errors and all(semantic_checks.values())
    artifact = {
        "proof": "paired upstream/Blood sidebar focus mouse routing keyboard and scroll lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 120, "rows": 30, "type": "tmux canonical cells+SGR"},
        "upstream_binary": str(upstream),
        "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "fixture": "16 synthetic project skills under .crush/skills make the upstream sidebar scrollable; static scenario has no extra skills",
        "scenarios": results,
        "semantic_checks": semantic_checks,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "wide 120x30 sidebar after one simple assistant turn: project skill discovery in .crush/skills, clipped virtual scrolling, exact scrollbar geometry/style, click focus routing, wheel accumulation/clamping, keyboard Down/Up/End/Home by upstream increments, h/left focus-chat, l/right focus-sidebar, Tab focus-editor, click-outside focus and immediate scrollbar hiding, boundary clicks, and non-scrollable sidebar click inactivity. Resize reflow, channels/subagents/background-job/LSP/MCP populated sections, global/custom path precedence breadth, pixel parity, and narrow-layout sidebar behavior remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "scenarios": len(results), "errors": errors[:20], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
