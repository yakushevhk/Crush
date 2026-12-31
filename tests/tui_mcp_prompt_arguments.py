#!/usr/bin/env python3
"""Paired physical proof for MCP prompt argument collection and execution."""
import json, os, pathlib, shutil, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_runtime_block_wire as runtime
import coder_file_tool_wire as filewire
from cell_sgr_compare import parse_cells, canonical_cell, DEFAULT_STYLE, blank_dynamic_placeholders

UPSTREAM_SHA = runtime.UPSTREAM_SHA

MCP_SERVER = r'''#!/usr/bin/env python3
import json, sys
for line in sys.stdin:
    try:
        req = json.loads(line)
    except Exception:
        continue
    method = req.get("method")
    rid = req.get("id")
    try:
        with open("mcp-methods.log", "a") as log:
            log.write(json.dumps({"method": method, "params": req.get("params")}, sort_keys=True) + "\n")
    except Exception:
        pass
    if method == "initialize":
        result = {"protocolVersion": "2025-11-25", "capabilities": {"prompts": {}}, "serverInfo": {"name": "prompt-arguments-mock", "version": "1"}}
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        result = {"tools": []}
    elif method == "prompts/list":
        result = {"prompts": [{"name": "review", "title": "Review code", "description": "review synthetic code", "arguments": [{"name": "path", "description": "file to review", "required": True}]}]}
    elif method == "prompts/get":
        result = {"description": "synthetic review", "messages": [{"role": "user", "content": {"type": "text", "text": "prompt-output:" + ((req.get("params") or {}).get("arguments") or {}).get("path", "missing")}}]}
    else:
        if rid is not None:
            print(json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}}), flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": result}), flush=True)
'''

def compare_cell_rows(upstream_rows, blood_rows):
    details = []
    total = 0
    for row, (upstream, blood) in enumerate(zip(upstream_rows, blood_rows)):
        count = max(len(upstream), len(blood))
        mismatches = []
        for col in range(count):
            a = upstream[col] if col < len(upstream) else (" ", {})
            b = blood[col] if col < len(blood) else (" ", {})
            a = canonical_cell(a)
            b = canonical_cell(b)
            if a != b:
                mismatches.append({"col": col, "upstream": repr(a), "blood": repr(b)})
        if mismatches:
            details.append({"row": row, "count": len(mismatches), "cells": mismatches[:20]})
            total += len(mismatches)
    extra = abs(len(upstream_rows) - len(blood_rows))
    return {"rows": len(details) + extra, "cells": total + extra, "details": details}

def cropped_dialog_compare(out_dir, stage, needle="Commands"):
    upstream_text = (out_dir / f"upstream-{stage}.sgr.txt").read_text(errors="replace").splitlines()
    blood_text = (out_dir / f"blood-{stage}.sgr.txt").read_text(errors="replace").splitlines()
    upstream_plain = (out_dir / f"upstream-{stage}.sgr.plain.txt").read_text(errors="replace").splitlines()
    blood_plain = (out_dir / f"blood-{stage}.sgr.plain.txt").read_text(errors="replace").splitlines()
    try:
        us = next(i for i, line in enumerate(upstream_plain) if needle in line)
        bs = next(i for i, line in enumerate(blood_plain) if needle in line)
    except StopIteration:
        return {"rows": 999, "cells": 999, "details": [{"error": "dialog title missing"}]}
    if us == 0 or bs == 0:
        return {"rows": 999, "cells": 999, "details": [{"error": "dialog top missing"}]}
    def crop(lines, plain, start):
        top = start - 1
        border_line = plain[top] if top < len(plain) else ""
        left = border_line.find("╭")
        right = border_line.find("╮", left + 1)
        if left < 0 or right < 0:
            return []
        height = 22
        for row_index, raw_line in enumerate(plain[top + 1:top + 22], start=1):
            if len(raw_line) > left and raw_line[left] == "╰":
                height = row_index + 1
                break
        rows = []
        for raw in lines[top:top + height]:
            cells = parse_cells(raw)
            row = []
            for col in range(left, right + 1):
                row.append(cells[col] if col < len(cells) else (" ", {}))
            rows.append(row)
        return rows
    return compare_cell_rows(crop(upstream_text, upstream_plain, us), crop(blood_text, blood_plain, bs))

