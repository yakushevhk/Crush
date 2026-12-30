#!/usr/bin/env python3
"""Paired wire proof for the upstream compaction prompt/message shape."""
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


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def normalize_payload(payload):
    value = json.loads(json.dumps(payload))
    for message in value.get("messages", []):
        content = message.get("content")
        if isinstance(content, str):
            message["content"] = re.sub(
                r"/tmp/compactwire-[^/\s]+/data-(?:upstream|blood)/compaction/[0-9A-Za-z-]+/[^\s]+\.txt",
                "<transcript-path>",
                content,
            )
    return value


def run_one(binary, side, project, root):
    data = root / f"data-{side}"
    data.mkdir()
    before = len(bp.BenchHandler.compaction_payloads)
    session, pid = bp.launch(binary, side, project, data, 120, 30, f"compactwire{side}", global_data=root / f"global-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.type_prompt(session, "streamsetup")
        bp.wait_text(session, "stream-token-setup", timeout=6)
        bp.wait_text(session, "synthetic-model", timeout=3)
        time.sleep(0.2)
        bp.send(session, "/")
        time.sleep(0.15)
        for _ in range(3):
            bp.send(session, "Down")
            time.sleep(0.03)
        bp.send(session, "Enter")
        time.sleep(0.25)
        bp.send(session, "slowcompact")
        bp.send(session, "Enter")
        found, elapsed, polls = bp.wait_text(session, "Session Summary", timeout=10)
        time.sleep(0.25)
        payloads = bp.BenchHandler.compaction_payloads[before:]
        stats = bp.proc_stats(pid) if pid else None
        return {
            "payload": payloads[-1] if payloads else {},
            "payload_count": len(payloads),
            "completed": found,
            "completion_elapsed": elapsed,
            "capture": bp.capture(session),
            "stats": stats,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_compaction_wire.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="compactwire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream = run_one(sys.argv[1], "upstream", project, root)
        blood = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()
    upstream_payload = normalize_payload(upstream["payload"])
    blood_payload = normalize_payload(blood["payload"])
    roles = [message.get("role") for message in blood_payload.get("messages", [])]
    final_user = blood_payload.get("messages", [{}])[-1].get("content", "") if blood_payload.get("messages") else ""
    structural = {
        "one_payload_each": upstream["payload_count"] == 1 and blood["payload_count"] == 1,
        "completed_both": upstream["completed"] and blood["completed"],
        "payloads_equal_after_path_normalization": upstream_payload == blood_payload,
        "roles_are_wire_messages": roles == ["system", "user", "assistant", "user"],
        "no_tools": "tools" not in blood_payload and not blood_payload.get("tools"),
        "stream_usage_options": blood_payload.get("stream") is True and blood_payload.get("stream_options") == {"include_usage": True},
        "unknown_context_budget": blood_payload.get("max_tokens") == 8192 and "Write at most 1638 words." in final_user,
        "instructions_exact": "<instructions>\nslowcompact\n</instructions>" in final_user,
        "upstream_system_prompt_exact": blood_payload.get("messages", [{}])[0].get("content", "").startswith("You are writing the checkpoint for a coding session. Every message above is about to be deleted."),
        "not_serialized_transcript_user_message": "<user>" not in final_user and "</assistant>" not in final_user,
        "no_child_processes": upstream["stats"] is not None and upstream["stats"].get("children") == 0 and blood["stats"] is not None and blood["stats"].get("children") == 0,
    }
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "structural": structural,
        "upstream_payload": upstream_payload,
        "blood_payload": blood_payload,
        "process_stats": {"upstream": upstream["stats"], "blood": blood["stats"]},
        "scope": "physical paired loopback wire proof at exact upstream SHA: deterministic streamsetup turn followed by direct Compact Session with slowcompact instructions. Compares the complete normalized chat-completion JSON payload upstream vs Blood. The only normalization is the machine/session-specific transcript sidecar path; JSON object key order is semantic and not significant. Validates exact summary system prompt, transcript messages as wire messages rather than serialized XML, final dynamic checkpoint prompt, instructions block, transcript-path guidance, max_tokens 8192/word note, stream include_usage option, absence of tools, one payload per side, completion, and child-process audit.",
        "known_gaps": [
            "tail cut planning/kept messages, previous checkpoint merge, durable memory appendix, todos, custom summary prompt override, system prompt prefix, non-unknown context budgets, provider type variants, structured multimodal/tool wire conversion, and cost accounting remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-compaction-wire-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "structural_failed": sorted(k for k, v in structural.items() if not v), "payloads_equal": upstream_payload == blood_payload}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
