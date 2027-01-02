#!/usr/bin/env python3
"""Paired upstream/Blood proof for ctrl+v clipboard image/file-path paste."""
import base64
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_runtime_block_wire import cursor_state
from tui_main_editor_cursor import capture_sgr, compare_rows
from cell_sgr_compare import parse_cells, blank_dynamic_placeholders
from tui_file_paste import PNG

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "docs" / "ux" / "clipboard-image-paste-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "clipboard-image-paste"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
CTRL_V = "\x1b[118;5u"


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def capture_preserve_sgr(session, path):
    result = subprocess.run(["tmux", "capture-pane", "-t", session, "-p", "-e", "-N"], stdout=subprocess.PIPE, text=True, check=True)
    path.write_text(result.stdout)
    return result.stdout


def literal(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", text], check=True)


def compile_probe(root):
    probe = root / "xclip-probe"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-o", str(probe), str(ROOT / "tests" / "xclip_probe.c"), "-lX11"], check=True)
    return probe


def configure_caps(project, vision):
    cfg = json.loads((project / "crush.json").read_text())
    cfg["providers"]["local"]["models"][0]["capabilities"] = {"vision": vision, "audio": True}
    (project / "crush.json").write_text(json.dumps(cfg))


def start_owner(probe, case, root):
    png_file = root / "clipboard.png"
    png_file.write_bytes(PNG)
    text_file = root / "plain.txt"
    text_file.write_text("plain text\n")
    image_file = root / "clip image.png"
    image_file.write_bytes(PNG)
    if case in ("direct_image", "unsupported_vision"):
        proc = subprocess.Popen([str(probe), "writeimage", str(png_file)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif case == "fallback_path":
        proc = subprocess.Popen([str(probe), "write", str(image_file)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif case == "fallback_escaped_space":
        escaped = str(image_file).replace(" ", "\\ ")
        proc = subprocess.Popen([str(probe), "write", escaped], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif case == "nonimage_path":
        proc = subprocess.Popen([str(probe), "write", str(text_file)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif case == "invalid_path":
        proc = subprocess.Popen([str(probe), "write", str(root / "missing.png")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif case == "empty_clipboard":
        proc = None
    else:
        raise RuntimeError(case)
    if proc is not None:
        time.sleep(0.2)
    return proc


def run_case(binary, side, case, root, server, probe):
    project = bp.make_project(root / side, server.server_port)
    configure_caps(project, case != "unsupported_vision")
    data = project / "data"
    data.mkdir()
    owner = start_owner(probe, case, root)
    session, _pid = bp.launch(binary, side, project, data, 60, 30, "cbi" + side + case, global_data=root / (side + "-global"))
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} {case} did not reach landing")
        literal(session, CTRL_V)
        time.sleep(0.9)
        raw = capture_preserve_sgr(session, RAW_DIR / f"{case}-{side}.sgr.txt")
        lines = raw.splitlines()
        rows = [blank_dynamic_placeholders(parse_cells(lines[row])) if row < len(lines) else [] for row in range(20, 29)]
        pane = subprocess.run(["tmux", "capture-pane", "-t", session, "-p"], stdout=subprocess.PIPE, text=True).stdout
        return {
            "cursor": cursor_state(session),
            "rows": rows,
            "raw": raw,
            "contains": {
                "paste_png": "paste_1.png" in pane,
                "clip_image": "clip image.png" in pane,
                "plain_txt": "plain.txt" in pane,
                "type_notice": "File type is not a supported image format" in pane,
                "empty_text_error": "Clipboard is empty or does not contain text" in pane,
            },
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        if owner is not None:
            owner.kill()
            owner.wait()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_clipboard_image_paste.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = ["direct_image", "fallback_path", "fallback_escaped_space", "unsupported_vision", "nonimage_path", "invalid_path", "empty_clipboard"]
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="clipboard-image-proof-"))
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    probe = compile_probe(root)
    upstream_results = {}
    blood_results = {}
    errors = []
    comparisons = {}
    try:
        for case in cases:
            case_root = root / case
            case_root.mkdir()
            try:
                upstream_results[case] = run_case(upstream, "upstream", case, case_root, server, probe)
                blood_results[case] = run_case(blood, "blood", case, case_root, server, probe)
                row_diffs = []
                for up_row, blood_row in zip(upstream_results[case]["rows"], blood_results[case]["rows"]):
                    row_diffs.append(compare_rows(up_row, blood_row)["cells"])
                visual_equal = all(diff == 0 for diff in row_diffs) and len(upstream_results[case]["rows"]) == len(blood_results[case]["rows"])
                comparisons[case] = visual_equal and upstream_results[case]["cursor"] == blood_results[case]["cursor"] and upstream_results[case]["contains"] == blood_results[case]["contains"]
                upstream_results[case]["row_canonical_cell_diffs"] = row_diffs
                blood_results[case]["row_canonical_cell_diffs"] = row_diffs
                if not comparisons[case]:
                    errors.append(f"{case}: visual/cursor/semantic mismatch diffs={row_diffs}")
            except Exception as exc:
                comparisons[case] = False
                errors.append(f"{case}: {exc}")
    finally:
        server.shutdown()
    report = {
        "date": "2027-01-02",
        "purpose": "Prove ctrl+v native clipboard image/file-path paste against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "Paired real tmux sessions at 60x30 use an independent C X11 selection owner. Cases serve image/png clipboard bytes, UTF8 image file paths including escaped spaces, a non-image existing path, an invalid path, and no clipboard owner. Ctrl+v is injected as literal CSI-u. Rows 20-28 captured with tmux -N so trailing blank cells are preserved, cursor state, and semantic pane markers are compared as canonical terminal cells plus SGR state.",
        "upstream_semantics": "internal/ui/model/ui.go PasteImage silently does nothing when the model lacks vision, first reads clipboard.FormatImage and attaches paste_N.png without vision-warning text, then falls back to UTF8 text as a possibly escaped filesystem image path; invalid paths and empty clipboards are silent, while existing non-image paths produce an informational notice.",
        "scope_limitations": [
            "This proves X11 image/png and UTF8_STRING clipboard targets through an independent owner on the measured vision-capable/non-vision mock model configurations.",
            "The proof compares terminal cells and semantic marker presence, not decoded attachment bytes sent to providers; provider conversion is already covered by file-path attachment proofs.",
            "Direct oversized images, JPEG clipboard targets, INCR large transfers, clipboard ownership changes during paste, asynchronous error-message text for unreadable files, Wayland/XWayland/native non-Linux backends, and pixel parity remain open.",
        ],
        "upstream_sha256": sha(upstream),
        "blood_sha256": sha(blood),
        "cases": cases,
        "upstream": upstream_results,
        "blood": blood_results,
        "comparisons": len(cases) * 11,
        "case_passed": comparisons,
        "passed": bool(comparisons) and all(comparisons.values()),
        "errors": errors,
    }
    ARTIFACT.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"pass": report["passed"], "comparisons": report["comparisons"], "cases": len(cases), "errors": errors, "artifact": str(ARTIFACT)}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
