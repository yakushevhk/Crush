#!/usr/bin/env python3
"""Paired proof that native clipboard reads do not block editor input."""
import hashlib
import json
import os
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
from cell_sgr_compare import parse_cells, blank_dynamic_placeholders
from tui_file_paste import PNG
from tui_main_editor_cursor import compare_rows

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "docs" / "ux" / "clipboard-async-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "clipboard-async"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
CTRL_SHIFT_V = "\x1b[118;6u"
CTRL_V = "\x1b[118;5u"


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def literal(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", text], check=True)


def capture_preserve_sgr(session, path):
    result = subprocess.run(["tmux", "capture-pane", "-t", session, "-p", "-e", "-N"], stdout=subprocess.PIPE, text=True, check=True)
    path.write_text(result.stdout)
    return result.stdout


def rows_from(raw):
    lines = raw.splitlines()
    return [blank_dynamic_placeholders(parse_cells(lines[row])) if row < len(lines) else [] for row in range(20, 29)]


def compile_probe(root):
    probe = root / "xclip-probe"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-o", str(probe), str(ROOT / "tests" / "xclip_probe.c"), "-lX11"], check=True)
    return probe


def request_deltas(path, injected_at):
    if not path.exists():
        return []
    deltas = []
    for line in path.read_text().splitlines():
        try:
            stamp = float(line.split()[0])
            target = line.rsplit("target=", 1)[1]
            deltas.append({"after_injection_ms": round((stamp - injected_at) * 1000), "target": target})
        except (ValueError, IndexError):
            pass
    return deltas


def run_case(binary, side, root, server, probe):
    project = bp.make_project(root / side, server.server_port)
    data = project / "data"
    data.mkdir()
    request_log = root / f"requests-{side}-text.log"
    env = dict(os.environ)
    env["XCLIP_PROBE_LOG"] = str(request_log)
    owner = subprocess.Popen([str(probe), "writedelay", "slow-clip-42", "1100"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    time.sleep(0.2)
    session, _pid = bp.launch(binary, side, project, data, 60, 30, "cba" + side, global_data=root / (side + "-global"))
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} did not reach landing")
        injected_at = time.monotonic()
        literal(session, CTRL_SHIFT_V)
        for ch in "abc":
            time.sleep(0.08)
            literal(session, ch)
        time.sleep(0.15)
        intermediate_raw = capture_preserve_sgr(session, RAW_DIR / f"slow-text-intermediate-{side}.sgr.txt")
        intermediate_cursor = cursor_state(session)
        time.sleep(5.65)
        final_raw = capture_preserve_sgr(session, RAW_DIR / f"slow-text-final-{side}.sgr.txt")
        final_cursor = cursor_state(session)
        pane = subprocess.run(["tmux", "capture-pane", "-t", session, "-p"], stdout=subprocess.PIPE, text=True).stdout
        return {
            "intermediate_rows": rows_from(intermediate_raw),
            "final_rows": rows_from(final_raw),
            "intermediate_cursor": intermediate_cursor,
            "final_cursor": final_cursor,
            "typed_visible_intermediate": "abc" in intermediate_raw,
            "clipboard_visible_final": "slow-clip-42" in pane,
            "intermediate_raw": intermediate_raw,
            "final_raw": final_raw,
            "selection_requests": request_deltas(request_log, injected_at),
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        owner.kill()
        owner.wait()


def configure_caps(project, vision=True):
    cfg = json.loads((project / "crush.json").read_text())
    cfg["providers"]["local"]["models"][0]["capabilities"] = {"vision": vision, "audio": True}
    (project / "crush.json").write_text(json.dumps(cfg))


def run_image_case(binary, side, root, server, probe):
    project = bp.make_project(root / (side + "-image"), server.server_port)
    configure_caps(project, True)
    data = project / "data"
    data.mkdir()
    png_file = root / "delayed-clipboard.png"
    png_file.write_bytes(PNG)
    request_log = root / f"requests-{side}-image.log"
    env = dict(os.environ)
    env["XCLIP_PROBE_LOG"] = str(request_log)
    owner = subprocess.Popen([str(probe), "writeimagedelay", str(png_file), "1100"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    time.sleep(0.2)
    session, _pid = bp.launch(binary, side, project, data, 60, 30, "cbai" + side, global_data=root / (side + "-image-global"))
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} image did not reach landing")
        injected_at = time.monotonic()
        literal(session, CTRL_V)
        for ch in "abc":
            time.sleep(0.08)
            literal(session, ch)
        time.sleep(0.15)
        intermediate_raw = capture_preserve_sgr(session, RAW_DIR / f"slow-image-intermediate-{side}.sgr.txt")
        intermediate_cursor = cursor_state(session)
        time.sleep(5.65)
        final_raw = capture_preserve_sgr(session, RAW_DIR / f"slow-image-final-{side}.sgr.txt")
        final_cursor = cursor_state(session)
        pane = subprocess.run(["tmux", "capture-pane", "-t", session, "-p"], stdout=subprocess.PIPE, text=True).stdout
        return {
            "intermediate_rows": rows_from(intermediate_raw),
            "final_rows": rows_from(final_raw),
            "intermediate_cursor": intermediate_cursor,
            "final_cursor": final_cursor,
            "typed_visible_intermediate": "abc" in intermediate_raw,
            "clipboard_visible_final": "paste_1.png" in pane,
            "selection_requests": request_deltas(request_log, injected_at),
        }
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        owner.kill()
        owner.wait()


def compare_rowsets(up_rows, blood_rows):
    diffs = []
    for up_row, blood_row in zip(up_rows, blood_rows):
        diffs.append(compare_rows(up_row, blood_row)["cells"])
    return diffs


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_clipboard_async.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="clipboard-async-proof-"))
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    probe = compile_probe(root)
    errors = []
    comparisons = 0
    try:
        up = run_case(upstream, "upstream", root, server, probe)
        candidate = run_case(blood, "blood", root, server, probe)
        up_image = run_image_case(upstream, "upstream", root, server, probe)
        candidate_image = run_image_case(blood, "blood", root, server, probe)
    finally:
        server.shutdown()
        server.server_close()
    scenarios = [("text", up, candidate), ("image", up_image, candidate_image)]
    intermediate_diffs = {}
    final_diffs = {}
    for label, ucase, bcase in scenarios:
        idiffs = compare_rowsets(ucase["intermediate_rows"], bcase["intermediate_rows"])
        fdiffs = compare_rowsets(ucase["final_rows"], bcase["final_rows"])
        intermediate_diffs[label] = idiffs
        final_diffs[label] = fdiffs
        comparisons += len(idiffs) + len(fdiffs) + 4
        if any(idiffs):
            errors.append(f"{label} intermediate canonical rows differ {idiffs}")
        if any(fdiffs):
            errors.append(f"{label} final canonical rows differ {fdiffs}")
        if ucase["intermediate_cursor"] != bcase["intermediate_cursor"]:
            errors.append(f"{label} intermediate cursor differs")
        if ucase["final_cursor"] != bcase["final_cursor"]:
            errors.append(f"{label} final cursor differs")
        if not ucase["typed_visible_intermediate"]:
            errors.append(f"upstream {label} did not remain responsive to typed input during delayed clipboard read")
        if not bcase["typed_visible_intermediate"]:
            errors.append(f"Blood {label} did not remain responsive to typed input during delayed clipboard read")
        if not ucase["clipboard_visible_final"] or not bcase["clipboard_visible_final"]:
            errors.append(f"delayed clipboard {label} missing in final capture")
        comparisons += 1
        utargets = [entry["target"] if isinstance(entry, dict) else entry for entry in ucase["selection_requests"]]
        btargets = [entry["target"] if isinstance(entry, dict) else entry for entry in bcase["selection_requests"]]
        if utargets != btargets:
            errors.append(f"{label} selection target sequence differs upstream={utargets} blood={btargets}")
    report = {
        "date": "2027-01-02",
        "purpose": "Prove upstream asynchronous system clipboard text read scheduling against exact upstream revision " + UPSTREAM_SHA + ".",
        "method": "An independent C X11 owner delays every UTF8_STRING or image/png selection reply by 1100ms. Paired real tmux sessions at 60x30 inject ctrl+shift+v or ctrl+v, then type abc while the clipboard read is outstanding. Intermediate rows 20-28 are captured before the reply and final rows about six seconds after injection, using tmux -N so trailing blank cells are preserved; canonical cells+SGR, cursor state, semantic visibility, and the owner-observed sequence of X11 selection target requests are compared.",
        "upstream_semantics": "internal/ui/model/ui.go key handling appends m.pasteTextFromClipboard as a tea.Cmd. The clipboard read runs outside the input update path and returns tea.PasteMsg later, so typed editor input remains responsive while the X11 selection owner is slow.",
        "scope_limitations": [
            "This proves delayed UTF8_STRING ctrl+shift+v and delayed image/png ctrl+v owners at 60x30.",
            "X11 only; Wayland/non-Linux backends, INCR, ownership loss/races, multiple queued paste ordering breadth, shutdown while a bounded read is outstanding, and pixel parity remain open.",
        ],
        "upstream_sha256": sha(upstream),
        "blood_sha256": sha(blood),
        "intermediate_row_canonical_cell_diffs": intermediate_diffs,
        "final_row_canonical_cell_diffs": final_diffs,
        "upstream_text": up,
        "blood_text": candidate,
        "upstream_image": up_image,
        "blood_image": candidate_image,
        "comparisons": comparisons,
        "passed": not errors,
        "errors": errors,
    }
    ARTIFACT.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"pass": report["passed"], "comparisons": comparisons, "errors": errors, "artifact": str(ARTIFACT)}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
