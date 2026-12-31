#!/usr/bin/env python3
"""Compare interactive Allow-once and Deny permission semantics with exact upstream."""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cell_sgr_compare import compare_sgr_lines

UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"


def tmux(*args):
    subprocess.run(["tmux", *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def capture(session, path):
    subprocess.run(["tmux", "capture-pane", "-p", "-e", "-t", session, "-S", "-200"], check=True, stdout=open(path, "w"), stderr=subprocess.DEVNULL)
    text = pathlib.Path(path).read_text(errors="replace")
    plain = re.sub(r"\x1b(?:\[[0-9;:?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))", "", text)
    pathlib.Path(str(path).replace(".sgr.txt", ".sgr.plain.txt")).write_text(plain)
    return plain


def final_chunks():
    return [
        {"choices": [{"delta": {"role": "assistant", "content": "decision-complete"}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
    ]


def tool_chunks(call_id, command):
    return [
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": command, "description": "Read fixture", "timeout": 120000})}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    ]


def response_chunks(payload, case_name):
    if not payload.get("tools"):
        return final_chunks()
    tool_results = {str(message.get("tool_call_id", "")) for message in payload.get("messages", []) if message.get("role") == "tool"}
    if "decisioncall_2" in tool_results:
        return final_chunks()
    if "decisioncall_1" in tool_results:
        if case_name == "once_reprompts_program":
            return tool_chunks("decisioncall_2", "cat two.txt")
        return final_chunks()
    return tool_chunks("decisioncall_1", "cat one.txt")


def normalize_value(value, project, data, port):
    text = json.dumps(value, sort_keys=True, separators=(",", ":"))
    text = text.replace(str(project), "<PROJECT>").replace(str(data), "<DATA>").replace(str(port), "<PORT>")
    return json.loads(text)


def denial_card_compare(out_dir, case_name):
    upstream_raw = (out_dir / f"upstream-{case_name}-second.sgr.txt").read_text(errors="replace").splitlines()
    blood_raw = (out_dir / f"blood-{case_name}-second.sgr.txt").read_text(errors="replace").splitlines()
    upstream_plain = (out_dir / f"upstream-{case_name}-second.sgr.plain.txt").read_text(errors="replace").splitlines()
    blood_plain = (out_dir / f"blood-{case_name}-second.sgr.plain.txt").read_text(errors="replace").splitlines()
    try:
        up_start = next(index for index, line in enumerate(upstream_plain) if "× Bash Read fixture" in line)
        bl_start = next(index for index, line in enumerate(blood_plain) if "× Bash Read fixture" in line)
        up_end = next(index for index, line in enumerate(upstream_plain) if "◇ synthetic-model via local in" in line) + 1
        bl_end = next(index for index, line in enumerate(blood_plain) if "◇ synthetic-model via local in" in line) + 1
    except StopIteration:
        return {"rows": 999, "cells": 999, "details": [{"error": "denied card rows missing"}]}
    if up_end - up_start != bl_end - bl_start:
        return {"rows": 999, "cells": 999, "details": [{"error": "denied card row count mismatch", "upstream_rows": up_end - up_start, "blood_rows": bl_end - bl_start}]}
    return compare_sgr_lines(upstream_raw[up_start:up_end], blood_raw[bl_start:bl_end], canonical=True, normalize_placeholders=True)


def run_case(side, binary, case_name, fixture_root, out_dir):
    root = fixture_root / side / case_name
    project = root / "project"
    data = root / "data"
    project.mkdir(parents=True)
    data.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    (project / "one.txt").write_text("one\n")
    (project / "two.txt").write_text("two\n")
    state = {"requests": 0, "errors": [], "payloads": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_POST(self):
            try:
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                payload = json.loads(raw.decode())
                state["requests"] += 1
                state["payloads"].append(payload)
                body = "".join("data: " + json.dumps(item, separators=(",", ":")) + "\n\n" for item in response_chunks(payload, case_name)) + "data: [DONE]\n\n"
                encoded = body.encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
            except Exception as exc:
                state["errors"].append(str(exc))
                try:
                    self.send_error(500)
                except Exception:
                    pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }))
    session = f"crush-permdec-{side}-{case_name}-{os.getpid()}"
    try:
        if side == "upstream":
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        tmux("new-session", "-d", "-s", session, "-x", "110", "-y", "30", shell + "; sleep 3600")
        time.sleep(2)
        tmux("send-keys", "-t", session, "go")
        tmux("send-keys", "-t", session, "Enter")
        deadline = time.time() + 5
        first_screen = ""
        while time.time() < deadline:
            time.sleep(0.1)
            first_screen = capture(session, out_dir / f"{side}-{case_name}-first-prompt.sgr.txt")
            if "Permission Required" in first_screen:
                break
        first_labels = re.findall(r"Allow(?: [A-Za-z0-9_.-]+)? for Session", first_screen)
        time.sleep(1.0)
        if case_name == "deny_blocks_execution":
            tmux("send-keys", "-t", session, "d")
        else:
            tmux("send-keys", "-t", session, "Enter")
        deadline = time.time() + 7
        second_screen = ""
        second_prompt_visible = False
        while time.time() < deadline:
            time.sleep(0.2)
            second_screen = capture(session, out_dir / f"{side}-{case_name}-second.sgr.txt")
            if case_name == "once_reprompts_program" and "Permission Required" in second_screen:
                second_prompt_visible = True
                break
            if case_name == "deny_blocks_execution" and "decision-complete" in second_screen:
                break
        time.sleep(0.3)
        second_screen = capture(session, out_dir / f"{side}-{case_name}-second.sgr.txt")
        if case_name == "once_reprompts_program":
            second_prompt_visible = "Permission Required" in second_screen
        second_labels = re.findall(r"Allow(?: [A-Za-z0-9_.-]+)? for Session", second_screen)
        tool_results = []
        for payload in state["payloads"]:
            messages = [message for message in payload.get("messages", []) if message.get("role") == "tool"]
            if messages:
                normalized = normalize_value(messages[-1], project, data, server.server_port)
                if not tool_results or tool_results[-1] != normalized:
                    tool_results.append(normalized)
        return {
            "first_prompt_visible": "Permission Required" in first_screen,
            "first_labels": first_labels,
            "second_prompt_visible": second_prompt_visible,
            "second_labels": second_labels,
            "completed": "decision-complete" in second_screen,
            "warning_visible": "WARN" in second_screen and "Permission denied." in second_screen,
            "error_icon_visible": "× Bash Read fixture" in second_screen,
            "success_icon_visible": "✓ Bash Read fixture" in second_screen,
            "footer_visible": "◇ synthetic-model via local in" in second_screen,
            "tool_results": tool_results,
            "provider_requests": state["requests"],
            "errors": state["errors"],
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-perm2").resolve()
    out_dir = pathlib.Path(sys.argv[3] if len(sys.argv) > 3 else "docs/ux/permission-decisions").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    fixture_root = pathlib.Path("/tmp/crush-permission-decisions-fixture")
    shutil.rmtree(fixture_root, ignore_errors=True)
    fixture_root.mkdir(parents=True)
    cases = {}
    try:
        for case_name in ["once_reprompts_program", "deny_blocks_execution"]:
            up = run_case("upstream", upstream, case_name, fixture_root, out_dir)
            bl = run_case("blood", blood, case_name, fixture_root, out_dir)
            comparisons = {
                "first_prompt_exact": up["first_prompt_visible"] and bl["first_prompt_visible"],
                "first_label_exact": up["first_labels"] == bl["first_labels"],
                "tool_results_exact": up["tool_results"] == bl["tool_results"],
                "no_server_errors": not up["errors"] and not bl["errors"],
            }
            if case_name == "once_reprompts_program":
                comparisons["second_prompt_exact"] = up["second_prompt_visible"] and bl["second_prompt_visible"]
                comparisons["second_label_exact"] = up["second_labels"] == bl["second_labels"]
                comparisons["first_command_executed_exact"] = any("one\n" in str(item.get("content", "")) for item in up["tool_results"]) and any("one\n" in str(item.get("content", "")) for item in bl["tool_results"])
            else:
                comparisons["no_provider_continuation_exact"] = up["completed"] == bl["completed"] == False
                comparisons["denial_warning_exact"] = up["warning_visible"] and bl["warning_visible"]
                comparisons["denial_icon_exact"] = up["error_icon_visible"] and bl["error_icon_visible"] and not up["success_icon_visible"] and not bl["success_icon_visible"]
                comparisons["denial_footer_exact"] = up["footer_visible"] and bl["footer_visible"]
                comparisons["no_command_output_exact"] = not any("one\n" in str(item.get("content", "")) for item in up["tool_results"]) and not any("one\n" in str(item.get("content", "")) for item in bl["tool_results"])
                denied_card = denial_card_compare(out_dir, case_name)
                comparisons["denied_card_canonical_cell_sgr_exact"] = denied_card["rows"] == 0 and denied_card["cells"] == 0
                up["denied_card_canonical"] = denied_card
            cases[case_name] = {
                "upstream": up,
                "blood": bl,
                "comparisons": comparisons,
                "passed": all(comparisons.values()),
            }
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
    report = {
        "date": "2026-12-30",
        "purpose": "Prove fullscreen Allow-once and Deny backend semantics against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "The mock provider emits cat one.txt, then cat two.txt after a successful first result in the once case. Allow once must execute the first command but prompt again for the second program invocation. Deny must prevent execution and end the turn without another provider continuation. The denied card is compared as canonical cell+SGR rows including the error icon, muted command, warning, spacing, and metadata separator; random elapsed/time digits are normalized. Tool-result payloads are compared exactly after normalizing only project/data/port values.",
        "cases": cases,
        "passed": all(result["passed"] for result in cases.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-permission-decisions-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [f"{name}.{key}" for name, result in cases.items() for key, value in result["comparisons"].items() if not value], "case_passed": {name: result["passed"] for name, result in cases.items()}}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
