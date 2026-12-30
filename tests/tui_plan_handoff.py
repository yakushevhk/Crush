#!/usr/bin/env python3
"""Paired physical proof for plan cards and the plan-handoff inline editor."""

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


def mouse_down(session, col, row, button=0):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", f"\x1b[<{button};{col};{row}M"], check=True)


def mouse_up(session, col, row, button=0):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", f"\x1b[<{button};{col};{row}m"], check=True)


def click(session, col, row, button=0):
    mouse_down(session, col, row, button)
    time.sleep(0.03)
    mouse_up(session, col, row, button)


def normalize_capture(text):
    lines = []
    for line in text.splitlines():
        line = re.sub(r"\d\d:\d\d", "TIME", line)
        line = re.sub(r"0% \(\d+\)", "0% (N)", line)
        if "   > Ready" in line:
            line = re.sub(r"^   > Ready.*$", "   > READY", line, count=1)
        lines.append(line)
    while len(lines) < 30:
        lines.append("")
    return lines[:30]


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_one(binary, side, project, root, action):
    tag = f"{side}-{action}"
    data = root / f"data-{tag}"
    data.mkdir()
    start_count = len(bp.BenchHandler.request_models)
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"planhand{tag}", global_data=root / f"global-{tag}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.send(session, "BTab")
        time.sleep(0.8 if side == "upstream" else 0.45)
        bp.type_prompt(session, "planready")
        if not bp.wait_text(session, "Ready to start coding?", timeout=8)[0]:
            raise RuntimeError(f"{side} did not open plan handoff")
        time.sleep(0.25)
        initial = bp.capture(session)
        final = initial
        collapsed = ""
        if action == "edit":
            bp.send(session, "n")
            time.sleep(0.5)
            final = bp.capture(session)
        elif action in {"coding", "yolo"}:
            bp.send(session, "c" if action == "coding" else "y")
            bp.wait_text(session, "bench-response-Implement the plan.", timeout=8)
            time.sleep(0.7)
            final = bp.capture(session)
        elif action == "collapse":
            bp.send(session, "Escape")
            time.sleep(0.35)
            collapsed = bp.capture(session)
            bp.send(session, "Tab")
            time.sleep(0.35)
            final = bp.capture(session)
        elif action == "feedback":
            bp.send(session, "n")
            time.sleep(0.25)
            bp.type_prompt(session, "revise-this")
            bp.wait_text(session, "bench-response-revise-this", timeout=8)
            time.sleep(0.7)
            final = bp.capture(session)
        elif action in {"mousecoding", "mouseyolo"}:
            click(session, 8 if action == "mousecoding" else 28, 26)
            bp.wait_text(session, "bench-response-Implement the plan.", timeout=8)
            time.sleep(0.7)
            final = bp.capture(session)
        elif action == "mouseedit":
            click(session, 50, 26)
            time.sleep(0.5)
            final = bp.capture(session)
        entries = list(bp.BenchHandler.request_models[start_count:])
        return {"initial": initial, "collapsed": collapsed if action == "collapse" else "", "final": final, "entries": entries}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def compare(upstream, blood):
    up = normalize_capture(upstream)
    down = normalize_capture(blood)
    return up == down, [{"row": index + 1, "upstream": up[index], "blood": down[index]} for index in range(30) if up[index] != down[index]]


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_plan_handoff.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="plan-handoff-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    bp.BenchHandler.request_models = []
    try:
        project = bp.make_project(root, server.server_port)
        results = {}
        for action in ["initial", "edit", "coding", "yolo", "collapse", "feedback", "mousecoding", "mouseyolo", "mouseedit"]:
            results[action] = {
                "upstream": run_one(sys.argv[1], "upstream", project, root, action),
                "blood": run_one(sys.argv[2], "blood", project, root, action),
            }
    finally:
        server.shutdown()
        server.server_close()

    matches = {}
    diffs = {}
    for action in ["initial", "edit", "mouseedit"]:
        same, rows = compare(results[action]["upstream"]["final"], results[action]["blood"]["final"])
        matches[f"{action}_visual_rows"] = same
        diffs[action] = rows
    same, rows = compare(results["collapse"]["upstream"]["collapsed"], results["collapse"]["blood"]["collapsed"])
    matches["collapse_visual_rows"] = same
    diffs["collapse"] = rows
    same, rows = compare(results["collapse"]["upstream"]["final"], results["collapse"]["blood"]["final"])
    matches["collapse_refocus_visual_rows"] = same
    diffs["collapse_refocus"] = rows

    functional = {}
    for action, badge in [("coding", "▼ NORMAL"), ("yolo", "▼ YOLO"), ("mousecoding", "▼ NORMAL"), ("mouseyolo", "▼ YOLO")]:
        for side in ["upstream", "blood"]:
            final = results[action][side]["final"]
            entries = results[action][side]["entries"]
            agent_entries = [entry for entry in entries if entry.get("has_tools")]
            mutation_names = {"bash", "write", "edit"}
            functional[f"{action}_{side}_response_visible"] = "bench-response-Implement the plan." in final
            functional[f"{action}_{side}_hidden_continue_prompt"] = "│ Implement the plan." not in final
            functional[f"{action}_{side}_badge"] = badge in final
            functional[f"{action}_{side}_second_agent_request"] = len(agent_entries) >= 2
            if len(agent_entries) >= 2:
                plan_names = set(agent_entries[0].get("tool_names", []))
                coder_names = set(agent_entries[-1].get("tool_names", []))
                functional[f"{action}_{side}_plan_mutations_absent"] = not (plan_names & mutation_names)
                functional[f"{action}_{side}_coder_mutations_restored"] = "bash" in coder_names and "write" in coder_names and "edit" in coder_names
            else:
                functional[f"{action}_{side}_plan_mutations_absent"] = False
                functional[f"{action}_{side}_coder_mutations_restored"] = False
    for action in ["coding", "yolo", "feedback", "mousecoding", "mouseyolo"]:
        same, rows = compare(results[action]["upstream"]["final"], results[action]["blood"]["final"])
        matches[f"{action}_visual_rows"] = same
        diffs[action] = rows
    for action in ["collapse", "feedback"]:
        for side in ["upstream", "blood"]:
            final = results[action][side]["final"]
            entries = results[action][side]["entries"]
            if action == "collapse":
                functional[f"{action}_{side}_handoff_remains_visible"] = "Ready to start coding?" in final
                functional[f"{action}_{side}_no_extra_agent_request"] = len([entry for entry in entries if entry.get("has_tools")]) == 1
            else:
                agent_entries = [entry for entry in entries if entry.get("has_tools")]
                functional[f"{action}_{side}_feedback_response_visible"] = "bench-response-revise-this" in final
                functional[f"{action}_{side}_feedback_prompt_visible"] = "│ revise-this" in final
                functional[f"{action}_{side}_revision_agent_request"] = len(agent_entries) >= 2

    passed = all(matches.values()) and all(functional.values())
    artifact = {
        "passed": passed,
        "width": 120,
        "height": 30,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "matches": matches,
        "functional": functional,
        "diffs": diffs,
        "upstream_final_rows": {action: normalize_capture(results[action]["upstream"]["final"]) for action in results},
        "blood_final_rows": {action: normalize_capture(results[action]["blood"]["final"]) for action in results},
        "upstream_wire_entries": {action: results[action]["upstream"]["entries"] for action in results},
        "blood_wire_entries": {action: results[action]["blood"]["entries"] for action in results},
        "scope": "physical tmux comparison at 120x30 using the same deterministic loopback provider and project: shift+tab into plan mode, a completed CRUSH_PLAN response renders as a bordered markdown card with markers hidden, the inline handoff opens, keyboard and mouse entry into Revise plan editing layout matches, feedback submission starts a visible revision turn, Escape moves focus to chat without hiding the handoff and Tab restores handoff focus without another agent request, keyboard and mouse Start coding and Code with YOLO switch modes and send the hidden 'Implement the plan.' continuation, and coder mutation tools return after the plan-only request. Dynamic clock minutes, usage totals affected by asynchronous title generation, and random ready-placeholder wording are masked.",
        "known_gaps": [
            "exact provider tool inventory still differs because upstream exposes asynchronous agent_dispatch/agent_send/agent_status/agent_stop and sourcegraph while Blood uses synchronous agent",
            "streaming open-card rendering, markdown features beyond this fixture, mouse text selection/hover precision, asynchronous backend mode-switch failures, multi-client follow behavior, narrow sizes, SGR/pixel equality, and full Plan agent lifecycle remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-plan-handoff-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "matches": matches, "functional_failed": sorted(k for k, v in functional.items() if not v)}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
