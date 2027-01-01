#!/usr/bin/env python3
"""Paired physical proof for precise SQL tool execution timestamps."""
import hashlib
import json
import pathlib
import sqlite3
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import coder_file_tool_wire as ft
from session_sqlite_parity import message_rows, normalize_parts


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def rows(db):
    con = sqlite3.connect(db)
    try:
        return con.execute("select role,parts,created_at,finished_at from messages order by rowid").fetchall()
    finally:
        con.close()


def tool_times(db):
    call = None
    result = None
    for role, raw, created_at, finished_at in rows(db):
        for part in json.loads(raw):
            data = part.get("data", {})
            if part.get("type") == "tool_call" and data.get("name") == "bash":
                call = dict(data)
                call["message_created_at"] = created_at
                call["message_finished_at"] = finished_at
            if part.get("type") == "tool_result" and data.get("name") == "bash":
                result = dict(data)
                result["message_created_at"] = created_at
    return call, result


def normalize_timing_metadata(value):
    if isinstance(value, dict):
        return {key: ("<TIME_MS>" if key in {"start_time", "end_time"} and isinstance(item, (int, float)) else normalize_timing_metadata(item)) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_timing_metadata(item) for item in value]
    return value


def normalize_parts_for_timing(raw, project):
    parts = normalize_parts(raw, project)
    for part in parts:
        data = part.get("data", {})
        metadata = data.get("metadata")
        if isinstance(metadata, dict):
            data["metadata"] = normalize_timing_metadata(metadata)
    return parts


def run_case(binary, root, port):
    ft.FileToolHandler.chat_payloads = []
    ft.FileToolHandler.tool_name = "bash"
    ft.FileToolHandler.tool_args = {"command": "sleep 3", "description": "Sleep for timing"}
    ft.FileToolHandler.tool_chain = []
    return ft.run_side(binary, root, port, "bash", ft.FileToolHandler.tool_args, True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: session_sqlite_tool_timing.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-session-tool-timing-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), ft.FileToolHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        up_proc, up_payloads, up_project, up_data = run_case(upstream_bin, root / "up", server.server_port)
        blood_proc, blood_payloads, blood_project, blood_data = run_case(blood_bin, root / "bl", server.server_port)
    finally:
        server.shutdown()
        server.server_close()

    up_call, up_result = tool_times(up_data / "crush.db")
    blood_call, blood_result = tool_times(blood_data / "crush.db")
    up_delta = (up_result or {}).get("finished_at_ms", 0) - (up_call or {}).get("started_at_ms", 0)
    blood_delta = (blood_result or {}).get("finished_at_ms", 0) - (blood_call or {}).get("started_at_ms", 0)

    up_parts = [normalize_parts_for_timing(raw, up_project) for _role, raw, _created, _finished in rows(up_data / "crush.db")]
    blood_parts = [normalize_parts_for_timing(raw, blood_project) for _role, raw, _created, _finished in rows(blood_data / "crush.db")]

    comparisons = {
        "returncodes_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
        "stdout_exact": up_proc.stdout == blood_proc.stdout,
        "stderr_empty_exact": up_proc.stderr == blood_proc.stderr == "",
        "two_provider_payloads_each": len(up_payloads) == len(blood_payloads) == 2,
        "provider_payloads_exact_after_path_normalization": [
            json.loads(json.dumps(payload).replace(str(up_project), "<PROJECT>")) for payload in up_payloads
        ] == [
            json.loads(json.dumps(payload).replace(str(blood_project), "<PROJECT>")) for payload in blood_payloads
        ],
        "bash_tool_call_present_each": up_call is not None and blood_call is not None,
        "bash_tool_result_present_each": up_result is not None and blood_result is not None,
        "started_at_ms_present_each": bool((up_call or {}).get("started_at_ms")) and bool((blood_call or {}).get("started_at_ms")),
        "finished_at_ms_present_each": bool((up_result or {}).get("finished_at_ms")) and bool((blood_result or {}).get("finished_at_ms")),
        "upstream_execution_delta_matches_sleep": 2600 <= up_delta <= 4800,
        "blood_execution_delta_matches_sleep": 2600 <= blood_delta <= 4800,
        "execution_delta_ordering_exact": up_delta > 0 and blood_delta > 0,
        "bash_metadata_start_end_present_each": bool(json.loads((up_result or {}).get("metadata", "{}")).get("start_time")) and bool(json.loads((blood_result or {}).get("metadata", "{}")).get("start_time")) and bool(json.loads((up_result or {}).get("metadata", "{}")).get("end_time")) and bool(json.loads((blood_result or {}).get("metadata", "{}")).get("end_time")),
        "structured_parts_exact_after_documented_time_path_normalization": up_parts == blood_parts,
    }
    artifact = {
        "passed": all(comparisons.values()),
        "upstream_revision": "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9",
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "comparisons": comparisons,
        "timing": {
            "upstream_delta_ms": up_delta,
            "blood_delta_ms": blood_delta,
            "upstream_tool_call": up_call,
            "blood_tool_call": blood_call,
            "upstream_tool_result": up_result,
            "blood_tool_result": blood_result,
        },
        "structured_parts": {"upstream": up_parts, "blood": blood_parts},
        "scope": "physical paired loopback proof that one synchronous bash sleep tool stores precise execution-start and finish milliseconds in upstream SQL structured parts. Exact wall-clock values are normalized because the two processes run independently; ordering, presence, sleep-duration class, provider payloads, metadata shape, and normalized structured parts are strict.",
        "known_gaps": [
            "this proves final persisted rows after process completion; mid-run concurrent SQL mutation timing, crash repair, parallel-call start ordering, and non-bash tool renderer breadth remain open",
        ],
    }
    out = pathlib.Path("docs/ux/session-sqlite-tool-timing-proof-2027-01-01.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": artifact["passed"], "failed": sorted(k for k, v in comparisons.items() if not v), "upstream_delta_ms": up_delta, "blood_delta_ms": blood_delta}))
    return 0 if artifact["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
