#!/usr/bin/env python3
"""Paired upstream/Blood permission-dialog terminal cell+SGR capture harness."""
import difflib
from cell_sgr_compare import compare_sgr_lines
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
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base
from visual_parity import tmux, capture, sha


class PermissionHandler(base.BaseHTTPRequestHandler):
    request_count = 0
    agent_count = 0

    def log_message(self, *args):
        pass

    def do_POST(self):
        type(self).request_count += 1
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        if payload.get("tools"):
            type(self).agent_count += 1
            count = type(self).agent_count
        else:
            count = 0
        chunks = [base.sse_chunk({"role": "assistant"})]
        if count == 1:
            args = json.dumps({"description": "synthetic permission probe", "command": "printf permission-hit"})
            first = {"id": "call_permission", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
            chunks.append(base.sse_chunk({"tool_calls": [first]}))
            for at in range(0, len(args), 11):
                piece = {"index": 0, "function": {"arguments": args[at:at + 11]}}
                chunks.append(base.sse_chunk({"tool_calls": [piece]}))
            finish = "tool_calls"
        else:
            chunks.append(base.sse_chunk({"content": "permission-workflow-complete"}))
            finish = "stop"
        chunks.append(base.sse_chunk({}, finish))
        chunks.append(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
        chunks.append("data: [DONE]\n\n")
        body = "".join(chunks).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_side(side, binary, project, root, out_dir, width, height):
    state = {"requests": 0, "agent": 0}
    class Handler(base.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            state["requests"] += 1
            length = int(self.headers.get("content-length", "0"))
            payload = json.loads(self.rfile.read(length))
            if payload.get("tools"):
                state["agent"] += 1
                count = state["agent"]
            else:
                count = 0
            chunks = [base.sse_chunk({"role": "assistant"})]
            if count == 1:
                args = json.dumps({"description": "synthetic permission probe", "command": "printf permission-hit"})
                first = {"id": "call_permission", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
                chunks.append(base.sse_chunk({"tool_calls": [first]}))
                for at in range(0, len(args), 11):
                    piece = {"index": 0, "function": {"arguments": args[at:at + 11]}}
                    chunks.append(base.sse_chunk({"tool_calls": [piece]}))
                finish = "tool_calls"
            else:
                chunks.append(base.sse_chunk({"content": "synthetic-title" if count == 0 else "permission-workflow-complete"}))
                finish = "stop"
            chunks.append(base.sse_chunk({}, finish))
            chunks.append(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
            chunks.append("data: [DONE]\n\n")
            body = "".join(chunks).encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    session = f"crush-perm-{side}-{os.getpid()}"
    try:
        data = root / side / "data"
        shutil.rmtree(data, ignore_errors=True)
        data.mkdir(parents=True)
        (project / "crush.json").write_text(json.dumps({
            "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
            "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        }))
        if side == "upstream":
            command = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'"
        else:
            child = " CRUSH_TUI_CHILD=1" if os.environ.get("BLOOD_CHILD") == "1" else ""
            command = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1{child} '{binary}' --cwd '{project}' --data-dir '{data}' --normal interactive"
        tmux("new-session", "-d", "-s", session, "-x", width, "-y", height, command + "; printf '\\n[exit]\\n'; sleep 3600")
        time.sleep(2.0)
        tmux("send-keys", "-t", session, "hello")
        tmux("send-keys", "-t", session, "Enter")
        time.sleep(2.5)
        permission_path = out_dir / f"{side}-permission-{width}x{height}.sgr.txt"
        permission = capture(session, permission_path)
        tmux("send-keys", "-t", session, "Right")
        time.sleep(0.25)
        right_path = out_dir / f"{side}-permission-right-{width}x{height}.sgr.txt"
        right = capture(session, right_path)
        tmux("send-keys", "-t", session, "Right")
        time.sleep(0.25)
        deny_path = out_dir / f"{side}-permission-deny-selected-{width}x{height}.sgr.txt"
        deny_selected = capture(session, deny_path)
        tmux("send-keys", "-t", session, "Left")
        time.sleep(0.25)
        session_path = out_dir / f"{side}-permission-session-selected-{width}x{height}.sgr.txt"
        session_selected = capture(session, session_path)
        tmux("send-keys", "-t", session, "Enter")
        time.sleep(4.0)
        final_path = out_dir / f"{side}-final-{width}x{height}.sgr.txt"
        final = capture(session, final_path)
        return {"permission": permission, "right": right, "deny_selected": deny_selected, "session_selected": session_selected, "final": final, "state": dict(state)}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server.shutdown(); server.server_close(); thread.join(3)




def final_turn_duration_seconds(text):
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", text)
    match = re.search(r" in ((?:(\d+)h)?(?:(\d+)m)?(\d+)s) •", text)
    if not match:
        return None
    hours = int(match.group(2) or 0)
    minutes = int(match.group(3) or 0)
    seconds = int(match.group(4))
    return hours * 3600 + minutes * 60 + seconds

def normalize_dynamic_placeholders(text):
    for value in ("Working!", "Working...", "Brrrrr...", "Prrrrrrrr...", "Processing...", "Thinking..."):
        text = text.replace("> " + value, "> <working>")
    for value in ("Ready!", "Ready...", "Ready?", "Ready for instructions"):
        text = text.replace("> " + value, "> <ready>")
    return text


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-dev").resolve()
    out_dir = pathlib.Path(sys.argv[3] if len(sys.argv) > 3 else "docs/visual-permission-parity").resolve()
    width = int(os.environ.get("PARITY_WIDTH", "120"))
    height = int(os.environ.get("PARITY_HEIGHT", "30"))
    out_dir.mkdir(parents=True, exist_ok=True)
    root = pathlib.Path("/tmp/crush-visual-permission-fixture")
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    try:
        project = root / "project"
        project.mkdir(parents=True)
        (project / "AGENTS.md").write_text("# Synthetic fixture\n\nDeterministic permission visual parity fixture.\n")
        upstream_run = run_side("upstream", upstream, project, root, out_dir, width, height)
        blood_run = run_side("blood", blood, project, root, out_dir, width, height)
        artifacts = {
            "upstream_permission": upstream_run["permission"], "blood_permission": blood_run["permission"],
            "upstream_right": upstream_run["right"], "blood_right": blood_run["right"],
            "upstream_deny_selected": upstream_run["deny_selected"], "blood_deny_selected": blood_run["deny_selected"],
            "upstream_session_selected": upstream_run["session_selected"], "blood_session_selected": blood_run["session_selected"],
            "upstream_final": upstream_run["final"], "blood_final": blood_run["final"],
        }
        permission_diff = list(difflib.unified_diff(artifacts["upstream_permission"].splitlines(), artifacts["blood_permission"].splitlines(), fromfile="upstream", tofile="blood", lineterm=""))
        final_diff = list(difflib.unified_diff(artifacts["upstream_final"].splitlines(), artifacts["blood_final"].splitlines(), fromfile="upstream", tofile="blood", lineterm=""))
        (out_dir / f"permission-diff-{width}x{height}.txt").write_text("\n".join(permission_diff) + ("\n" if permission_diff else ""))
        (out_dir / f"final-diff-{width}x{height}.txt").write_text("\n".join(final_diff) + ("\n" if final_diff else ""))
        upstream_permission_cmp = normalize_dynamic_placeholders(artifacts["upstream_permission"])
        blood_permission_cmp = normalize_dynamic_placeholders(artifacts["blood_permission"])
        upstream_final_cmp = normalize_dynamic_placeholders(artifacts["upstream_final"])
        blood_final_cmp = normalize_dynamic_placeholders(artifacts["blood_final"])
        selection_comparisons = {}
        selection_pass = True
        for key in ("right", "deny_selected", "session_selected"):
            upstream_cmp = normalize_dynamic_placeholders(artifacts[f"upstream_{key}"])
            blood_cmp = normalize_dynamic_placeholders(artifacts[f"blood_{key}"])
            canonical = compare_sgr_lines(upstream_cmp.splitlines(), blood_cmp.splitlines(), canonical=True, normalize_placeholders=True)
            selection_comparisons[key] = canonical
            selection_pass = selection_pass and canonical["rows"] == 0 and canonical["cells"] == 0
        raw_prompt = compare_sgr_lines(upstream_permission_cmp.splitlines(), blood_permission_cmp.splitlines(), canonical=False)
        canonical_prompt = compare_sgr_lines(upstream_permission_cmp.splitlines(), blood_permission_cmp.splitlines(), canonical=True, normalize_placeholders=True)
        raw_final = compare_sgr_lines(upstream_final_cmp.splitlines(), blood_final_cmp.splitlines(), canonical=False)
        canonical_final = compare_sgr_lines(upstream_final_cmp.splitlines(), blood_final_cmp.splitlines(), canonical=True, normalize_placeholders=True)
        upstream_turn_duration = final_turn_duration_seconds(artifacts["upstream_final"])
        blood_turn_duration = final_turn_duration_seconds(artifacts["blood_final"])
        duration_delta = None if upstream_turn_duration is None or blood_turn_duration is None else abs(upstream_turn_duration - blood_turn_duration)
        report = {
            "suite": "visual_permission_parity_cell_sgr",
            "width": width,
            "height": height,
            "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
            "blood_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
            "upstream_provider_requests": upstream_run["state"]["requests"],
            "blood_provider_requests": blood_run["state"]["requests"],
            "upstream_agent_requests": upstream_run["state"]["agent"],
            "blood_agent_requests": blood_run["state"]["agent"],
            "upstream_final_turn_duration_seconds": upstream_turn_duration,
            "blood_final_turn_duration_seconds": blood_turn_duration,
            "final_turn_duration_delta_seconds": duration_delta,
            "permission_raw_mismatch_rows": raw_prompt["rows"],
            "permission_raw_mismatch_cells": raw_prompt["cells"],
            "permission_canonical_mismatch_rows": canonical_prompt["rows"],
            "permission_canonical_mismatch_cells": canonical_prompt["cells"],
            "permission_canonical_details": canonical_prompt["details"],
            "final_raw_mismatch_rows": raw_final["rows"],
            "final_raw_mismatch_cells": raw_final["cells"],
            "final_canonical_mismatch_rows": canonical_final["rows"],
            "final_canonical_mismatch_cells": canonical_final["cells"],
            "final_canonical_details": canonical_final["details"],
            "selection_states": {
                key: {
                    "canonical_mismatch_rows": value["rows"],
                    "canonical_mismatch_cells": value["cells"],
                    "details": value["details"],
                }
                for key, value in selection_comparisons.items()
            },
            "passed": (
                selection_pass and
                canonical_prompt["rows"] == 0 and canonical_prompt["cells"] == 0
                and canonical_final["rows"] == 0 and canonical_final["cells"] == 0
                and upstream_run["state"]["agent"] == blood_run["state"]["agent"] == 2
                and upstream_run["state"]["requests"] == blood_run["state"]["requests"] == 3
                and upstream_turn_duration is not None and blood_turn_duration is not None
                and upstream_turn_duration >= 2 and blood_turn_duration >= 2 and duration_delta <= 1
            ),
            "scope": "paired deterministic permission workflow capture including Right/Left selection states and Enter confirmation of the selected session approval; PASS means visually significant cell+SGR grids and provider interaction counts match; random ready/working placeholder variants and elapsed-second digits are normalized in the cell comparator because upstream and Blood run sequentially and can cross a one-second boundary; the extracted final wall-clock turn durations are still required to be at least two seconds and within one second of each other; visually irrelevant foreground/bold/italic pen state on blank cells is excluded by the canonical comparator",
        }
        (out_dir / f"visual-permission-parity-{width}x{height}.json").write_text(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
