#!/usr/bin/env python3
"""Paired physical proof for simple permission-dialog content scrolling."""
import json, pathlib, shutil, sys, time, multiprocessing as mp

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_runtime_block_wire as runtime

UPSTREAM_SHA = runtime.UPSTREAM_SHA
COMMAND = "\n".join(f"cat alpha{i:02d}_long_filename_padding_padding; cat beta{i:02d}_long_filename_padding_padding" for i in range(1, 19))
DESCRIPTION = "Simple scroll probe"


def tmux(*args):
    runtime.tmux(*args)


def raw(session, sequence):
    import subprocess
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def wheel(session, button, col=24, row=12):
    raw(session, f"\x1b[<{button};{col};{row}M")


def settle_capture(session, path, needle=None, delay=0.25):
    time.sleep(delay)
    return runtime.capture(session, path)


def one_case(args):
    side, binary, fixture_root, out_dir = args
    # Reuse the exact paired mock-provider/session launcher, then replace its
    # post-approval phase with dialog-only captures. The approval key is deny:
    # the probe is about the pending dialog, not command execution.
    import subprocess, threading, os
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    root = fixture_root / side
    project = root / "project"
    data = root / "data"
    project.mkdir(parents=True)
    data.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    state = {"requests": 0, "errors": [], "payloads": []}

    def chunks(payload):
        tool_results = {str(message.get("tool_call_id", "")) for message in payload.get("messages", []) if message.get("role") == "tool"}
        if payload.get("tools") and "simplecall_1" not in tool_results:
            return [
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "simplecall_1", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": COMMAND, "description": DESCRIPTION, "timeout": 120000})}}]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        return [
            {"choices": [{"delta": {"role": "assistant", "content": "simple-complete"}}]},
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

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }))
    session = f"crush-simplescroll-{side}-{os.getpid()}"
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
        initial = ""
        while time.time() < deadline:
            time.sleep(0.1)
            initial = runtime.capture(session, out_dir / f"{side}-initial.sgr.txt")
            if "Permission Required" in initial:
                break
        time.sleep(0.5)
        initial = runtime.capture(session, out_dir / f"{side}-initial.sgr.txt")
        wheel(session, 65)
        down1 = settle_capture(session, out_dir / f"{side}-down1.sgr.txt")
        wheel(session, 65)
        down2 = settle_capture(session, out_dir / f"{side}-down2.sgr.txt")
        wheel(session, 64)
        up1 = settle_capture(session, out_dir / f"{side}-up1.sgr.txt")
        tmux("send-keys", "-t", session, "J")
        keydown = settle_capture(session, out_dir / f"{side}-keydown.sgr.txt")
        return side, {
            "initial_visible": "Permission Required" in initial,
            "stages_visible": all("Permission Required" in text for text in (down1, down2, up1, keydown)),
            "provider_requests": state["requests"],
            "errors": state["errors"],
            "payloads": state["payloads"],
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)


def compare_stage(out_dir, stage):
    return runtime.permission_dialog_compare(out_dir, stage.replace("upstream-", "").replace("blood-", "")) if False else None


def simple_compare(out_dir, stage):
    # The runtime comparator names files <side>-<case>-prompt; adapt by using
    # temporary symlinks would be noisy, so implement the same exact rectangle
    # extraction here through its helper logic on copied names is unnecessary.
    # Instead temporarily call a local equivalent copied from runtime for the
    # direct stage filenames.
    from cell_sgr_compare import canonical_cell, parse_cells
    def load(side):
        raw_path = out_dir / f"{side}-{stage}.sgr.txt"
        plain_path = out_dir / f"{side}-{stage}.sgr.plain.txt"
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


def main():
    upstream = str(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve())
    blood = str(pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-simpleperm").resolve())
    out_dir = pathlib.Path("docs/ux/simple-permission-scroll")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    fixture_root = pathlib.Path("/tmp/crush-simple-permission-fixture")
    shutil.rmtree(fixture_root, ignore_errors=True)
    fixture_root.mkdir()
    try:
        specs = [("upstream", upstream, fixture_root, out_dir), ("blood", blood, fixture_root, out_dir)]
        # Parallel sessions make the wall time tolerable; fixture dirs are separate.
        with mp.Pool(2) as pool:
            results = dict(pool.map(one_case, specs))
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
    stages = {stage: simple_compare(out_dir, stage) for stage in ("initial", "down1", "down2", "up1", "keydown")}
    comparisons = {
        "initial_visible_exact": results["upstream"]["initial_visible"] and results["blood"]["initial_visible"],
        "stages_visible_exact": results["upstream"]["stages_visible"] and results["blood"]["stages_visible"],
        "provider_request_count_exact": results["upstream"]["provider_requests"] == results["blood"]["provider_requests"] and results["upstream"]["provider_requests"] > 0,
        "no_server_errors": not results["upstream"]["errors"] and not results["blood"]["errors"],
    }
    for stage, result in stages.items():
        comparisons[f"{stage}_cell_sgr_exact"] = result["rows"] == 0 and result["cells"] == 0
    report = {
        "date": "2026-12-30",
        "purpose": "Prove simple non-diff permission panel shrink-to-fit layout, scrollbar geometry, mouse wheel scrolling, and keyboard scrolling against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 110x30. The mock provider emits one bash request whose command has eighteen logical lines long enough to exercise word wrapping and scrollbar-driven narrower rewrapping. Captures compare the exact dialog rectangle as canonical cell+SGR state at initial, after one wheel-down (three rows), after a second wheel-down (six rows), after one wheel-up (back to three rows), and after keyboard J (one additional row). The dialog is left pending and the session is killed, so denial/execution behavior is outside this layout proof.",
        "upstream_sha256": runtime.hashlib.sha256(pathlib.Path(upstream).read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(pathlib.Path(blood).read_bytes()).hexdigest(),
        "command_line_count": len(COMMAND.splitlines()),
        "results": {side: {k: v for k, v in value.items() if k != "payloads"} for side, value in results.items()},
        "stages": stages,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-permission-simple-scroll-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
