#!/usr/bin/env python3
"""Paired physical proof for permission-dialog fitChrome short-height lifecycle."""
import json, pathlib, re, shutil, sys, multiprocessing as mp

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_permission_diff as base
from cell_sgr_compare import parse_cells, canonical_cell, blank_dynamic_placeholders, DEFAULT_STYLE


def parse_cells_lines(lines):
    """Parse capture-pane -e as one continuous SGR stream split by newline.

    tmux intentionally omits redundant SGR sequences when a pen state carries
    across a newline. Parsing each row independently would incorrectly reset
    that state and report a visual difference that does not exist.
    """
    rows = []
    row = []
    style = dict(DEFAULT_STYLE)
    text = "\n".join(lines)
    i = 0
    while i < len(text):
        if text[i] == "\n":
            rows.append(row)
            row = []
            i += 1
            continue
        if text[i] == "\x1b":
            match = re.match(r"\x1b\[([0-9;]*)m", text[i:])
            if match:
                parts = [int(x) if x else 0 for x in match.group(1).split(";")]
                j = 0
                while j < len(parts):
                    code = parts[j]
                    if code == 0:
                        style = dict(DEFAULT_STYLE)
                    elif code == 1:
                        style["bold"] = True
                    elif code == 3:
                        style["italic"] = True
                    elif code == 4:
                        style["underline"] = True
                    elif code == 7:
                        style["reverse"] = True
                    elif code == 9:
                        style["strike"] = True
                    elif code == 22:
                        style["bold"] = False
                    elif code == 23:
                        style["italic"] = False
                    elif code == 24:
                        style["underline"] = False
                    elif code == 27:
                        style["reverse"] = False
                    elif code == 29:
                        style["strike"] = False
                    elif code == 39:
                        style["fg"] = None
                    elif code == 49:
                        style["bg"] = None
                    elif code == 38 and j + 2 < len(parts) and parts[j + 1] == 5:
                        style["fg"] = parts[j + 2]
                        j += 2
                    elif code == 48 and j + 2 < len(parts) and parts[j + 1] == 5:
                        style["bg"] = parts[j + 2]
                        j += 2
                    j += 1
                i += len(match.group(0))
                continue
        row.append((text[i], dict(style)))
        i += 1
    rows.append(row)
    return rows


def normalized(cell):
    char, style = canonical_cell(cell)
    merged = dict(DEFAULT_STYLE)
    merged.update(style)
    return char, merged


def dialog_geometry(width, height):
    forced = width <= 77 or height <= 20
    dialog_width = width if forced else min(int(width * 0.8), 180)
    dialog_height = height if forced else int(height * 0.8)
    x0 = width // 2 - dialog_width // 2
    y0 = height // 2 - dialog_height // 2
    return x0, x0 + dialog_width, y0, y0 + dialog_height


def compare_rect(out_dir, case, stage, width, height):
    x0, x1, y0, y1 = dialog_geometry(width, height)
    a_lines = (out_dir / f"upstream-{case}-{stage}.sgr.txt").read_text(errors="replace").splitlines()
    b_lines = (out_dir / f"blood-{case}-{stage}.sgr.txt").read_text(errors="replace").splitlines()
    details = []
    total = 0
    a_rows = parse_cells_lines(a_lines)
    b_rows = parse_cells_lines(b_lines)
    for row in range(y0, y1):
        a = blank_dynamic_placeholders(a_rows[row])
        b = blank_dynamic_placeholders(b_rows[row])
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


def one_height(args):
    width, height, upstream, blood = args
    root = pathlib.Path(f"/tmp/crush-permission-fit-fixture-{height}")
    out_dir = pathlib.Path(f"/tmp/crush-permission-fit-out-{height}")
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
        return height, {
            "width": width,
            "forced_fullscreen": height <= 20,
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
    blood = str(pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-fitchrome").resolve())
    heights = [24, 21, 20, 16, 14, 13, 12, 11, 10, 9, 8, 7, 6]
    specs = [(80, height, upstream, blood) for height in heights]
    with mp.Pool(min(8, len(specs))) as pool:
        results = dict(pool.map(one_height, specs))
    for height, item in results.items():
        item["passed"] = all(item["comparisons"].values())
    report = {
        "date": "2026-12-30",
        "purpose": "Prove permission-dialog fitChrome/max-height short-height lifecycle against exact upstream revision " + base.UPSTREAM_SHA + ".",
        "method": "Paired real tmux captures with deterministic mock providers at width 80. Heights 21/24 exercise ratio-sized diff dialogs; heights 20 and below exercise upstream forced-fullscreen layout. Canonical cell+SGR comparison covers the exact dialog rectangle. Expected lifecycle measured in upstream: normal chrome at 14+, no help gap at 13, no blank after title at 12, no gap above content at 11, no help at 10, no gap below content at 9, truncated header without File at 8, title-only header at 7, and a two-row diff viewport at 6.",
        "upstream_sha256": base.sha256(upstream),
        "blood_sha256": base.sha256(blood),
        "heights": results,
        "passed": all(item["passed"] for item in results.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-permission-fitchrome-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "passed": report["passed"],
        "failed": [f"{height}.{key}" for height, item in results.items() for key, value in item["comparisons"].items() if not value],
    }))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
