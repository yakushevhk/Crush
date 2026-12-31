#!/usr/bin/env python3
"""Paired physical proof for paste inside an MCP prompt argument input."""
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_mcp_prompt_arguments as base
import tui_runtime_block_wire as runtime
from tui_editor_paste import paste_text
from cell_sgr_compare import parse_cells, blank_dynamic_placeholders

UPSTREAM_SHA = runtime.UPSTREAM_SHA
PASTE_PAYLOAD = "src\tmain.py\x01\x1b[31m☃�x\r\ny"
EXPECTED_ARGUMENT = "src main.py☃x y"
RAW_DIR = pathlib.Path("docs/ux/mcp-prompt-paste")
ARTIFACT = pathlib.Path("docs/ux/tui-mcp-prompt-paste-proof-2026-12-31.json")


def final_compare(out_dir):
    upstream_text = (out_dir / "upstream-final.sgr.txt").read_text(errors="replace").splitlines()
    blood_text = (out_dir / "blood-final.sgr.txt").read_text(errors="replace").splitlines()
    upstream_plain = (out_dir / "upstream-final.sgr.plain.txt").read_text(errors="replace").splitlines()
    blood_plain = (out_dir / "blood-final.sgr.plain.txt").read_text(errors="replace").splitlines()
    needle = "prompt-output:" + EXPECTED_ARGUMENT
    try:
        us = next(i for i, line in enumerate(upstream_plain) if needle in line)
        bs = next(i for i, line in enumerate(blood_plain) if needle in line)
    except StopIteration:
        return {"rows": 999, "cells": 999, "details": [{"error": "executed prompt row missing"}]}
    def rows(lines, start):
        return [blank_dynamic_placeholders(parse_cells(raw)) for raw in lines[max(0, start - 1):start + 4]]
    return base.compare_cell_rows(rows(upstream_text, us), rows(blood_text, bs))


def paste_wire_facts(result):
    methods = [entry.get("method") for entry in result["post_methods"]]
    pre_methods = [entry.get("method") for entry in result["pre_methods"]]
    gets = [entry for entry in result["post_methods"] if entry.get("method") == "prompts/get"]
    arguments = ((gets[-1].get("params") or {}).get("arguments") or {}) if gets else {}
    return {
        "listed_before_execution": "prompts/list" in pre_methods,
        "no_get_before_selection": "prompts/get" not in pre_methods,
        "get_after_selection": "prompts/get" in methods and methods.index("prompts/list") < methods.index("prompts/get"),
        "exactly_one_get": len(gets) == 1,
        "sanitized_argument_exact": arguments == {"path": EXPECTED_ARGUMENT},
    }


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_mcp_prompt_paste.py UPSTREAM_BIN BLOOD_BIN")
    out_dir = RAW_DIR
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    fixture_root = pathlib.Path(tempfile.mkdtemp(prefix="mcp-prompt-paste-proof-"))
    original_tmux = base.runtime.tmux

    def paste_replacing_tmux(*args):
        if len(args) >= 4 and args[0] == "send-keys" and args[-1] == "src/main.py":
            paste_text(args[2], PASTE_PAYLOAD)
            return subprocess.CompletedProcess(args, 0, "", "")
        return original_tmux(*args)

    try:
        base.runtime.tmux = paste_replacing_tmux
        up = base.run_side("upstream", str(pathlib.Path(sys.argv[1]).resolve()), fixture_root, out_dir)
        bl = base.run_side("blood", str(pathlib.Path(sys.argv[2]).resolve()), fixture_root, out_dir)
    finally:
        base.runtime.tmux = original_tmux
        shutil.rmtree(fixture_root, ignore_errors=True)

    typed_cmp = base.cropped_dialog_compare(out_dir, "typed", "Review code")
    arguments_cmp = base.cropped_dialog_compare(out_dir, "arguments", "Review code")
    final_cmp = final_compare(out_dir)
    up_wire = paste_wire_facts(up)
    bl_wire = paste_wire_facts(bl)
    comparisons = {
        "system_palette_visible_exact": up["system_palette_visible"] and bl["system_palette_visible"],
        "mcp_palette_visible_exact": up["mcp_palette_visible"] and bl["mcp_palette_visible"],
        "execution_completed_exact": up["completed"] and bl["completed"],
        "provider_wire_kinds_exact": up["payload_kinds"] == bl["payload_kinds"] == [False, True],
        "provider_wires_exact": up["payloads"] == bl["payloads"] and len(up["payloads"]) == 2,
        "arguments_dialog_canonical_cell_sgr_exact": arguments_cmp["rows"] == 0 and arguments_cmp["cells"] == 0,
        "typed_dialog_canonical_cell_sgr_exact": typed_cmp["rows"] == 0 and typed_cmp["cells"] == 0,
        "final_prompt_rows_canonical_cell_sgr_exact": final_cmp["rows"] == 0 and final_cmp["cells"] == 0,
        "hardware_cursor_states_exact": up["cursor_states"] == bl["cursor_states"] and all(state.get("visible") for state in up["cursor_states"].values()),
        "upstream_paste_wire_exact": all(up_wire.values()),
        "blood_paste_wire_exact": all(bl_wire.values()),
        "no_server_errors": not up["errors"] and not bl["errors"],
    }
    errors = [key for key, value in comparisons.items() if not value]
    report = {
        "date": "2026-12-31",
        "proof": "paired upstream/Blood MCP prompt-argument paste routing and sanitization",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 100, "rows": 30, "type": "tmux canonical cells+SGR plus visible hardware cursor"},
        "method": "Open the synthetic one-required-argument stdio MCP prompt dialog in upstream and Blood, replace the normal typed `src/main.py` step with one bracketed paste containing a tab, C0 control, CSI sequence, snowman, replacement scalar, CRLF, and trailing ASCII, then submit. Compare dialog/final canonical cells+SGR, hardware cursor x/y/visibility, JSON-RPC method ordering, exact sanitized prompt arguments, and provider wires.",
        "scope": "Measured one focused single-line MCP argument input at 100x30. It proves paste insertion, one-space LF/CR/tab sanitization, measured control/CSI/replacement-scalar removal, snowman insertion, exact prompts/get payload, and execution. Multi-field focus paste, paste in optional fields, Unicode caret movement after insertion, streaming chunks, invalid UTF-8 split across chunks, mouse placement, and pixel parity remain open.",
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_sha256": sha256(sys.argv[2]),
        "paste_payload_repr": repr(PASTE_PAYLOAD),
        "expected_argument": EXPECTED_ARGUMENT,
        "upstream_cursor_states": up["cursor_states"],
        "blood_cursor_states": bl["cursor_states"],
        "upstream_wire_facts": up_wire,
        "blood_wire_facts": bl_wire,
        "arguments_comparison": arguments_cmp,
        "typed_comparison": typed_cmp,
        "final_comparison": final_cmp,
        "comparisons": comparisons,
        "comparison_count": len(comparisons),
        "errors": errors,
        "pass": all(comparisons.values()),
    }
    ARTIFACT.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"pass": report["pass"], "comparisons": len(comparisons), "errors": errors, "artifact": str(ARTIFACT)}, indent=2))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