def warning_compare(out_dir):
    upstream_text = (out_dir / "upstream-warning.sgr.txt").read_text(errors="replace").splitlines()
    blood_text = (out_dir / "blood-warning.sgr.txt").read_text(errors="replace").splitlines()
    upstream_plain = (out_dir / "upstream-warning.sgr.plain.txt").read_text(errors="replace").splitlines()
    blood_plain = (out_dir / "blood-warning.sgr.plain.txt").read_text(errors="replace").splitlines()
    try:
        us = next(i for i, line in enumerate(upstream_plain) if "Required argument 'path' is missing." in line)
        bs = next(i for i, line in enumerate(blood_plain) if "Required argument 'path' is missing." in line)
    except StopIteration:
        return {"rows": 999, "cells": 999, "same_row": False, "details": [{"error": "warning row missing"}]}
    result = compare_cell_rows([parse_cells(upstream_text[us])], [parse_cells(blood_text[bs])])
    result["same_row"] = us == bs
    return result

def final_compare(out_dir):
    upstream_text = (out_dir / "upstream-final.sgr.txt").read_text(errors="replace").splitlines()
    blood_text = (out_dir / "blood-final.sgr.txt").read_text(errors="replace").splitlines()
    upstream_plain = (out_dir / "upstream-final.sgr.plain.txt").read_text(errors="replace").splitlines()
    blood_plain = (out_dir / "blood-final.sgr.plain.txt").read_text(errors="replace").splitlines()
    try:
        us = next(i for i, line in enumerate(upstream_plain) if "prompt-output:src/main.py" in line)
        bs = next(i for i, line in enumerate(blood_plain) if "prompt-output:src/main.py" in line)
    except StopIteration:
        return {"rows": 999, "cells": 999, "details": [{"error": "executed prompt row missing"}]}
    def rows(lines, start):
        out = []
        for raw in lines[max(0, start - 1):start + 4]:
            cells = blank_dynamic_placeholders(parse_cells(raw))
            out.append(cells)
        return out
    return compare_cell_rows(rows(upstream_text, us), rows(blood_text, bs))

