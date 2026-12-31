#!/usr/bin/env python3
"""Paired physical proof for permission-dialog width-dependent split layout."""
import json, pathlib, shutil, sys, multiprocessing as mp

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_permission_diff as base
from cell_sgr_compare import parse_cells, canonical_cell, blank_dynamic_placeholders, DEFAULT_STYLE


def normalized(cell):
    char, style = canonical_cell(cell)
    merged = dict(DEFAULT_STYLE)
    merged.update(style)
    return char, merged


def dialog_geometry(width, height):
    dialog_width = min(int(width * 0.8), 180)
    dialog_height = int(height * 0.8)
    x0 = width // 2 - dialog_width // 2
    y0 = height // 2 - dialog_height // 2
    return x0, x0 + dialog_width, y0, y0 + dialog_height


def compare_rect(out_dir, case, stage, width, height):
    x0, x1, y0, y1 = dialog_geometry(width, height)
    a_lines = (out_dir / f"upstream-{case}-{stage}.sgr.txt").read_text(errors="replace").splitlines()
    b_lines = (out_dir / f"blood-{case}-{stage}.sgr.txt").read_text(errors="replace").splitlines()
    details = []
    total = 0
    for row in range(y0, y1):
        a = blank_dynamic_placeholders(parse_cells(a_lines[row]))
        b = blank_dynamic_placeholders(parse_cells(b_lines[row]))
        bad = []
        for col in range(x0, x1):
            ca = normalized(a[col] if col < len(a) else (" ", {}))
            cb = normalized(b[col] if col < len(b) else (" ", {}))
            if ca != cb:
                bad.append({"col": col, "upstream": repr(ca), "blood": repr(cb)})
        if bad:
            details.append({"row": row + 1, "count": len(bad), "cells": bad[:8]})
            total += len(bad)
    return {"rows": len(details), "cells": total, "details": details, "columns": f"{x0}..{x1-1}", "screen_rows": f"{y0+1}..{y1}"}


def one_width(args):
    width, height, upstream, blood = args
    root = pathlib.Path(f"/tmp/crush-permission-width-fixture-{width}")
    out_dir = pathlib.Path(f"/tmp/crush-permission-width-out-{width}")
    shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(out_dir, ignore_errors=True)
    root.mkdir()
    out_dir.mkdir()
    case = "edit_existing"
    try:
        up = base.run_case("upstream", upstream, case, root, out_dir, width, height)
        bl = base.run_case("blood", blood, case, root, out_dir, width, height)
        stages = {}
        for stage in ("prompt", "split"):
            stages[stage] = compare_rect(out_dir, case, stage, width, height)
        return width, {
            "height": height,
            "stages": stages,
            "comparisons": {
                "prompt_cell_sgr_exact": stages["prompt"]["rows"] == 0 and stages["prompt"]["cells"] == 0,
                "toggle_cell_sgr_exact": stages["split"]["rows"] == 0 and stages["split"]["cells"] == 0,
                "provider_wire_exact": base.wire_diff_summary(up, bl)["equal"],
                "file_tool_metadata_exact": up["file_tool_metadata"] == bl["file_tool_metadata"],
                "filesystem_effect_exact": up["file_content"] == bl["file_content"] == "alpha\ngamma\n",
                "no_server_errors": not up["errors"] and not bl["errors"],
            },
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    upstream = str(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve())
    blood = str(pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-width").resolve())
    specs = [
        (80, 24, upstream, blood),
        (100, 30, upstream, blood),
        (120, 30, upstream, blood),
        (140, 30, upstream, blood),
        (174, 30, upstream, blood),
        (175, 30, upstream, blood),
        (176, 30, upstream, blood),
    ]
    with mp.Pool(len(specs)) as pool:
        results = dict(pool.map(one_width, specs))
    for width, item in results.items():
        item["passed"] = all(item["comparisons"].values())
    report = {
        "date": "2026-12-30",
        "purpose": "Prove permission-dialog manual/default split geometry, width-triggered activation, dynamic help packing, provider wires, metadata, and filesystem effects against exact upstream revision " + base.UPSTREAM_SHA + ".",
        "method": "Paired real tmux captures with deterministic mock providers. Widths 80/100/120/140 exercise manually toggled split below the default threshold; widths 174/175/176 exercise the upstream outer-dialog-width 140 split threshold and default split geometry. Canonical cell+SGR comparison is restricted to the exact centered dialog rectangle; dynamic logo/spinner placeholders outside the dialog are not part of the gate.",
        "upstream_sha256": base.sha256(upstream),
        "blood_sha256": base.sha256(blood),
        "widths": results,
        "passed": all(item["passed"] for item in results.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-permission-width-split-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "passed": report["passed"],
        "failed": [f"{width}.{key}" for width, item in results.items() for key, value in item["comparisons"].items() if not value],
    }))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
