#!/usr/bin/env python3
"""Paired physical proof for malformed/unknown tool-call validation."""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_agent_subprocess as base
import coder_file_tool_wire as filewire


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class InvalidHandler(bp.BenchHandler):
    payloads = []
    tool_name = "view"
    argument_text = "{}"

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        type(self).payloads.append(payload)
        messages = payload.get("messages", [])
        has_tool_result = any(message.get("role") == "tool" for message in messages)
        if not payload.get("tools"):
            content = "synthetic-title"
        elif has_tool_result:
            content = "outer-complete"
        else:
            self.send_headers()
            self.write(base.sse_chunk({"role": "assistant"}))
            self.write(base.sse_chunk({"tool_calls": [{"id": "call_0", "type": "function", "index": 0, "function": {"name": type(self).tool_name, "arguments": ""}}]}))
            self.write(base.sse_chunk({"tool_calls": [{"index": 0, "function": {"arguments": type(self).argument_text}}]}))
            self.write(base.sse_chunk({}, "tool_calls"))
            self.write("data: [DONE]\n\n")
            return
        body = self.finish_payload(content).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_side(binary, side_root, port):
    side_root.mkdir(parents=True)
    project = bp.make_project(side_root, port)
    data = side_root / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    before = len(InvalidHandler.payloads)
    proc = subprocess.run([binary, "--cwd", str(project), "--data-dir", str(data), "run", "-q", "x"], cwd=project, env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    return proc, InvalidHandler.payloads[before:], project, data


def main():
    if len(sys.argv) < 3:
        raise SystemExit("usage: coder_invalid_validation_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-invalid-validation-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), InvalidHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    casespecs = [
        ("unknown_tool", "not_a_tool", "{}"),
        ("malformed_truncated", "view", "{\"file_path\":"),
        ("malformed_empty", "view", ""),
        ("null_args", "view", "null"),
        ("array_args", "view", "[]"),
        ("string_args", "view", "\"x\""),
        ("uppercase_name", "VIEW", "{\"file_path\":\"AGENTS.md\"}"),
        ("alias_read", "read", "{\"file_path\":\"AGENTS.md\"}"),
        ("markup_name", "view<|channel|>commentary", "{\"file_path\":\"AGENTS.md\"}"),
        ("spaced_uppercase_name", " VIEW ", "{\"file_path\":\"AGENTS.md\"}"),
        ("alias_multivalue_format", "read", "{\"file_path\":\"AGENTS.md\",\"limit\":1,\"offset\":0}"),
        ("single_quotes", "view", "{'file_path':'AGENTS.md'}"),
        ("unquoted_key", "view", "{file_path:\"AGENTS.md\"}"),
        ("missing_comma", "view", "{\"file_path\":\"AGENTS.md\" \"limit\":1}"),
        ("missing_colon", "view", "{\"file_path\" \"AGENTS.md\"}"),
        ("python_literals", "view", "{\"file_path\":\"AGENTS.md\",\"flag\":True,\"none\":None}"),
        ("line_comment", "view", "{\"file_path\":\"AGENTS.md\",// comment\n\"limit\":1}"),
        ("block_comment", "view", "{\"file_path\":\"AGENTS.md\",/* comment */\"limit\":1}"),
        ("uppercase_false_null", "view", "{\"file_path\":\"AGENTS.md\",\"flag\":FALSE,\"nothing\":NULL}"),
        ("smart_quotes", "view", "{“file_path”:“AGENTS.md”}"),
        ("array_missing_commas", "view", "{\"file_path\":\"AGENTS.md\",\"items\":[\"a\" \"b\"]}"),
        ("array_trailing_comma", "view", "{\"file_path\":\"AGENTS.md\",\"items\":[\"a\",\"b\",]}"),
        ("array_missing_end", "view", "{\"file_path\":\"AGENTS.md\",\"items\":[\"a\",\"b\""),
        ("nested_array_object", "view", "{\"file_path\":\"AGENTS.md\",\"items\":[{\"x\":1,}]}"),
        ("fenced_json", "view", "```json\n{\"file_path\":\"AGENTS.md\"}\n```"),
        ("embedded_prose", "view", "prefix {\"file_path\":\"AGENTS.md\"} suffix"),
        ("array_ellipsis", "view", "{\"file_path\":\"AGENTS.md\",\"items\":[\"a\",... ,\"b\"]}"),
        ("embedded_quotes", "view", "{\"file_path\":\"AGENTS.md\",\"note\":\"lorem \"ipsum\" sic\"}"),
        ("quoted_ellipsis", "view", "{\"file_path\":\"AGENTS.md\",\"items\":[1,2,'...',3]}"),
        ("object_array_missing_quote", "view", "{\"file_path\":\"AGENTS.md\",\"items\":[\"John\", \"Anna\", \"Peter"),
        ("unquoted_scalar_missing_comma", "view", "{\"file_path\":\"AGENTS.md\",\"note\":value \"key2\" : \"value2\" "),
        ("complex_embedded_quotes", "view", "{\"file_path\":\"AGENTS.md\",\"note\":\"lorem, \"ipsum\" sic \"tamet\". To improve\"}"),
        ("embedded_quote_fragments", "view", "{\"file_path\":\"AGENTS.md\",\"note\":\"v\"alu\"e\"} key:"),
    ]
    cases = {}
    try:
        for label, tool_name, argument_text in casespecs:
            InvalidHandler.tool_name = tool_name
            InvalidHandler.argument_text = argument_text
            InvalidHandler.payloads = []
            up_proc, up_payloads, up_project, up_data = run_side(upstream_bin, root / label / "up", server.server_port)
            blood_proc, blood_payloads, blood_project, blood_data = run_side(blood_bin, root / label / "bl", server.server_port)
            up_agent = [payload for payload in up_payloads if payload.get("tools")]
            blood_agent = [payload for payload in blood_payloads if payload.get("tools")]
            up_norm = [filewire.normalize_json(payload, up_project, up_data) for payload in up_agent]
            blood_norm = [filewire.normalize_json(payload, blood_project, blood_data) for payload in blood_agent]
            structural = {
                "returncodes_equal_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
                "wire_shape_two_agent_requests": len(up_agent) == 2 and len(blood_agent) == 2,
                "all_agent_wires_exact": up_norm == blood_norm,
                "stdout_exact": up_proc.stdout == blood_proc.stdout,
                "stderr_empty": not up_proc.stderr and not blood_proc.stderr,
            }
            result = dict(structural)
            result["passed"] = all(structural.values())
            result["tool"] = tool_name
            result["argument_text"] = argument_text
            if not result["all_agent_wires_exact"]:
                result["upstream_wires"] = up_norm
                result["blood_wires"] = blood_norm
            cases[label] = result
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
    structural = {f"{name}.{key}": value for name, result in cases.items() for key, value in result.items() if isinstance(value, bool) and key != "passed"}
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": upstream_bin,
        "upstream_sha256": sha256(upstream_bin),
        "blood_binary": blood_bin,
        "blood_sha256": sha256(blood_bin),
        "cases": cases,
        "structural": structural,
        "scope": "physical paired noninteractive loopback proof at exact upstream SHA. Each case emits one unknown, malformed/non-object, or repairable-name built-in tool call and compares complete decoded continuation wires after only project/data-path normalization.",
        "known_gaps": ["full jsonrepair breadth, fragmented malformed UTF-8, duplicate keys, huge argument bodies, hook/event behavior, alias execution breadth beyond read/view, and interactive surfaces remain open"],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-invalid-validation-wire-proof-2026-12-31.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in cases.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
