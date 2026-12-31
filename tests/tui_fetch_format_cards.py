#!/usr/bin/env python3
"""Paired output-format matrix proof for interactive fetch cards."""
import json, pathlib, shutil, sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_fetch_permission_exec as base
import tui_runtime_block_wire as runtime
from cell_sgr_compare import compare_sgr_lines

HTML = b'''<!doctype html><html><head><title>Format proof</title><style>body { color: red }</style><script>alert(1)</script></head><body><h1>Hello &amp; Welcome</h1><p>Alpha <strong>bold</strong> <em>em</em> <code>x&lt;y</code> <a href="/there" title="There title">link text</a></p><ul><li>one</li><li>two</li></ul><pre><code>if (x) {\n  return \"yes\";\n}</code></pre></body></html>'''
FORMATS = ["markdown", "text", "html"]



def canonical_wire_order(payloads):
    titles = [payload for payload in payloads if not payload.get("tools")]
    coder = [payload for payload in payloads if payload.get("tools")]
    return titles + coder

def port_of(hit):
    return hit["host"].rsplit(":", 1)[1] if hit.get("host") else ""


def card_compare(out_dir, up_port, bl_port):
    up_text = (out_dir / "upstream-final.sgr.txt").read_text(errors="replace").replace(up_port, "00000")
    bl_text = (out_dir / "blood-final.sgr.txt").read_text(errors="replace").replace(bl_port, "00000")
    up_plain = (out_dir / "upstream-final.sgr.plain.txt").read_text(errors="replace").splitlines()
    bl_plain = (out_dir / "blood-final.sgr.plain.txt").read_text(errors="replace").splitlines()
    try:
        ui = next(i for i, line in enumerate(up_plain) if "✓ Fetch" in line)
        bi = next(i for i, line in enumerate(bl_plain) if "✓ Fetch" in line)
    except StopIteration:
        return {"rows": 999, "cells": 999, "details": [{"error": "fetch header missing"}]}
    return compare_sgr_lines(up_text.splitlines()[ui:ui + 14], bl_text.splitlines()[bi:bi + 14], canonical=True, normalize_placeholders=True)


def main():
    upstream = str(pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve())
    blood = str(pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-viewoff").resolve())
    root = pathlib.Path("/tmp/crush-fetch-format-fixture")
    base_out = pathlib.Path("docs/ux/fetch-format-cards")
    shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(base_out, ignore_errors=True)
    root.mkdir()
    base_out.mkdir(parents=True)
    formats = {}
    try:
        for fmt in FORMATS:
            out_dir = base_out / fmt
            out_dir.mkdir()
            fixture = root / fmt
            up = base.run_side("upstream", upstream, fixture, out_dir, tool_format=fmt, response_body=HTML, content_type="text/html; charset=utf-8")
            bl = base.run_side("blood", blood, fixture, out_dir, tool_format=fmt, response_body=HTML, content_type="text/html; charset=utf-8")
            cmp = card_compare(out_dir, port_of(up["page_hits"][0] if up["page_hits"] else {}), port_of(bl["page_hits"][0] if bl["page_hits"] else {}))
            formats[fmt] = {
                "canonical": cmp,
                "canonical_exact": cmp["rows"] == 0 and cmp["cells"] == 0,
                "execution_completed": up["completed"] and bl["completed"],
                "one_page_hit_each": len(up["page_hits"]) == 1 and len(bl["page_hits"]) == 1,
                "provider_wires_exact": canonical_wire_order(up["payloads"]) == canonical_wire_order(bl["payloads"]) and len(up["payloads"]) == 3,
                "provider_request_count_exact": up["provider_requests"] == bl["provider_requests"] == 3,
                "errors_exact": not up["errors"] and not bl["errors"],
            }
    finally:
        shutil.rmtree(root, ignore_errors=True)
    comparisons = {"all_formats_exact": all(row["canonical_exact"] and row["execution_completed"] and row["one_page_hit_each"] and row["provider_wires_exact"] and row["provider_request_count_exact"] and row["errors_exact"] for row in formats.values())}
    report = {
        "date": "2026-12-31",
        "purpose": "Prove interactive fetch markdown/text/html output cards against exact upstream revision " + runtime.UPSTREAM_SHA + ".",
        "method": "Paired real 110x30 tmux sessions. The deterministic provider requests the same rich loopback HTML document once in each output format. Complete provider wires, page-hit counts, and fourteen measured final card rows are compared after ephemeral-port normalization; only concurrent title/coder arrival ordering is canonicalized because both sides launch those requests concurrently.",
        "upstream_sha256": runtime.hashlib.sha256(pathlib.Path(upstream).read_bytes()).hexdigest(),
        "blood_sha256": runtime.hashlib.sha256(pathlib.Path(blood).read_bytes()).hexdigest(),
        "formats": formats,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-fetch-format-cards-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "formats": {key: {"exact": value["canonical_exact"], "rows": value["canonical"]["rows"], "cells": value["canonical"]["cells"], "wire": value["provider_wires_exact"]} for key, value in formats.items()}}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
