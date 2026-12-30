#!/usr/bin/env python3
"""Paired physical wire proof for representative tool-error continuations."""
import hashlib
import json
import pathlib
import shutil
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import coder_file_tool_wire as filewire


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: coder_tool_error_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-toolerr-wire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), filewire.FileToolHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cases = [
        {
            "name": "bash_nonzero",
            "yolo": True,
            "chain": [("bash", {"command": "printf out; printf err >&2; exit 7", "description": "emit output then fail"})],
        },
        {
            "name": "view_missing",
            "yolo": False,
            "chain": [("view", {"file_path": "missing.txt"})],
        },
        {
            "name": "edit_without_read",
            "yolo": True,
            "chain": [("edit", {"file_path": "a.txt", "old_string": "beta", "new_string": "BETA"})],
        },
        {
            "name": "write_same_content",
            "yolo": True,
            "chain": [
                ("write", {"file_path": "same.txt", "content": "same\n"}),
                ("write", {"file_path": "same.txt", "content": "same\n"}),
            ],
        },
        {
            "name": "glob_no_match",
            "yolo": False,
            "chain": [("glob", {"pattern": "*.missing"})],
        },
    ]
    results = {}
    try:
        for case in cases:
            filewire.FileToolHandler.chat_payloads = []
            filewire.FileToolHandler.tool_chain = case["chain"]
            case_root = root / case["name"]
            up_proc, up_payloads, up_project, up_data = filewire.run_side(upstream_bin, case_root / "up", server.server_port, "", {}, case["yolo"])
            blood_proc, blood_payloads, blood_project, blood_data = filewire.run_side(blood_bin, case_root / "bl", server.server_port, "", {}, case["yolo"])
            up_norm = [filewire.normalize_json(payload, up_project, up_data) for payload in up_payloads]
            blood_norm = [filewire.normalize_json(payload, blood_project, blood_data) for payload in blood_payloads]
            result = {
                "returncodes_equal_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
                "payload_count_exact": len(up_payloads) == len(case["chain"]) + 1 and len(blood_payloads) == len(up_payloads),
                "all_requests_exact": up_norm == blood_norm,
            }
            tool_messages_up = []
            tool_messages_blood = []
            for payload in up_norm[1:]:
                tool_messages_up.extend(message for message in payload.get("messages", []) if message.get("role") == "tool")
            for payload in blood_norm[1:]:
                tool_messages_blood.extend(message for message in payload.get("messages", []) if message.get("role") == "tool")
            result["tool_results_exact"] = tool_messages_up == tool_messages_blood
            result["upstream_tool_results"] = tool_messages_up
            result["blood_tool_results"] = tool_messages_blood
            result["upstream_requests"] = up_norm
            result["blood_requests"] = blood_norm
            result["passed"] = all(value for key, value in result.items() if isinstance(value, bool))
            results[case["name"]] = result
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)

    structural = {f"{name}.{key}": value for name, result in results.items() for key, value in result.items() if isinstance(value, bool)}
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": upstream_bin,
        "upstream_sha256": sha256(upstream_bin),
        "blood_binary": blood_bin,
        "blood_sha256": sha256(blood_bin),
        "cases": results,
        "structural": structural,
        "scope": "physical paired loopback proof at exact upstream SHA for representative failing/no-result tool continuations. Compares complete decoded request sequences after normalizing only machine-specific project/data paths. Bash uses --yolo so permission UI is outside this measurement.",
        "known_gaps": [
            "this covers one nonzero bash shape and selected deterministic file-tool errors; shell syntax/timeout/signal/background errors, permission denials, malformed arguments, parallel calls, streaming cards, restored sessions, full file diagnostics, images/binary/redaction/LSP diagnostics remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-tool-error-wire-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in results.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
