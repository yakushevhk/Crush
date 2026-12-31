#!/usr/bin/env python3
"""Paired physical proof for narrow permission buttons and compact fitChrome."""
import json, pathlib, shutil, sys, multiprocessing as mp

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_permission_diff as base
from tui_permission_width_split import compare_rect


def one_size(args):
    width, height, upstream, blood = args
    tag = f"{width}x{height}"
    root = pathlib.Path(f"/tmp/crush-permission-compact-fixture-{tag}")
    out_dir = pathlib.Path(f"/tmp/crush-permission-compact-out-{tag}")
    shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(out_dir, ignore_errors=True)
    root.mkdir()
    out_dir.mkdir()
    case = "edit_existing"
    try:
        up = base.run_case("upstream", upstream, case, root, out_dir, width, height)
        bl = base.run_case("blood", blood, case, root, out_dir, width, height)
        stages = {stage: compare_rect(out_dir, case, stage, width, height) for stage in ("prompt", "split")}
        comparisons = {
            "prompt_cell_sgr_exact": stages["prompt"]["rows"] == 0 and stages["prompt"]["cells"] == 0,
            "toggle_cell_sgr_exact": stages["split"]["rows"] == 0 and stages["split"]["cells"] == 0,
            "provider_wire_exact": base.wire_diff_summary(up, bl)["equal"],
            "file_tool_metadata_exact": up["file_tool_metadata"] == bl["file_tool_metadata"],
            "filesystem_effect_exact": up["file_content"] == bl["file_content"] == "alpha\ngamma\n",
            "no_server_errors": not up["errors"] and not bl["errors"],
        }
        return tag, {"width": width, "height": height, "stages": stages, "comparisons": comparisons}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    upstream = str(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve())
    blood = str(pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-compact-buttons").resolve())
    dims = [
        (77, 24),  # forced fullscreen, but the normal row still fits
        (45, 24),  # stacked buttons at normal height
        (45, 14),  # compact row plus help gap
        (45, 13),  # compact row without help gap
        (40, 14),  # compact row still fits
        (30, 14),  # compact row does not fit, so stacked buttons survive fitChrome
    ]
    specs = [(width, height, upstream, blood) for width, height in dims]
    with mp.Pool(min(6, len(specs))) as pool:
        results = dict(pool.map(one_size, specs))
    for item in results.values():
        item["passed"] = all(item["comparisons"].values())
    report = {
        "date": "2026-12-30",
        "purpose": "Prove narrow forced-fullscreen permission button stacking and compact fitChrome replacement against exact upstream revision " + base.UPSTREAM_SHA + ".",
        "method": "Paired real tmux captures with deterministic mock providers. Widths at or below 77 force fullscreen. The matrix covers a fitting normal button row, stacked buttons at normal height, compact one-line buttons when fitChrome chooses them, presence/absence of the help gap, and the negative case where the compact row itself does not fit. Canonical cell+SGR comparison covers the exact forced-fullscreen dialog rectangle for initial and first-toggle states.",
        "upstream_sha256": base.sha256(upstream),
        "blood_sha256": base.sha256(blood),
        "sizes": results,
        "passed": all(item["passed"] for item in results.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-permission-compact-buttons-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "passed": report["passed"],
        "failed": [f"{size}.{key}" for size, item in results.items() for key, value in item["comparisons"].items() if not value],
    }))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
