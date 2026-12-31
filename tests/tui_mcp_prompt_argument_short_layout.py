#!/usr/bin/env python3
"""Paired physical matrix for MCP argument dialogs on short terminals."""
import json, pathlib, shutil, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_mcp_prompt_arguments as base
import tui_runtime_block_wire as runtime

UPSTREAM_SHA = runtime.UPSTREAM_SHA

def main():
    upstream = str(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve())
    blood = str(pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-short").resolve())
    root = pathlib.Path("docs/ux/mcp-prompt-argument-short-layout")
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    fixture_root = pathlib.Path("/tmp/crush-mcp-short-layout-fixture")
    rows = {}
    try:
        for width, height in [(100, 12), (100, 11), (100, 10), (100, 9), (100, 8), (100, 7), (100, 6), (40, 30), (36, 30), (33, 30), (30, 30)]:
            out_dir = root / f"{width}x{height}"
            out_dir.mkdir()
            fixture_side = fixture_root / f"{width}x{height}"
            shutil.rmtree(fixture_side, ignore_errors=True)
            fixture_side.mkdir(parents=True)
            up = base.run_side("upstream", upstream, fixture_side, out_dir, width, height)
            bl = base.run_side("blood", blood, fixture_side, out_dir, width, height)
            cmp_result = base.cropped_dialog_compare(out_dir, "arguments", "Review code")
            up_wire = base.prompt_wire_facts(up)
            bl_wire = base.prompt_wire_facts(bl)
            rows[f"{width}x{height}"] = {
                "arguments_canonical": cmp_result,
                "arguments_canonical_cell_sgr_exact": cmp_result["rows"] == 0 and cmp_result["cells"] == 0,
                "upstream_final_marker_visible_at_short_size": up["completed"],
                "blood_final_marker_visible_at_short_size": bl["completed"],
                "upstream_prompt_wire_exact": all(up_wire.values()),
                "blood_prompt_wire_exact": all(bl_wire.values()),
                "provider_wires_exact": up["payloads"] == bl["payloads"] and len(up["payloads"]) == 2,
                "hardware_cursor_states_exact": up["cursor_states"] == bl["cursor_states"] and all(state.get("visible") for state in up["cursor_states"].values()),
                "upstream_prompt_wire": up_wire,
                "blood_prompt_wire": bl_wire,
            }
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
    passed = all(all(value for key, value in row.items() if key.endswith("exact")) for row in rows.values())
    report = {
        "date": "2026-12-31",
        "purpose": "Prove short-terminal MCP argument dialog layout against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 100x12 through 100x6 plus narrow 40x30, 36x30, 33x30, and 30x30. Each fixture uses the same synthetic stdio MCP prompt with one required path argument. Cropped dialog rectangles are compared as canonical terminal cells plus SGR state; execution wires are checked after typing the argument and pressing Enter; the final assistant marker is usually outside the visible transcript at the smallest heights, so it is recorded but not a pass condition.",
        "scope_limitations": [
            "Only ASCII single-field fixtures are proven; Unicode, paste, word motion, long-description clamping variants, resize lifecycle, and persistent MCP connection reuse remain open.",
        ],
        "upstream_sha256": runtime.hashlib.sha256(pathlib.Path(upstream).read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(pathlib.Path(blood).read_bytes()).hexdigest(),
        "rows": rows,
        "passed": passed,
    }
    artifact = pathlib.Path("docs/ux/tui-mcp-prompt-argument-short-layout-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": passed, "failed": {h: [k for k, v in row.items() if k.endswith("exact") and not v] for h, row in rows.items()}}))
    return 0 if passed else 1

if __name__ == "__main__":
    sys.exit(main())
