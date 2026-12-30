#!/usr/bin/env python3
"""Paired physical proof for non-interactive permission-mode continuations."""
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
        raise SystemExit("usage: coder_permission_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-permission-wire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), filewire.FileToolHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cases = [
        {
            "name": "normal_bash_mutation_autoapproved",
            "yolo": False,
            "chain": [("bash", {"command": "touch x", "description": "create marker"})],
            "expect_file": ("x", ""),
        },
        {
            "name": "normal_write_autoapproved",
            "yolo": False,
            "chain": [("write", {"file_path": "new.txt", "content": "new\n"})],
            "expect_file": ("new.txt", "new\n"),
        },
        {
            "name": "yolo_config_unblocked_curl_executes",
            "yolo": True,
            "permissions": {"allowed_commands": ["curl"]},
            "chain": [("bash", {"command": "curl -sS http://127.0.0.1:{port}/", "description": "loopback network command"})],
            "expect_file": None,
        },
        {
            "name": "yolo_config_blocked_example_blocked",
            "yolo": True,
            "permissions": {"blocked_commands": ["example-danger"]},
            "chain": [("bash", {"command": "example-danger x", "description": "configured dangerous command"})],
            "expect_file": None,
        },
        {
            "name": "yolo_dangerous_curl_blocked",
            "yolo": True,
            "chain": [("bash", {"command": "curl example.com", "description": "network command"})],
            "expect_file": None,
        },
        {
            "name": "yolo_multiple_dangerous_blocked",
            "yolo": True,
            "chain": [("bash", {"command": "curl x; wget y", "description": "multiple network commands"})],
            "expect_file": None,
        },
        {
            "name": "yolo_npm_global_install_blocked",
            "yolo": True,
            "chain": [("bash", {"command": "npm install -g x", "description": "global package install"})],
            "expect_file": None,
        },
        {
            "name": "yolo_opaque_nice_blocked",
            "yolo": True,
            "chain": [("bash", {"command": "nice -5 ls", "description": "opaque wrapper"})],
            "expect_file": None,
        },
        {
            "name": "yolo_path_env_blocked",
            "yolo": True,
            "chain": [("bash", {"command": "/usr/bin/env git status", "description": "path wrapper"})],
            "expect_file": None,
        },
        {
            "name": "yolo_path_wrapper_named_curl_blocked",
            "yolo": True,
            "chain": [("bash", {"command": "/usr/bin/nice curl x", "description": "path wrapper around network command"})],
            "expect_file": None,
        },
        {
            "name": "yolo_substitution_curl_blocked",
            "yolo": True,
            "chain": [("bash", {"command": "echo \"$(curl --version)\"", "description": "network command in substitution"})],
            "expect_file": None,
        },
        {
            "name": "yolo_env_cleared_blocked",
            "yolo": True,
            "chain": [("bash", {"command": "env -i git status", "description": "environment-clearing wrapper"})],
            "expect_file": None,
        },
    ]
    results = {}
    try:
        for case in cases:
            filewire.FileToolHandler.tool_chain = case["chain"]
            case_root = root / case["name"]
            sides = {}
            for binary, side in ((upstream_bin, "up"), (blood_bin, "bl")):
                filewire.FileToolHandler.chat_payloads = []
                proc, payloads, project, data = filewire.run_side(binary, case_root / side, server.server_port, "", {}, case["yolo"], case.get("permissions"))
                normalized = [filewire.normalize_json(payload, project, data) for payload in payloads]
                file_exact = True
                if case["expect_file"]:
                    rel, expected = case["expect_file"]
                    file_exact = (project / rel).exists() and (project / rel).read_text() == expected
                sides[side] = {"proc": proc, "payloads": normalized, "file_exact": file_exact}
            up, blood = sides["up"], sides["bl"]
            result = {
                "returncodes_equal_zero": up["proc"].returncode == 0 and blood["proc"].returncode == 0,
                "payload_count_exact": len(up["payloads"]) == len(case["chain"]) + 1 and len(blood["payloads"]) == len(up["payloads"]),
                "all_requests_exact": up["payloads"] == blood["payloads"],
                "filesystem_effect_exact": up["file_exact"] and blood["file_exact"],
                "upstream_requests": up["payloads"],
                "blood_requests": blood["payloads"],
            }
            if result["payload_count_exact"]:
                up_tools = [m for p in up["payloads"][1:] for m in p.get("messages", []) if m.get("role") == "tool"]
                blood_tools = [m for p in blood["payloads"][1:] for m in p.get("messages", []) if m.get("role") == "tool"]
                result["tool_results_exact"] = up_tools == blood_tools
                result["upstream_tool_results"] = up_tools
                result["blood_tool_results"] = blood_tools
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
        "scope": "physical paired loopback proof at exact upstream SHA for non-interactive permission behavior. Verifies upstream's crush-run auto-approval of ordinary mutating bash/write calls in normal mode and exact yolo refusal text for flat, multiple, argument-rule, wrapper, path-wrapper, substitution, configured-added, and configured-removed dangerous commands. Compares complete decoded request sequences after normalizing only machine-specific project/data paths.",
        "known_gaps": [
            "interactive once/session/deny/cache matrix already has separate partial proofs but is not complete; sysadmin execution, hooks, cancellation, persistent grants, MCP/custom permissions, restored sessions, exact wrapper flag clusters, vague substitution warnings, approval-waiving behavior, and full shell grammar remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-permission-wire-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in results.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
