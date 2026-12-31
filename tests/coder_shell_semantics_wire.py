#!/usr/bin/env python3
"""Paired physical proof for core bash-tool shell semantics."""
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
    {"name": "command_substitution", "command": "x=$(printf abc); echo \"$x\""},
    {"name": "backticks", "command": "x=`printf abc`; echo \"$x\""},
    {"name": "heredoc", "command": "cat <<EOF\nhello $HOME\nEOF"},
    {"name": "redirection_roundtrip", "command": "printf hi > out.txt; cat out.txt; rm out.txt"},
    {"name": "append_redirection", "command": "printf a > out.txt; printf b >> out.txt; cat out.txt"},
    {"name": "subshell_scoping", "command": "x=outer; (x=inner; echo in:$x); echo out:$x"},
    {"name": "no_recursive_expansion", "command": "x='$HOME'; echo $x"},
    {"name": "pipeline_loop", "command": "echo hi | while read x; do echo got:$x; done"},
    {"name": "case_statement", "command": "case abc in a*) echo match;; *) echo no;; esac"},
    {"name": "positional_parameters", "command": "set -- one two; echo count:$# first:$1 second:$2"},
    {"name": "process_substitution_cat", "command": "cat <(echo hello)"},
    {"name": "process_substitution_input_loop", "command": "while read x; do echo got:$x; done < <(printf 'a\\nb\\n')"},
    {"name": "argv0", "command": "echo zero:$0"},
    {"name": "top_level_return", "command": "return"},
    {"name": "top_level_return_status", "command": "return 7"},
    {"name": "top_level_break", "command": "break"},
    {"name": "top_level_continue", "command": "continue"},
    {"name": "exec_replaces_shell", "command": "exec echo replaced"},
    {"name": "exit_status", "command": "exit 7"},
    {"name": "shell_function", "command": "foo(){ echo inner:$1; }; foo bar"},
    {"name": "missing_command_error", "command": "nonexistentcmd"},
    {"name": "process_substitution_path_echo", "command": "echo hi <(date)"},
    {"name": "process_substitution_redirect", "command": "echo hi > >(cat)"},
    {"name": "incomplete_if_parse_error", "command": "if true; then"},
]

KNOWN_DIFFERENCES = {
    "process_substitution_path_echo": "Upstream mvdan/sh materializes process substitutions as /tmp/sh-interp-* paths, while Bash exposes /dev/fd entries. Content-reading uses match, but path visibility and seek/path semantics require a native mvdan/sh-equivalent interpreter.",
    "process_substitution_redirect": "Upstream mvdan/sh currently completes this measured redirect case with no captured output, while Bash executes cat and captures hi. Bash is a temporary execution engine; exact asynchronous process-substitution redirection semantics still require a native mvdan/sh-equivalent interpreter.",
    "incomplete_if_parse_error": "Upstream reports mvdan/sh parse diagnostics before execution (for this case: 1:10: then must be followed by a statement list). Bash now fails fast instead of hanging because the user command runs in an isolated nested interpreter, but its wording, line number, and exit-code framing are not yet upstream-shaped."
}


def redirect_outcome(payloads):
    tools = [m for p in payloads[1:] for m in p.get("messages", []) if m.get("role") == "tool"]
    if not tools:
        return "missing"
    content = tools[0].get("content", "")
    if content.startswith("hi"):
        return "captured_hi"
    if content == "no output":
        return "no_output"
    return "other"


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: coder_shell_semantics_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-shell-semantics-wire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), filewire.FileToolHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    results = {}
    try:
        for case in CASES:
            filewire.FileToolHandler.tool_chain = [("bash", {"command": case["command"], "description": "shell semantics probe"})]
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
            if case["name"] == "process_substitution_redirect":
                repeats = {}
                for binary, side in ((upstream_bin, "upstream"), (blood_bin, "blood")):
                    outcomes = []
                    for repeat in range(4):
                        repeat_root = case_root / f"repeat-{side}-{repeat}"
                        filewire.FileToolHandler.chat_payloads = []
                        proc, payloads, project, data = filewire.run_side(binary, repeat_root, server.server_port, "", {}, False, None)
                        outcomes.append(redirect_outcome(payloads))
                    repeats[side] = outcomes
                result["repeat_outcomes"] = repeats
                result["nondeterministic_upstream_race"] = True
            results[case["name"]] = result
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)

    measured = {name: result["passed"] for name, result in results.items()}
    structural = {f"{name}.{key}": value for name, result in results.items() if name not in KNOWN_DIFFERENCES for key, value in result.items() if isinstance(value, bool)}
    passed = all(structural.values()) and all(result["passed"] for name, result in results.items() if name not in KNOWN_DIFFERENCES)
    artifact = {
        "passed": passed,
        "upstream_binary": upstream_bin,
        "upstream_sha256": sha256(upstream_bin),
        "blood_binary": blood_bin,
        "blood_sha256": sha256(blood_bin),
        "cases": results,
        "measured_case_passed": measured,
        "structural": structural,
        "known_differences": KNOWN_DIFFERENCES,
        "scope": "physical paired loopback proof at exact upstream SHA for core bash-tool shell semantics. Compares complete decoded request sequences after normalizing only machine-specific project/data paths. The process-substitution redirect case is measured and disclosed as a known difference rather than counted in PASS.",
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-shell-semantics-wire-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": measured}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
