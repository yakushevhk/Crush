#!/usr/bin/env python3
"""Paired width-matrix proof for standalone fetch header key/value packing."""
import json, pathlib, re, shutil, sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_fetch_permission_exec as base
import tui_runtime_block_wire as runtime
from cell_sgr_compare import compare_sgr_lines

WIDTHS = [56, 57, 58, 59, 60, 61, 63, 64, 65, 70, 80]
SUFFIX = "/" + "x" * 10


def port_of(hit):
    return hit["host"].rsplit(":", 1)[1] if hit.get("host") else ""


def header_compare(out_dir, up_port, bl_port):
    up_text = (out_dir / "upstream-final.sgr.txt").read_text(errors="replace").replace(up_port, "00000")
    bl_text = (out_dir / "blood-final.sgr.txt").read_text(errors="replace").replace(bl_port, "00000")
    up_plain = (out_dir / "upstream-final.sgr.plain.txt").read_text(errors="replace").splitlines()
    bl_plain = (out_dir / "blood-final.sgr.plain.txt").read_text(errors="replace").splitlines()
    try:
        ui = next(i for i, line in enumerate(up_plain) if "✓ Fetch" in line)
        bi = next(i for i, line in enumerate(bl_plain) if "✓ Fetch" in line)
    except StopIteration:
        return {"rows": 999, "cells": 999, "details": [{"error": "fetch header missing"}]}
    return compare_sgr_lines(up_text.splitlines()[ui:ui + 1], bl_text.splitlines()[bi:bi + 1], canonical=True, normalize_placeholders=True)


def main():
    upstream = str(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve())
    blood = str(pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-width").resolve())
    root = pathlib.Path("/tmp/crush-fetch-header-width-fixture")
    base_out = pathlib.Path("docs/ux/fetch-header-widths")
    shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(base_out, ignore_errors=True)
    root.mkdir()
    base_out.mkdir(parents=True)
    widths = {}
    try:
        for width in WIDTHS:
            out_dir = base_out / str(width)
            out_dir.mkdir()
            fixture = root / str(width)
            up = base.run_side("upstream", upstream, fixture, out_dir, width=width, url_suffix=SUFFIX)
            bl = base.run_side("blood", blood, fixture, out_dir, width=width, url_suffix=SUFFIX)
            cmp = header_compare(out_dir, port_of(up["page_hits"][0] if up["page_hits"] else {}), port_of(bl["page_hits"][0] if bl["page_hits"] else {}))
            up_header = next((line.strip() for line in (out_dir / "upstream-final.sgr.plain.txt").read_text(errors="replace").splitlines() if "✓ Fetch" in line), "")
            bl_header = next((line.strip() for line in (out_dir / "blood-final.sgr.plain.txt").read_text(errors="replace").splitlines() if "✓ Fetch" in line), "")
            widths[str(width)] = {
                "canonical": cmp,
                "canonical_exact": cmp["rows"] == 0 and cmp["cells"] == 0,
                "execution_completed": up["completed"] and bl["completed"],
                "one_page_hit_each": len(up["page_hits"]) == 1 and len(bl["page_hits"]) == 1,
                "upstream_header": re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:<PORT>", up_header),
                "blood_header": re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:<PORT>", bl_header),
                "upstream_pair_visible": " (for" in up_header,
                "blood_pair_visible": " (for" in bl_header,
            }
    finally:
        shutil.rmtree(root, ignore_errors=True)
    comparisons = {"all_widths_exact": all(row["canonical_exact"] and row["execution_completed"] and row["one_page_hit_each"] for row in widths.values())}
    report = {
        "date": "2026-12-31",
        "purpose": "Prove width-dependent standalone fetch header key/value packing against exact upstream revision " + runtime.UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at widths 56/57/58/59/60/61/63/64/65/70/80 and height 30 with a deliberately long loopback fetch URL. Only the final fetch header row is compared after ephemeral-port normalization; execution and page-hit counts are checked separately.",
        "upstream_sha256": runtime.hashlib.sha256(pathlib.Path(upstream).read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(pathlib.Path(blood).read_bytes()).hexdigest(),
        "widths": widths,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-fetch-header-widths-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "widths": {key: {"exact": value["canonical_exact"], "up_pair": value["upstream_pair_visible"], "bl_pair": value["blood_pair_visible"], "cells": value["canonical"]["cells"]} for key, value in widths.items()}}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
