#!/usr/bin/env python3
"""Paired physical proof for permission-dialog mouse-wheel routing."""
import json, pathlib, shutil, subprocess, sys, time, multiprocessing as mp

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_permission_diff as base
from tui_permission_width_split import compare_rect


def raw(session, sequence):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", sequence], check=True)


def wheel(session, button, col=20, row=10):
    raw(session, f"\x1b[<{button};{col};{row}M")


def vertical_hook(session, out_dir, side, case):
    wheel(session, 65)  # wheel down: upstream viewport scrolls three rows
    time.sleep(0.45)
    base.capture(session, out_dir / f"{side}-{case}-wheeldown.sgr.txt")
    wheel(session, 64)  # wheel up: clamps back to the top
    time.sleep(0.45)
    base.capture(session, out_dir / f"{side}-{case}-wheelup.sgr.txt")


def horizontal_hook(session, out_dir, side, case):
    wheel(session, 67)  # horizontal wheel right: upstream diff offset +5
    time.sleep(0.45)
    base.capture(session, out_dir / f"{side}-{case}-wheelright.sgr.txt")
    wheel(session, 66)  # horizontal wheel left: clamps back to zero
    time.sleep(0.45)
    base.capture(session, out_dir / f"{side}-{case}-wheelleft.sgr.txt")


def one_case(args):
    case, hook, upstream, blood = args
    width, height = 80, 24
    root = pathlib.Path(f"/tmp/crush-permission-mouse-fixture-{case}")
    out_dir = pathlib.Path(f"/tmp/crush-permission-mouse-out-{case}")
    shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(out_dir, ignore_errors=True)
    root.mkdir()
    out_dir.mkdir()
    try:
        up = base.run_case("upstream", upstream, case, root, out_dir, width, height, mouse_hook=hook)
        bl = base.run_case("blood", blood, case, root, out_dir, width, height, mouse_hook=hook)
        if case == "multi_hunk":
            stage_names = ("wheeldown", "wheelup")
        else:
            stage_names = ("wheelright", "wheelleft")
        stages = {stage: compare_rect(out_dir, case, stage, width, height) for stage in stage_names}
        comparisons = {
            f"{stage}_cell_sgr_exact": stages[stage]["rows"] == 0 and stages[stage]["cells"] == 0
            for stage in stage_names
        }
        comparisons.update({
            "provider_wire_exact": base.wire_diff_summary(up, bl)["equal"],
            "file_tool_metadata_exact": up["file_tool_metadata"] == bl["file_tool_metadata"],
            "no_server_errors": not up["errors"] and not bl["errors"],
        })
        return case, {"width": width, "height": height, "stages": stages, "comparisons": comparisons}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    upstream = str(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve())
    blood = str(pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-permission-mouse").resolve())
    specs = [
        ("multi_hunk", vertical_hook, upstream, blood),
        ("long_write", horizontal_hook, upstream, blood),
    ]
    with mp.Pool(len(specs)) as pool:
        results = dict(pool.map(one_case, specs))
    for item in results.values():
        item["passed"] = all(item["comparisons"].values())
    report = {
        "date": "2026-12-30",
        "purpose": "Prove permission-dialog mouse-wheel routing and scroll magnitudes against exact upstream revision " + base.UPSTREAM_SHA + ".",
        "method": "Paired real tmux captures with deterministic mock providers at 80x24. multi_hunk verifies one vertical wheel-down event scrolls the diff viewport three rows and one wheel-up event clamps back to zero. long_write verifies one horizontal wheel-right event scrolls five columns and one wheel-left event clamps back to zero. Canonical cell+SGR comparison is restricted to the exact centered dialog rectangle. Permission buttons are intentionally not clickable in upstream, so no click action is expected or tested.",
        "upstream_sha256": base.sha256(upstream),
        "blood_sha256": base.sha256(blood),
        "cases": results,
        "passed": all(item["passed"] for item in results.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-permission-mouse-proof-2026-12-30.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({
        "passed": report["passed"],
        "failed": [f"{case}.{key}" for case, item in results.items() for key, value in item["comparisons"].items() if not value],
    }))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
