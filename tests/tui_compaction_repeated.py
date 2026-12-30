#!/usr/bin/env python3
"""Paired physical proof for repeated compaction previous-checkpoint merging."""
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
                r"/tmp/compactrepeated-[^/\s]+/data-(?:upstream|blood)/compaction/[0-9A-Za-z-]+/[^\s]+\.txt",
                "<transcript-path>",
                content,
            )
    return value


def wait_payload_count(index, timeout=10):
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        if len(bp.BenchHandler.compaction_payloads) >= index:
            return True
        time.sleep(0.05)
    return False


def compact_once(session, instructions, payload_index):
    bp.send(session, "/")
    time.sleep(0.15)
    bp.send(session, "compact")
    time.sleep(0.2)
    bp.send(session, "Down")
    time.sleep(0.05)
    bp.send(session, "Enter")
    deadline = time.perf_counter() + 5
    while time.perf_counter() < deadline:
        capture = bp.capture(session)
        if "Compact Session" in capture and "Instructions" in capture:
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("direct compaction instructions dialog did not open")
    bp.send(session, instructions)
    bp.send(session, "Enter")
    if not wait_payload_count(payload_index, timeout=10):
        raise RuntimeError(f"compaction payload {payload_index} did not arrive")
    deadline = time.perf_counter() + 5
    while time.perf_counter() < deadline:
        if "Session Summary" in bp.capture(session):
            return
        time.sleep(0.05)
    raise RuntimeError("compaction summary card did not render")


def run_one(binary, side, project, root):
    data = root / f"data-{side}"
    data.mkdir()
    before = len(bp.BenchHandler.compaction_payloads)
    session, pid = bp.launch(binary, side, project, data, 120, 30, f"compactrepeat{side}", global_data=root / f"global-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.type_prompt(session, "streamsetup")
        bp.wait_text(session, "stream-token-setup", timeout=6)
        bp.wait_text(session, "synthetic-model", timeout=3)
        time.sleep(0.2)
        compact_once(session, "firstcompact", before + 1)
        time.sleep(0.25)
        bp.type_prompt(session, "aftercompact")
        bp.wait_text(session, "bench-response-aftercompact", timeout=6)
        bp.wait_text(session, "synthetic-model", timeout=3)
        time.sleep(0.25)
        compact_once(session, "secondcompact", before + 2)
        time.sleep(0.25)
        payloads = bp.BenchHandler.compaction_payloads[before:before + 2]
        stats = bp.proc_stats(pid) if pid else None
        return {
            "payloads": payloads,
            "payload_count": len(payloads),
            "capture": bp.capture(session),
            "stats": stats,
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def final_user_text(payload):
    messages = payload.get("messages", [])
    return str(messages[-1].get("content", "")) if messages else ""


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_compaction_repeated.py UPSTREAM_BIN BLOOD_BIN")
    bp.BenchHandler.compaction_payloads = []
    root = pathlib.Path(tempfile.mkdtemp(prefix="compactrepeated-"))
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
    up_first = normalize_payload(upstream["payloads"][0])
    blood_first = normalize_payload(blood["payloads"][0])
    up_second = normalize_payload(upstream["payloads"][1])
    blood_second = normalize_payload(blood["payloads"][1])
    blood_second_text = final_user_text(blood_second)
    upstream_second_text = final_user_text(up_second)
    blood_second_wire_text = "\n".join(str(message.get("content", "")) for message in blood_second.get("messages", [])[1:-1])
    structural = {
        "two_payloads_each": upstream["payload_count"] == 2 and blood["payload_count"] == 2,
        "first_payloads_equal_after_path_normalization": up_first == blood_first,
        "second_payloads_equal_after_path_normalization": up_second == blood_second,
        "first_has_no_previous_checkpoint": "<previous_checkpoint>" not in final_user_text(blood_first),
        "second_has_previous_checkpoint": "<previous_checkpoint>" in blood_second_text and "compact-token" in blood_second_text,
        "previous_checkpoint_footer_stripped": "<compaction_info" not in blood_second_text.split("<previous_checkpoint>", 1)[1].split("</previous_checkpoint>", 1)[0] if "<previous_checkpoint>" in blood_second_text and "</previous_checkpoint>" in blood_second_text else False,
        "upstream_same_previous_checkpoint_shape": "<previous_checkpoint>" in upstream_second_text and "compact-token" in upstream_second_text,
        "old_region_not_resummarized": "streamsetup" not in blood_second_wire_text and "stream-token-setup" not in blood_second_wire_text,
        "post_checkpoint_turn_is_summarized": "aftercompact" in blood_second_wire_text and "bench-response-aftercompact" in blood_second_wire_text,
        "second_instructions_exact": "<instructions>\nsecondcompact\n</instructions>" in blood_second_text,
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
        "upstream_first_payload": up_first,
        "blood_first_payload": blood_first,
        "upstream_second_payload": up_second,
        "blood_second_payload": blood_second,
        "process_stats": {"upstream": upstream["stats"], "blood": blood["stats"]},
        "scope": "physical paired loopback proof at exact upstream SHA: one streamsetup turn, direct compaction, one post-compaction turn, then a second direct compaction in the same fullscreen session. Compares complete normalized first and second compaction chat-completion JSON upstream vs Blood. The only normalization is the machine/session-specific transcript sidecar path. Validates previous_checkpoint inclusion, stripped compaction_info footer, exclusion of the already replaced first region, inclusion of the post-checkpoint turn, exact second instructions, completion, and child-process audit.",
        "known_gaps": [
            "durable memory appendix, todos, custom summary prompt override, system prompt prefix, pruning, region limits, provider variants, and cost accounting remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-compaction-repeated-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "structural_failed": sorted(k for k, v in structural.items() if not v), "first_equal": up_first == blood_first, "second_equal": up_second == blood_second}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
