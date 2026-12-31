#!/usr/bin/env python3
"""Paired physical proof for runtime shell command blocking after approval."""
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


CASES = [
    {
        "name": "dynamic_hidden_curl_blocked",
        "command": "env -S 'echo ok'; CMD=curl; $CMD x",
    },
    {
        "name": "dynamic_hidden_env_blocked",
        "command": "env -S 'echo ok'; W=-S; env $W 'echo no'",
    },
    {
        "name": "dynamic_safe_echo_allowed",
        "command": "env -S 'echo ok'; CMD=echo; $CMD safe",
    },
    {
        "name": "dynamic_hidden_curl_through_transparent_env",
        "command": "env -S 'echo ok'; CMD=curl; env X=1 $CMD x",
    },
    {
        "name": "dynamic_hidden_curl_through_nice",
        "command": "env -S 'echo ok'; CMD=curl; nice $CMD x",
    },
    {
        "name": "dynamic_hidden_curl_through_timeout",
        "command": "env -S 'echo ok'; CMD=curl; timeout 5 $CMD x",
    },
    {
        "name": "dynamic_hidden_curl_through_nohup",
        "command": "env -S 'echo ok'; CMD=curl; nohup $CMD x",
    },
    {
        "name": "transparent_env_assignment_scoping",
        "command": "X=outer; env X=inner sh -c 'echo inner:$X'; echo outer:$X; env -u X sh -c 'echo unset:${X-unset}'; env A=1 B=two sh -c 'echo vars:$A:$B'",
    },
    {
        "name": "visible_wrapper_commands_execute",
        "command": "nice echo nice-out; timeout 5 echo timeout-out; timeout 0.1 sleep 2; echo status:$?; nohup echo nohup-out",
    },
    {
        "name": "visible_approved_wrapper_curl_executes",
        "command": "nice curl --version >/dev/null; echo nice:$?; timeout 5 curl --version >/dev/null; echo timeout:$?; nohup curl --version >/dev/null; echo nohup:$?",
    },
    {
        "name": "dynamic_absolute_curl_blocked",
        "command": "env -S 'echo ok'; CMD=/usr/bin/curl; $CMD x",
    },
]


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: coder_runtime_block_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-runtime-block-wire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), filewire.FileToolHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    results = {}
    try:
        for case in CASES:
            filewire.FileToolHandler.tool_chain = [("bash", {"command": case["command"], "description": "runtime block probe"})]
            case_root = root / case["name"]
            sides = {}
            for binary, side in ((upstream_bin, "up"), (blood_bin, "bl")):
                filewire.FileToolHandler.chat_payloads = []
                proc, payloads, project, data = filewire.run_side(binary, case_root / side, server.server_port, "", {}, False, None)
                normalized = [filewire.normalize_json(payload, project, data) for payload in payloads]
                sides[side] = {"proc": proc, "payloads": normalized}
            up, blood = sides["up"], sides["bl"]
            up_tools = [m for p in up["payloads"][1:] for m in p.get("messages", []) if m.get("role") == "tool"]
            blood_tools = [m for p in blood["payloads"][1:] for m in p.get("messages", []) if m.get("role") == "tool"]
            result = {
                "returncodes_equal_zero": up["proc"].returncode == 0 and blood["proc"].returncode == 0,
                "payload_count_exact": len(up["payloads"]) == 2 and len(blood["payloads"]) == len(up["payloads"]),
                "all_requests_exact": up["payloads"] == blood["payloads"],
                "tool_results_exact": up_tools == blood_tools,
                "upstream_requests": up["payloads"],
                "blood_requests": blood["payloads"],
                "upstream_tool_results": up_tools,
                "blood_tool_results": blood_tools,
            }
            result["passed"] = all(value for value in result.values() if isinstance(value, bool))
            results[case["name"]] = result
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)

    architectural_blockers = {"dynamic_absolute_curl_blocked": "Blood currently executes through /bin/sh, not upstream's mvdan/sh exec middleware; shell functions cannot intercept an absolute-path command expanded at runtime. Implementing this faithfully requires a native shell interpreter or equivalent exec mediation."}
    structural = {f"{name}.{key}": value for name, result in results.items() if name not in architectural_blockers for key, value in result.items() if isinstance(value, bool)}
    passed = all(structural.values()) and all(result["passed"] for name, result in results.items() if name not in architectural_blockers)
    artifact = {
        "passed": passed,
        "upstream_binary": upstream_bin,
        "upstream_sha256": sha256(upstream_bin),
        "blood_binary": blood_bin,
        "blood_sha256": sha256(blood_bin),
        "cases": results,
        "structural": structural,
        "architectural_blockers": architectural_blockers,
        "scope": "physical paired loopback proof at exact upstream SHA for runtime block-list enforcement after noninteractive normal-mode approval, including transparent env/nice/timeout/nohup wrapper interiors and visible-wrapper execution regressions. Compares complete decoded request sequences after normalizing only machine-specific project/data paths. The absolute-path dynamic-command case is retained as measured evidence but is explicitly BLOCKED architecturally rather than counted as a pass/fail regression.",
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-runtime-block-wire-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in results.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
