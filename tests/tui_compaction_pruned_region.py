#!/usr/bin/env python3
"""Paired proof that compaction plans against the pruned view and preserves full sidecars."""
import hashlib
import json
import os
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
from compaction_prune_wire import COMMAND, make_project, run_cli
from tui_compaction_repeated import compact_once, normalize_payload
from tui_compaction_cut import launch_continue


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def seed(binary, project, data):
    prompts = [f"prunebig{i}" for i in range(5)]
    prompts.append("prunefill" + "f" * 5000)
    prompts.append("prunemid")
    for index, prompt in enumerate(prompts):
        result = run_cli(binary, project, data, prompt, index > 0)
        if result.returncode != 0:
            raise RuntimeError(f"seed {index} failed: {result.stderr[-500:]} / {result.stdout[-200:]}")


def wait_compaction_payload(index, timeout=10):
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        if len(bp.BenchHandler.compaction_payloads) >= index:
            return
        time.sleep(0.04)
    raise RuntimeError("compaction payload did not arrive")


def run_side(binary, side, project, root, payload_index):
    data = root / ("data-upstream" if side == "upstream" else "data-bloodxxx")
    data.mkdir()
    seed(binary, project, data)
    session, pid = launch_continue(binary, side, project, data, 120, 30, f"compactpruned{side}", global_data=root / f"global-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.wait_text(session, "synthetic-model", timeout=8)
        time.sleep(1.0)
        compact_once(session, "prunedcompact", payload_index)
        time.sleep(0.25)
        payload = bp.BenchHandler.compaction_payloads[payload_index - 1]
        stats = bp.proc_stats(pid) if pid else None
        return {"payload": payload, "capture": bp.capture(session), "stats": stats, "data": data}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def wire_text(payload):
    parts = []
    for message in payload.get("messages", []):
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            parts.extend(str(part.get("text", part.get("content", ""))) for part in content if isinstance(part, dict))
    return "\n".join(parts)




def normalize_region_payload(payload):
    def norm(value):
        if isinstance(value, dict):
            return {key: norm(item) for key, item in value.items()}
        if isinstance(value, list):
            return [norm(item) for item in value]
        if isinstance(value, str):
            return re.sub(r"/tmp/compactprune-[^/\s]+/data-(?:upstream|bloodxxx)/compaction/[^/\s]+/[^\s]+", "<transcript-path>", value)
        return value
    return norm(payload)

def transcript_files(data):
    return sorted((data / "compaction").glob("*/*.txt"))


def tool_result_states(payload):
    states = []
    for message in payload.get("messages", []):
        if message.get("role") != "tool":
            continue
        content = message.get("content")
        text = content if isinstance(content, str) else str(content)
        states.append("pruned" if text.startswith("[tool output pruned:") else "verbatim" if "x" * 100 in text else "other")
    return states


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_compaction_pruned_region.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="compactprune-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    bp.BenchHandler.chat_payloads = []
    bp.BenchHandler.compaction_payloads = []
    try:
        project = make_project(root, server.server_port)
        upstream = run_side(pathlib.Path(sys.argv[1]).resolve(), "upstream", project, root, 1)
        blood = run_side(pathlib.Path(sys.argv[2]).resolve(), "blood", project, root, 2)
    finally:
        server.shutdown()
        server.server_close()
    up = normalize_region_payload(upstream["payload"])
    blood_payload = normalize_region_payload(blood["payload"])
    up_text = wire_text(up)
    blood_text = wire_text(blood_payload)
    up_transcripts = transcript_files(upstream["data"])
    blood_transcripts = transcript_files(blood["data"])
    up_transcript = up_transcripts[-1].read_text() if up_transcripts else ""
    blood_transcript = blood_transcripts[-1].read_text() if blood_transcripts else ""
    blood_pruned_count = blood_text.count("[tool output pruned: bash;")
    up_pruned_count = up_text.count("[tool output pruned: bash;")
    structural = {
        "compaction_payloads_equal_after_path_normalization": up == blood_payload,
        "upstream_uses_pruned_view": up_pruned_count > 0,
        "blood_uses_pruned_view": blood_pruned_count > 0,
        "same_pruned_result_count": up_pruned_count == blood_pruned_count,
        "verbatim_large_outputs_follow_pruned_prefix": tool_result_states(blood_payload) == ["pruned", "pruned", "pruned", "verbatim", "verbatim"] and tool_result_states(up) == tool_result_states(blood_payload),
        "instructions_exact": "<instructions>\nprunedcompact\n</instructions>" in str((blood_payload.get("messages") or [{}])[-1].get("content", "")),
        "blood_sidecar_written": bool(blood_transcripts),
        "upstream_sidecar_written": bool(up_transcripts),
        "blood_sidecar_preserves_full_output": "x" * 100 in blood_transcript,
        "upstream_sidecar_preserves_full_output": "x" * 100 in up_transcript,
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
        "upstream_payload": up,
        "blood_payload": blood_payload,
        "pruned_result_counts": {"upstream": up_pruned_count, "blood": blood_pruned_count},
        "sidecar_files": {"upstream": [str(p) for p in up_transcripts], "blood": [str(p) for p in blood_transcripts]},
        "process_stats": {"upstream": upstream["stats"], "blood": blood["stats"]},
        "scope": "physical paired loopback proof at exact upstream SHA: real CLI-seeded session with five large bash outputs and enough transcript to exceed the synthetic 10k window, then fullscreen direct compaction. Compares the complete normalized compaction chat-completion JSON upstream vs Blood, verifies the model region uses the same pruned skeleton view on both sides, and verifies the pre-compaction transcript sidecar still preserves full unpruned output. The only normalization is machine/session-specific transcript sidecar paths.",
        "known_gaps": [
            "nonzero measured overhead variants, memory/todos/system-prefix/provider variants, exact sidecar permissions/retention format, binary/error pruning dimensions, and full cost accounting remain open",
            "whole regular-agent request equality remains false outside compaction because the ordinary coder system prompt/tool catalog is not upstream-identical",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-compaction-pruned-region-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "structural_failed": sorted(k for k, v in structural.items() if not v), "payloads_equal": up == blood_payload, "pruned_counts": [up_pruned_count, blood_pruned_count]}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