def run_side(side, binary, fixture_root, out_dir, width=100, height=30):
    root = fixture_root / side
    project = root / "project"
    data = root / "data"
    project.mkdir(parents=True)
    data.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    (project / "mcp_server.py").write_text(MCP_SERVER)
    state = {"payloads": [], "errors": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return
        def do_POST(self):
            try:
                payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode())
                state["payloads"].append(payload)
                chunks = [
                    {"choices": [{"delta": {"role": "assistant", "content": "mcp-done"}}]},
                    {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
                ]
                body = "".join("data: " + json.dumps(item, separators=(",", ":")) + "\n\n" for item in chunks) + "data: [DONE]\n\n"
                encoded = body.encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
            except Exception as exc:
                state["errors"].append(str(exc))

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        "mcp": {"promptsrv": {"type": "stdio", "command": "python3", "args": ["mcp_server.py"], "timeout": 5}},
    }))
    session = f"crush-mcpprompt-{side}-{os.getpid()}"
    try:
        if side == "upstream":
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        runtime.tmux("new-session", "-d", "-s", session, "-x", str(width), "-y", str(height), shell + "; sleep 3600")
        time.sleep(3)
        runtime.tmux("send-keys", "-t", session, "/")
        system = ""
        deadline = time.time() + 4
        while time.time() < deadline:
            time.sleep(0.25)
            system = runtime.capture(session, out_dir / f"{side}-system.sgr.txt")
            if "◉ System" in system and "○ MCP" in system:
                break
        runtime.tmux("send-keys", "-t", session, "Tab")
        mcp = ""
        deadline = time.time() + 3
        while time.time() < deadline:
            time.sleep(0.25)
            mcp = runtime.capture(session, out_dir / f"{side}-mcp.sgr.txt")
            if "review" in mcp and "○ System" in mcp and "◉ MCP" in mcp:
                break
        log_path = project / "mcp-methods.log"
        pre_methods = []
        if log_path.exists():
            pre_methods = [json.loads(line) for line in log_path.read_text().splitlines() if line.strip()]
        runtime.tmux("send-keys", "-t", session, "Enter")
        arguments = ""
        deadline = time.time() + 4
        while time.time() < deadline:
            time.sleep(0.25)
            arguments = runtime.capture(session, out_dir / f"{side}-arguments.sgr.txt")
            if "Review code" in arguments and "> file to review" in arguments:
                break
        cursor_states = {"arguments": runtime.cursor_state(session)}
        runtime.tmux("send-keys", "-t", session, "Enter")
        time.sleep(0.45)
        warning = runtime.capture(session, out_dir / f"{side}-warning.sgr.txt")
        runtime.tmux("send-keys", "-t", session, "src/main.py")
        time.sleep(0.35)
        runtime.capture(session, out_dir / f"{side}-typed.sgr.txt")
        cursor_states["typed"] = runtime.cursor_state(session)
        runtime.tmux("send-keys", "-t", session, "Enter")
        deadline = time.time() + 8
        final = ""
        while time.time() < deadline:
            time.sleep(0.25)
            final = runtime.capture(session, out_dir / f"{side}-final.sgr.txt")
            if "mcp-done" in final:
                break
        time.sleep(0.4)
        final = runtime.capture(session, out_dir / f"{side}-final.sgr.txt")
        post_methods = []
        if log_path.exists():
            post_methods = [json.loads(line) for line in log_path.read_text().splitlines() if line.strip()]
        ordered_payloads = sorted(state["payloads"], key=lambda payload: (bool(payload.get("tools")), len(payload.get("messages", []))))
        normalized_payloads = [filewire.normalize_json(payload, project, data) for payload in ordered_payloads]
        return {
            "system_palette_visible": "Commands" in system and "System" in system and "MCP" in system,
            "mcp_palette_visible": "review" in mcp and "◉ MCP" in mcp,
            "completed": "mcp-done" in final,
            "warning_visible": "Required argument 'path' is missing." in warning,
            "payloads": normalized_payloads,
            "payload_kinds": [bool(payload.get("tools")) for payload in ordered_payloads],
            "pre_methods": pre_methods,
            "post_methods": post_methods,
            "errors": state["errors"],
            "cursor_states": cursor_states,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)

def prompt_wire_facts(result):
    methods = [entry.get("method") for entry in result["post_methods"]]
    pre_methods = [entry.get("method") for entry in result["pre_methods"]]
    get_entries = [entry for entry in result["post_methods"] if entry.get("method") == "prompts/get"]
    return {
        "listed_before_execution": "prompts/list" in pre_methods,
        "no_get_before_selection": "prompts/get" not in pre_methods,
        "get_after_selection": "prompts/get" in methods and methods.index("prompts/list") < methods.index("prompts/get"),
        "exactly_one_get_after_validation": len(get_entries) == 1,
        "get_prompt_name_exact": bool(get_entries) and (get_entries[-1].get("params") or {}).get("name") == "review",
        "get_arguments_exact": bool(get_entries) and ((get_entries[-1].get("params") or {}).get("arguments") or {}) == {"path": "src/main.py"},
    }

