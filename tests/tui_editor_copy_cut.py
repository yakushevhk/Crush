#!/usr/bin/env python3
"""Paired upstream/Blood proof for editor copy/cut clipboard lifecycle."""
import base64
import hashlib
import json
import pathlib
import re
import shutil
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

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "docs" / "ux" / "tui-editor-copy-cut-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "editor-copy-cut"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"
OSC52 = re.compile(rb"\x1b\]52;c;([A-Za-z0-9+/=]*)\x07")


def literal(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", text], check=True)


def compile_probe(root):
    probe = root / "xclip-probe"
    source = ROOT / "tests" / "xclip_probe.c"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-o", str(probe), str(source), "-lX11"], check=True)
    return probe


def probe_read(probe):
    result = subprocess.run([str(probe), "read"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
    return {"rc": result.returncode, "bytes_hex": result.stdout.hex(), "stderr": result.stderr.decode(errors="replace")}


def multiline(session):
    literal(session, "one")
    bp.send(session, "C-j")
    literal(session, "two")


def run_case(binary, side, case, root, server, probe):
    project = bp.make_project(root / side, server.server_port)
    data = project / "data"
    data.mkdir()
    cap = root / f"wire-{side}.bin"
    extra_env = "DISPLAY= WAYLAND_DISPLAY=" if case == "paste_empty_clipboard" else ""
    external_writer = None
    external_text = ""
    native_expected = b""
    if case == "paste_native_external":
        external_text = "external-native-42"
        external_writer = subprocess.Popen([str(probe), "write", external_text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.15)
    session, _pid = bp.launch(binary, side, project, data, 60, 30, "ccp" + side + case, global_data=root / (side + "-global"), extra_env=extra_env)
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} {case} did not reach landing")
        subprocess.run(["tmux", "pipe-pane", "-t", session, "-o", f"cat >> {cap}"], check=True)
        if case == "copy_multiline":
            multiline(session)
            bp.send(session, "C-Home", "S-Down", "S-Right", "S-Right")
            literal(session, "\x1b[99;6u")
        elif case == "copy_selection":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right")
            literal(session, "\x1b[99;6u")
        elif case == "cut_selection":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right")
            literal(session, "\x1b[120;6u")
        elif case == "copy_no_selection":
            literal(session, "hello")
            literal(session, "\x1b[99;6u")
        elif case == "paste_after_copy":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right")
            literal(session, "\x1b[99;6u")
            time.sleep(0.15)
            bp.send(session, "C-u")
            time.sleep(0.1)
            literal(session, "\x1b[118;6u")
        elif case == "paste_replaces_selection":
            literal(session, "hello")
            bp.send(session, "C-a", "S-Right", "S-Right")
            literal(session, "\x1b[99;6u")
            time.sleep(0.15)
            bp.send(session, "C-e", "S-Left", "S-Left")
            time.sleep(0.1)
            literal(session, "\x1b[118;6u")
        elif case == "copy_native_ascii":
            native_expected = b"native-ascii-42"
            literal(session, native_expected.decode())
            literal(session, "\x1b[97;6u")
            literal(session, "\x1b[99;6u")
        elif case == "copy_native_unicode":
            native_expected = "native-✓-42".encode()
            literal(session, "native-✓-42")
            literal(session, "\x1b[97;6u")
            literal(session, "\x1b[99;6u")
        elif case == "paste_native_external":
            literal(session, "\x1b[118;6u")
        elif case == "paste_empty_clipboard":
            literal(session, "\x1b[118;6u")
        else:
            raise RuntimeError(case)
        time.sleep(0.55)
        native_read = None
        if native_expected:
            native_read = probe_read(probe)
        paste_native_visible = False
        if case == "paste_native_external":
            pane = subprocess.run(["tmux", "capture-pane", "-t", session, "-p"], stdout=subprocess.PIPE, text=True).stdout
            paste_native_visible = external_text in pane
        raw = capture_sgr(session, RAW_DIR / f"{case}-{side}.sgr.txt")
        lines = raw.splitlines()
        rows = [blank_dynamic_placeholders(parse_cells(lines[row])) if row < len(lines) else [] for row in range(24, 29)]
        subprocess.run(["tmux", "pipe-pane", "-t", session], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        time.sleep(0.08)
        wire = cap.read_bytes() if cap.exists() else b""
        payloads = [match.group(1).decode("ascii") for match in OSC52.finditer(wire)]
        return {"cursor": cursor_state(session), "rows": rows, "raw": raw, "payloads": payloads, "wire_len": len(wire), "native_read": native_read, "paste_native_visible": paste_native_visible, "external_text": external_text}
    finally:
        subprocess.run(["tmux", "pipe-pane", "-t", session], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        subprocess.run(["tmux", "kill-session", "-t", session], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        if external_writer is not None:
            external_writer.kill()
            external_writer.wait()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_editor_copy_cut.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1])
    blood = pathlib.Path(sys.argv[2])
    cases = ["copy_selection", "copy_multiline", "cut_selection", "copy_no_selection", "paste_after_copy", "paste_replaces_selection", "copy_native_ascii", "copy_native_unicode", "paste_native_external", "paste_empty_clipboard"]
    expected_payloads = {
        "copy_selection": [base64.b64encode(b"he").decode()],
        "copy_multiline": [base64.b64encode(b"one\ntw").decode()],
        "cut_selection": [base64.b64encode(b"he").decode()],
        "copy_no_selection": [],
        "paste_after_copy": [base64.b64encode(b"he").decode()],
        "paste_replaces_selection": [base64.b64encode(b"he").decode()],
        "copy_native_ascii": [base64.b64encode(b"native-ascii-42").decode()],
        "copy_native_unicode": [base64.b64encode("native-✓-42".encode()).decode()],
        "paste_native_external": [],
        "paste_empty_clipboard": [],
    }
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="editor-copy-cut-proof-"))
    probe = compile_probe(root)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    results = {}
    errors = []
    comparisons = 0
    try:
        for case in cases:
            case_root = root / case
            up = run_case(upstream, "upstream", case, case_root, server, probe)
            candidate = run_case(blood, "blood", case, case_root, server, probe)
            case_errors = []
            comparisons += 1
            if up["cursor"] != candidate["cursor"]:
                case_errors.append(f"cursor {up['cursor']!r} != {candidate['cursor']!r}")
            comparisons += 1
            if up["payloads"] != candidate["payloads"]:
                case_errors.append(f"OSC52 payloads {up['payloads']!r} != {candidate['payloads']!r}")
            comparisons += 1
            if candidate["payloads"] != expected_payloads[case]:
                case_errors.append(f"Blood OSC52 payloads {candidate['payloads']!r} != expected {expected_payloads[case]!r}")
            native_expectations = {
                "copy_native_ascii": b"native-ascii-42",
                "copy_native_unicode": "native-✓-42".encode(),
            }
            if case in native_expectations:
                comparisons += 1
                want_hex = native_expectations[case].hex()
                if up["native_read"] is None or up["native_read"]["rc"] != 0 or up["native_read"]["bytes_hex"] != want_hex:
                    case_errors.append(f"upstream native clipboard read {up['native_read']!r} != {want_hex}")
                comparisons += 1
                if candidate["native_read"] is None or candidate["native_read"]["rc"] != 0 or candidate["native_read"]["bytes_hex"] != want_hex:
                    case_errors.append(f"Blood native clipboard read {candidate['native_read']!r} != {want_hex}")
            if case == "paste_native_external":
                comparisons += 2
                if not up["paste_native_visible"]:
                    case_errors.append("upstream external native clipboard text not visible after ctrl+shift+v")
                if not candidate["paste_native_visible"]:
                    case_errors.append("Blood external native clipboard text not visible after ctrl+shift+v")
            row_diffs = []
            for index, (a, b) in enumerate(zip(up["rows"], candidate["rows"])):
                comparisons += 1
                diff = compare_rows(a, b)["cells"]
                row_diffs.append(diff)
                if diff != 0:
                    case_errors.append(f"row{24 + index} canonical mismatch ({diff})")
            results[case] = {
                "pass": not case_errors,
                "cursor_upstream": up["cursor"],
                "cursor_blood": candidate["cursor"],
                "osc52_payloads_upstream": up["payloads"],
                "osc52_payloads_blood": candidate["payloads"],
                "wire_bytes_upstream": up["wire_len"],
                "wire_bytes_blood": candidate["wire_len"],
                "native_read_upstream": up["native_read"],
                "native_read_blood": candidate["native_read"],
                "paste_native_visible_upstream": up["paste_native_visible"],
                "paste_native_visible_blood": candidate["paste_native_visible"],
                "row_canonical_cell_diffs": row_diffs,
                "errors": case_errors,
            }
            (RAW_DIR / f"{case}-upstream.txt").write_text(up["raw"])
            (RAW_DIR / f"{case}-blood.txt").write_text(candidate["raw"])
            errors.extend(f"{case}: {x}" for x in case_errors)
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
    passed = not errors
    artifact = {
        "proof": "paired upstream/Blood editor copy/cut OSC52 clipboard lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 60, "rows": 30, "type": "tmux capture canonical cells+SGR plus hardware cursor and pipe-pane output wire"},
        "upstream_binary": str(upstream),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "ctrl+shift+c/x CSI-u copy/cut of ASCII and multiline selections at 60x30, exact OSC52 c payload, visual info notice, editor mutation/no-op behavior, ctrl+shift+v same-process and independent-process clipboard text paste, selection replacement, independent X11 external reads of ASCII/Unicode writes, independent X11 external write paste, and unsupported-empty error notice; native clipboard failure injection, non-X11 backends, image clipboard, terminal encoder variants, and pixel parity remain open",
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors[:20], "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
