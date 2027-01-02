#!/usr/bin/env python3
"""Paired physical proof for embedded-terminal OSC52 native clipboard integration."""
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
from tui_main_editor_cursor import capture_sgr, cursor_state
from cell_sgr_compare import compare_sgr_lines

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "docs" / "ux" / "terminal-clipboard-proof-2027-01-02.json"
RAW_DIR = ROOT / "docs" / "ux" / "terminal-clipboard"
UPSTREAM_SHA = "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9"


def compile_probe(root):
    probe = root / "xclip-probe"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-o", str(probe), str(ROOT / "tests" / "xclip_probe.c"), "-lX11"], check=True)
    return probe


def probe_read(probe):
    result = subprocess.run([str(probe), "read"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
    return {"rc": result.returncode, "bytes_hex": result.stdout.hex(), "stderr": result.stderr.decode(errors="replace")}


def literal(session, text):
    subprocess.run(["tmux", "send-keys", "-t", session, "-l", text], check=True)


def write_probe_source(project, case):
    if case == "write_padded":
        body = 'import os,time\nos.write(1,b"\\x1b]52;c;aW50ZXJhY3RpdmUtY2xpcC00Mg==\\x07")\nprint("CLIPDONE",flush=True)\ntime.sleep(3)\n'
    elif case == "write_raw_unicode":
        body = 'import os,time\nos.write(1,b"\\x1b]52;c;aW50ZXJhY3RpdmUt4pyTLTQy\\x07")\nprint("CLIPDONE",flush=True)\ntime.sleep(3)\n'
    elif case == "write_invalid":
        body = 'import os,time\nos.write(1,b"\\x1b]52;c;!!!\\x07")\nprint("CLIPDONE",flush=True)\ntime.sleep(3)\n'
    elif case == "query_refused":
        body = 'import os,select,termios,time,tty\nold=termios.tcgetattr(0)\ntty.setraw(0)\nos.write(1,b"\\x1b]52;c;?\\x07")\nr,_,_=select.select([0],[],[],.8)\ndata=os.read(0,256) if r else b""\ntermios.tcsetattr(0,termios.TCSANOW,old)\nprint("reply="+repr(data),flush=True)\ntime.sleep(3)\n'
    else:
        raise RuntimeError(case)
    (project / ".clip-probe.py").write_text(body)


def run_case(binary, side, case, root, server, probe, out):
    project = bp.make_project(root / side, server.server_port)
    write_probe_source(project, case)
    data = project / "data"
    data.mkdir()
    writer = None
    sentinel = b"sentinel-clipboard-42"
    if case in ("write_invalid", "query_refused"):
        writer = subprocess.Popen([str(probe), "write", sentinel.decode()], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.15)
    session, _pid = bp.launch(binary, side, project, data, 80, 24, "tcl" + side + case, global_data=root / (side + "-global"))
    try:
        if not bp.wait_text(session, "NORMAL", timeout=8)[0]:
            raise RuntimeError(f"{side} {case} no landing")
        literal(session, "!!python3 .clip-probe.py")
        bp.send(session, "Enter")
        wait_for = "reply=" if case == "query_refused" else "CLIPDONE"
        if not bp.wait_text(session, wait_for, timeout=3)[0]:
            raise RuntimeError(f"{side} {case} no probe completion")
        time.sleep(0.7)
        clipboard = probe_read(probe)
        raw = capture_sgr(session, out / f"{case}-{side}.sgr.txt")
        return {"clipboard": clipboard, "raw": raw, "cursor": cursor_state(session)}
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if writer is not None:
            writer.kill()
            writer.wait()


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_terminal_clipboard.py UPSTREAM_BIN BLOOD_BIN")
    upstream = pathlib.Path(sys.argv[1]).resolve()
    blood = pathlib.Path(sys.argv[2]).resolve()
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="terminal-clipboard-proof-"))
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    probe = compile_probe(root)
    cases = ["write_padded", "write_raw_unicode", "write_invalid", "query_refused"]
    expected_clipboard = {
        "write_padded": b"interactive-clip-42".hex(),
        "write_raw_unicode": "interactive-✓-42".encode().hex(),
        "write_invalid": b"sentinel-clipboard-42".hex(),
        "query_refused": b"sentinel-clipboard-42".hex(),
    }
    results = {}
    errors = []
    comparisons = 0
    try:
        for case in cases:
            case_root = root / case
            up = run_case(upstream, "upstream", case, case_root, server, probe, RAW_DIR)
            candidate = run_case(blood, "blood", case, case_root, server, probe, RAW_DIR)
            case_errors = []
            comparisons += 1
            visual = compare_sgr_lines(up["raw"].splitlines(), candidate["raw"].splitlines(), canonical=True, normalize_placeholders=True)
            if visual["rows"] or visual["cells"]:
                case_errors.append(f"canonical visual {visual['rows']} rows/{visual['cells']} cells differ")
            comparisons += 1
            if up["cursor"] != candidate["cursor"]:
                case_errors.append(f"cursor {up['cursor']!r} != {candidate['cursor']!r}")
            comparisons += 2
            if up["clipboard"]["rc"] != 0 or up["clipboard"]["bytes_hex"] != expected_clipboard[case]:
                case_errors.append(f"upstream clipboard {up['clipboard']!r} != {expected_clipboard[case]}")
            if candidate["clipboard"]["rc"] != 0 or candidate["clipboard"]["bytes_hex"] != expected_clipboard[case]:
                case_errors.append(f"Blood clipboard {candidate['clipboard']!r} != {expected_clipboard[case]}")
            comparisons += 1
            if up["clipboard"] != candidate["clipboard"]:
                case_errors.append(f"clipboard probes differ upstream={up['clipboard']!r} blood={candidate['clipboard']!r}")
            results[case] = {
                "pass": not case_errors,
                "visual": visual,
                "cursor_upstream": up["cursor"],
                "cursor_blood": candidate["cursor"],
                "clipboard_upstream": up["clipboard"],
                "clipboard_blood": candidate["clipboard"],
                "errors": case_errors,
            }
            errors.extend(f"{case}: {x}" for x in case_errors)
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(root, ignore_errors=True)
    passed = not errors
    artifact = {
        "proof": "paired upstream/Blood embedded-terminal OSC52 native clipboard lifecycle",
        "upstream_revision": UPSTREAM_SHA,
        "terminal": {"cols": 80, "rows": 24, "type": "tmux canonical cells+SGR plus independent X11 clipboard probes"},
        "upstream_binary": str(upstream),
        "blood_binary": str(blood),
        "blood_binary_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "cases": results,
        "comparisons": comparisons,
        "pass": passed,
        "scope": "interactive !! child OSC52 padded standard-base64 write, raw unpadded Unicode write, invalid payload ignored without clobbering an external owner, and query privacy refusal with no clipboard read reply or clobber; native clipboard state is verified by an independent X11 owner/requestor process while the application remains alive. Canonical cell+SGR is terminal-cell evidence, not pixel parity.",
        "known_gaps": ["Wayland data-control backend", "image/png clipboard format", "INCR large-transfer protocol", "non-Linux native clipboard backends", "clipboard failure injection and asynchronous ordering breadth", "invalid UTF-8 payload byte preservation", "pixel parity"],
    }
    ARTIFACT.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    print(json.dumps({"pass": passed, "comparisons": comparisons, "cases": len(cases), "errors": errors, "artifact": str(ARTIFACT)}, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
