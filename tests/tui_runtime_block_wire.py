#!/usr/bin/env python3
"""Compare runtime shell block enforcement after interactive approval with exact upstream."""

import hashlib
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

from cell_sgr_compare import canonical_cell, parse_cells

UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
CASES = {
    "dynamic_bare_name": {"command": "CMD=curl; $CMD x", "approval_key": "a"},
    "hidden_opaque_env": {"command": "env -S 'echo ok'; W=-S; env $W 'echo no'", "approval_key": "a"},
    "dynamic_enter_defaults_to_deny": {"command": "CMD=curl; $CMD x", "approval_key": "Enter"},
    "substitution_enter_defaults_to_deny": {"command": "echo $(date)", "approval_key": "Enter"},
    "process_redirect_enter_defaults_to_deny": {"command": "echo hi > >(date)", "approval_key": "Enter"},
}


def tmux(*args):
    subprocess.run(["tmux", *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def cursor_state(session):
    raw = subprocess.check_output([
        "tmux", "display-message", "-p", "-t", session,
        "#{cursor_x},#{cursor_y},#{cursor_flag}",
    ], text=True).strip()
    try:
        x, y, flag = raw.split(",")
        return {"x": int(x), "y": int(y), "visible": flag == "1"}
    except Exception:
        return {"raw": raw, "visible": False}


def capture(session, path):
    subprocess.run(["tmux", "capture-pane", "-p", "-e", "-t", session, "-S", "-200"], check=True, stdout=open(path, "w"), stderr=subprocess.DEVNULL)
    text = pathlib.Path(path).read_text(errors="replace")
    plain = re.sub(r"\x1b(?:\[[0-9;:?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))", "", text)
    pathlib.Path(str(path).replace(".sgr.txt", ".sgr.plain.txt")).write_text(plain)
    return plain




def permission_dialog_compare(out_dir, case_name):
    def load(side):
        raw_path = out_dir / f"{side}-{case_name}-prompt.sgr.txt"
        plain_path = out_dir / f"{side}-{case_name}-prompt.sgr.plain.txt"
        raw = raw_path.read_text(errors="replace").splitlines()
        plain = plain_path.read_text(errors="replace").splitlines()
        try:
            title = next(index for index, line in enumerate(plain) if "Permission Required" in line)
            top = max(index for index in range(title) if "╭" in plain[index])
            bottom = next(index for index in range(title, len(plain)) if "╰" in plain[index])
            left = plain[top].find("╭")
            right = plain[title].rfind("│")
        except StopIteration:
            return None
        rows = []
        for index in range(top, bottom + 1):
            cells = parse_cells(raw[index])
            rows.append(cells[left:right + 1])
        return {"rows": rows, "geometry": (top, bottom, left, right)}

    upstream = load("upstream")
    blood = load("blood")
    if upstream is None or blood is None:
        return {"rows": 999, "cells": 999, "details": [{"error": "permission dialog region missing"}]}
    details = []
    total = 0
    row_count = max(len(upstream["rows"]), len(blood["rows"]))
    for row in range(row_count):
        left_rows = upstream["rows"][row] if row < len(upstream["rows"]) else []
        right_rows = blood["rows"][row] if row < len(blood["rows"]) else []
        mismatches = []
        for col in range(max(len(left_rows), len(right_rows))):
            upstream_cell = left_rows[col] if col < len(left_rows) else (" ", {})
            blood_cell = right_rows[col] if col < len(right_rows) else (" ", {})
            if canonical_cell(upstream_cell) != canonical_cell(blood_cell):
                mismatches.append({"col": col, "upstream": repr(canonical_cell(upstream_cell)), "blood": repr(canonical_cell(blood_cell))})
        if mismatches:
            details.append({"row": row, "count": len(mismatches), "cells": mismatches[:8]})
            total += len(mismatches)
    if upstream["geometry"] != blood["geometry"]:
        total += 1
        details.append({"error": "dialog geometry mismatch", "upstream": upstream["geometry"], "blood": blood["geometry"]})
    return {"rows": len(details), "cells": total, "details": details[:10]}

def warning_reasons(screen):
    lines = screen.splitlines()
    reasons = []
    for index, line in enumerate(lines):
        if "Potentially dangerous:" not in line:
            continue
        first = line.split("Potentially dangerous:", 1)[1]
        if "│" in first:
            first = first.rsplit("│", 1)[0]
        reason = first.strip()
        cursor = index + 1
        while cursor < len(lines):
            continuation = lines[cursor]
            if "│" not in continuation:
                break
            left = continuation.find("│")
            right = continuation.rfind("│")
            if right <= left:
                break
            content = continuation[left + 1:right].strip()
            if not content:
                break
            reason += " " + content
            cursor += 1
        reasons.append(reason)
    return reasons

def normalize_value(value, project, data, port):
    text = json.dumps(value, sort_keys=True, separators=(",", ":"))
    text = text.replace(str(project), "<PROJECT>").replace(str(data), "<DATA>").replace(str(port), "<PORT>")
    return json.loads(text)


def run_case(side, binary, case_name, command, fixture_root, out_dir, approval_key):
    root = fixture_root / side / case_name
    project = root / "project"
    data = root / "data"
    project.mkdir(parents=True)
    data.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    state = {"requests": 0, "errors": [], "payloads": []}

    def chunks(payload):
        tool_results = {str(message.get("tool_call_id", "")) for message in payload.get("messages", []) if message.get("role") == "tool"}
        if payload.get("tools") and "runtimecall_1" not in tool_results:
            return [
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "runtimecall_1", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": command, "description": "Runtime guard probe", "timeout": 120000})}}]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        return [
            {"choices": [{"delta": {"role": "assistant", "content": "runtime-complete"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
        ]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return
        def do_POST(self):
            try:
                payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode())
                state["requests"] += 1
                state["payloads"].append(payload)
                body = "".join("data: " + json.dumps(item, separators=(",", ":")) + "\n\n" for item in chunks(payload)) + "data: [DONE]\n\n"
                encoded = body.encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
            except Exception as exc:
                state["errors"].append(str(exc))
                try: self.send_error(500)
                except Exception: pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }))
    session = f"crush-runtimeblock-{side}-{case_name}-{os.getpid()}"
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
        prompt_screen = ""
        while time.time() < deadline:
            time.sleep(0.1)
            prompt_screen = capture(session, out_dir / f"{side}-{case_name}-prompt.sgr.txt")
            if "Permission Required" in prompt_screen:
                break
        time.sleep(0.5)
        tmux("send-keys", "-t", session, approval_key)
        deadline = time.time() + 8
        final_screen = ""
        while time.time() < deadline:
            time.sleep(0.2)
            final_screen = capture(session, out_dir / f"{side}-{case_name}-final.sgr.txt")
            if "runtime-complete" in final_screen:
                break
        time.sleep(0.5)
        final_screen = capture(session, out_dir / f"{side}-{case_name}-final.sgr.txt")
        continuation_payloads = []
        tool_results = []
        for payload in state["payloads"]:
            messages = [message for message in payload.get("messages", []) if message.get("role") == "tool" and message.get("tool_call_id") == "runtimecall_1"]
            if messages:
                continuation_payloads.append(normalize_value(payload, project, data, server.server_port))
                tool_results.append(normalize_value(messages[-1], project, data, server.server_port))
        return {
            "prompt_visible": "Permission Required" in prompt_screen,
            "danger_warning_visible": "Potentially dangerous:" in prompt_screen,
            "danger_warnings": warning_reasons(prompt_screen),
            "completed": "runtime-complete" in final_screen,
            "final_screen": final_screen,
            "continuation_payloads": continuation_payloads,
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
    out_dir = pathlib.Path(sys.argv[3] if len(sys.argv) > 3 else "docs/ux/runtime-block").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    fixture_root = pathlib.Path("/tmp/crush-runtime-block-fixture")
    shutil.rmtree(fixture_root, ignore_errors=True)
    fixture_root.mkdir(parents=True)
    cases = {}
    try:
        for case_name, spec in CASES.items():
            command = spec["command"]
            up = run_case("upstream", upstream, case_name, command, fixture_root, out_dir, spec["approval_key"])
            bl = run_case("blood", blood, case_name, command, fixture_root, out_dir, spec["approval_key"])
            dialog_compare = permission_dialog_compare(out_dir, case_name)
            comparisons = {
                "prompt_exact": up["prompt_visible"] and bl["prompt_visible"],
                "dialog_canonical_cell_sgr_exact": dialog_compare["rows"] == 0 and dialog_compare["cells"] == 0,
                "danger_warning_exact": up["danger_warning_visible"] == bl["danger_warning_visible"],
                "danger_reason_exact": up["danger_warnings"] == bl["danger_warnings"],
                "completion_exact": up["completed"] == bl["completed"],
                "continuation_count_exact": len(up["continuation_payloads"]) == len(bl["continuation_payloads"]),
                "tool_results_exact": up["tool_results"] == bl["tool_results"],
                "continuation_wire_exact": up["continuation_payloads"] == bl["continuation_payloads"],
                "no_server_errors": not up["errors"] and not bl["errors"],
            }
            cases[case_name] = {"upstream": {k: v for k, v in up.items() if k != "final_screen"}, "blood": {k: v for k, v in bl.items() if k != "final_screen"}, "dialog_canonical": dialog_compare, "comparisons": comparisons, "passed": all(comparisons.values())}
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
    report = {
        "date": "2026-12-30",
        "upstream_binary": str(upstream),
        "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_binary": str(blood),
        "blood_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "purpose": "Prove runtime shell block enforcement after approval against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Approve dynamically revealing shell lines in fullscreen normal mode (or press Enter for dangerous-default denial cases), then compare danger reasons, cropped permission-dialog canonical cell+SGR state, continuation provider wires, and exact tool-result objects after normalizing only project/data/port values.",
        "cases": cases,
        "passed": all(result["passed"] for result in cases.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-runtime-block-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [f"{name}.{key}" for name, result in cases.items() for key, value in result["comparisons"].items() if not value], "case_passed": {name: result["passed"] for name, result in cases.items()}}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