def main():
    upstream = str(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve())
    blood = str(pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-mcpargs").resolve())
    out_dir = pathlib.Path("docs/ux/mcp-prompt-arguments")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    fixture_root = pathlib.Path("/tmp/crush-mcp-prompt-fixture")
    shutil.rmtree(fixture_root, ignore_errors=True)
    fixture_root.mkdir()
    try:
        up = run_side("upstream", upstream, fixture_root, out_dir)
        bl = run_side("blood", blood, fixture_root, out_dir)
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
    system_cmp = cropped_dialog_compare(out_dir, "system")
    mcp_cmp = cropped_dialog_compare(out_dir, "mcp")
    arguments_cmp = cropped_dialog_compare(out_dir, "arguments", "Review code")
    warning_dialog_cmp = cropped_dialog_compare(out_dir, "warning", "Review code")
    warning_cmp = warning_compare(out_dir)
    typed_cmp = cropped_dialog_compare(out_dir, "typed", "Review code")
    final_cmp = final_compare(out_dir)
    up_wire = prompt_wire_facts(up)
    bl_wire = prompt_wire_facts(bl)
    comparisons = {
        "system_palette_visible_exact": up["system_palette_visible"] and bl["system_palette_visible"],
        "mcp_palette_visible_exact": up["mcp_palette_visible"] and bl["mcp_palette_visible"],
        "execution_completed_exact": up["completed"] and bl["completed"],
        "provider_wire_kinds_exact": up["payload_kinds"] == bl["payload_kinds"] == [False, True],
        "provider_wires_exact": up["payloads"] == bl["payloads"] and len(up["payloads"]) == 2,
        "arguments_canonical_cell_sgr_exact": arguments_cmp["rows"] == 0 and arguments_cmp["cells"] == 0,
        "warning_visible_exact": up["warning_visible"] and bl["warning_visible"],
        "warning_notice_canonical_cell_sgr_exact": warning_cmp["rows"] == 0 and warning_cmp["cells"] == 0 and warning_cmp["same_row"],
        "warning_dialog_canonical_cell_sgr_exact": warning_dialog_cmp["rows"] == 0 and warning_dialog_cmp["cells"] == 0,
        "typed_canonical_cell_sgr_exact": typed_cmp["rows"] == 0 and typed_cmp["cells"] == 0,
        "hardware_cursor_states_exact": up["cursor_states"] == bl["cursor_states"] and all(state.get("visible") for state in up["cursor_states"].values()),
        "upstream_prompt_wire_exact": all(up_wire.values()),
        "blood_prompt_wire_exact": all(bl_wire.values()),
        "system_canonical_cell_sgr_exact": system_cmp["rows"] == 0 and system_cmp["cells"] == 0,
        "mcp_canonical_cell_sgr_exact": mcp_cmp["rows"] == 0 and mcp_cmp["cells"] == 0,
        "final_canonical_cell_sgr_exact": final_cmp["rows"] == 0 and final_cmp["cells"] == 0,
        "no_server_errors": not up["errors"] and not bl["errors"],
    }
    report = {
        "date": "2026-12-31",
        "purpose": "Prove required-argument MCP prompt dialog collection and execution against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 100x30 with one synthetic stdio MCP prompt named review with one required path argument. The proof captures the System tab, the MCP tab after Tab, the initial arguments dialog, the required-missing warning after Enter with an empty value, the typed argument dialog, and the completed transcript after valid Enter. Cropped dialog rectangles and the executed user/assistant rows are compared as canonical terminal cells plus SGR state. MCP child logs prove prompts/list happens before selection and exactly one prompts/get happens only after validation succeeds. Provider wires are normalized only for machine-specific project/data paths and sorted by the independent title/main-request shape.",
        "scope_limitations": [
            "Only one static required-argument stdio prompt is proven; multiple arguments, optional arguments, scrolling/narrow sizing, unicode editing, pagination, list_changed refresh, HTTP transport, empty-prompt suppression, errors, persistent capability caching, and exact connection lifecycle remain open.",
            "Upstream keeps one persistent MCP child while the Blood port currently reconnects for the execution request; the required method ordering is proven, but connection reuse is not.",
        ],
        "upstream_sha256": runtime.hashlib.sha256(pathlib.Path(upstream).read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(pathlib.Path(blood).read_bytes()).hexdigest(),
        "upstream": up,
        "blood": bl,
        "upstream_prompt_wire": up_wire,
        "blood_prompt_wire": bl_wire,
        "system_canonical": system_cmp,
        "mcp_canonical": mcp_cmp,
        "arguments_canonical": arguments_cmp,
        "warning_notice_canonical": warning_cmp,
        "warning_dialog_canonical": warning_dialog_cmp,
        "typed_canonical": typed_cmp,
        "final_canonical": final_cmp,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-mcp-prompt-arguments-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1

if __name__ == "__main__":
    sys.exit(main())
