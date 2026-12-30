#!/usr/bin/env python3
"""Paired physical proof for streaming open plan cards and pending-turn spinners."""

import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp


def normalize_capture(text):
    lines = []
    for line in text.splitlines():
        line = re.sub(r"\d\d:\d\d", "TIME", line)
        line = re.sub(r"0% \(\d+\)", "0% (N)", line)
        line = re.sub(r"^   \S+ \d+s$", "   <SCRAMBLE> <ELAPSED>", line)
        line = re.sub(r"^  ⏸  .*$", "  ⏸  <WORKING>", line)
        lines.append(line)
    while len(lines) < 30:
        lines.append("")
    return lines[:30]


EXPECTED_SPINNER_FRAMES = ['!16cB1d9#df8*6!', '(^80DeCEE$a769+', 'd_10c5e#_efFf0@', '4*E5D2$4=1)£Dfb', 'b€=4+9+=~8Fe0!@', '!^b32^~0a_*b$€~', 'd^35B6f~5d!92Aa', '10_DCd!FD(2b!_F', '^5^cAd284A9~0(F', '^*3^32)d$F5^e~D', '^d!~&7+2b8)_+)A', '^b8€b=£)0D7^1€^', 'f^1&%Cb6C8^^)*^', '€0#9c24AF^2)86~', 'b3!*)*1Fef@a*@B', '£Dc@B€a&21£F+ce', 'a5%@893~E=£18)%', 'Fe4%^$€€E6baE0)', '*c_)e~0e£~A_5Fb', '%E55D!5£$5@1#$*', '4$296!F6e@BBc4c', '^@f3!D1bb$40^#a', '+$&#9@986*f4c*@', '+a!D&444@€D_83*', 'bd^@bacD€F*_5#F', 'c#dd@*8=EF=b£€)', '%!7eCA)0£0%%(4)', '3D11£deb#4ad#+6', '~£€&b9$e8FEB!^7', 'aa+=~A#^0c4£€a*']


def spinner_frame_index(rows):
    row = rows[12].strip()
    if not row:
        return None
    token = row.split()[0]
    return EXPECTED_SPINNER_FRAMES.index(token) if token in EXPECTED_SPINNER_FRAMES else None

EXPECTED_SPINNER_RAMP = [63, 99, 99, 99, 135, 135, 135, 135, 171, 171, 171, 171, 171, 207, 207, 207, 207, 207, 171, 171, 171, 171, 171, 135, 135, 135, 135, 99, 99, 99, 63, 99, 99, 99, 135, 135, 135, 135, 171, 171, 171, 171, 171, 207]
ANSI_SGR = re.compile(r"\x1b\[[0-9;]*m")


def spinner_frame_colors(raw):
    for line in raw.splitlines():
        plain = ANSI_SGR.sub("", line)
        token = plain.strip().split()[0] if plain.strip() else ""
        if token not in EXPECTED_SPINNER_FRAMES:
            continue
        frame = EXPECTED_SPINNER_FRAMES.index(token)
        visible = 0
        color = None
        colors = []
        index = 0
        while index < len(line) and len(colors) < 15:
            if line[index] == "\x1b":
                match = ANSI_SGR.match(line, index)
                if match:
                    sequence = match.group(0)
                    color_match = re.match(r"\x1b\[38;5;(\d+)m", sequence)
                    if color_match:
                        color = int(color_match.group(1))
                    elif sequence == "\x1b[39m":
                        color = None
                    index = match.end()
                    continue
            if visible >= 3:
                colors.append(color)
            visible += 1
            index += 1
        if len(colors) == 15:
            return frame, colors
    return None, None


def expected_spinner_colors(frame):
    return EXPECTED_SPINNER_RAMP[frame:frame + 15]


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def run_one(binary, side, project, root):
    data = root / f"data-stream-{side}"
    data.mkdir()
    session, _pid = bp.launch(binary, side, project, data, 120, 30, f"planstream{side}", global_data=root / f"global-stream-{side}")
    try:
        bp.wait_text(session, "NORMAL", timeout=8)
        bp.send(session, "BTab")
        time.sleep(0.8 if side == "upstream" else 0.45)
        bp.type_prompt(session, "planopen")
        time.sleep(1.0)
        raw = subprocess.run(["tmux", "capture-pane", "-t", session, "-p", "-e"], capture_output=True, text=True).stdout
        return bp.capture(session), raw
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)


def compare(upstream, blood):
    up = normalize_capture(upstream)
    down = normalize_capture(blood)
    return up == down, [{"row": index + 1, "upstream": up[index], "blood": down[index]} for index in range(30) if up[index] != down[index]]


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: tui_plan_streaming.py UPSTREAM_BIN BLOOD_BIN")
    root = pathlib.Path(tempfile.mkdtemp(prefix="plan-streaming-proof-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        project = bp.make_project(root, server.server_port)
        upstream, upstream_sgr = run_one(sys.argv[1], "upstream", project, root)
        blood, blood_sgr = run_one(sys.argv[2], "blood", project, root)
    finally:
        server.shutdown()
        server.server_close()
    same, diffs = compare(upstream, blood)
    upstream_rows = normalize_capture(upstream)
    blood_rows = normalize_capture(blood)
    upstream_frame, upstream_colors = spinner_frame_colors(upstream_sgr)
    blood_frame, blood_colors = spinner_frame_colors(blood_sgr)
    structural = {
        "upstream_open_card_top": upstream_rows[3].startswith("   ╭"),
        "blood_open_card_top": blood_rows[3].startswith("   ╭"),
        "upstream_no_bottom_border": not any(row.startswith("   ╰") for row in upstream_rows[:20]),
        "blood_no_bottom_border": not any(row.startswith("   ╰") for row in blood_rows[:20]),
        "upstream_spinner_shape": upstream_rows[12].startswith("   <SCRAMBLE> "),
        "blood_spinner_shape": blood_rows[12].startswith("   <SCRAMBLE> "),
        "upstream_exact_spinner_frame": spinner_frame_index(upstream.splitlines()) is not None,
        "blood_exact_spinner_frame": spinner_frame_index(blood.splitlines()) is not None,
        "spinner_frame_phase_close": spinner_frame_index(upstream.splitlines()) is not None and spinner_frame_index(blood.splitlines()) is not None and min((spinner_frame_index(upstream.splitlines()) - spinner_frame_index(blood.splitlines())) % 30, (spinner_frame_index(blood.splitlines()) - spinner_frame_index(upstream.splitlines())) % 30) <= 1,
        "upstream_exact_spinner_gradient": upstream_frame is not None and upstream_colors == expected_spinner_colors(upstream_frame),
        "blood_exact_spinner_gradient": blood_frame is not None and blood_colors == expected_spinner_colors(blood_frame),
        "upstream_marker_hidden": "CRUSH_PLAN_START" not in upstream,
        "blood_marker_hidden": "CRUSH_PLAN_START" not in blood,
    }
    passed = same and all(structural.values())
    artifact = {
        "passed": passed,
        "width": 120,
        "height": 30,
        "upstream_binary": sys.argv[1],
        "upstream_sha256": sha256(sys.argv[1]),
        "blood_binary": sys.argv[2],
        "blood_sha256": sha256(sys.argv[2]),
        "visual_rows_match": same,
        "structural": structural,
        "spinner_colors": {"upstream_frame": upstream_frame, "upstream": upstream_colors, "blood_frame": blood_frame, "blood": blood_colors},
        "diffs": diffs,
        "upstream_rows": upstream_rows,
        "blood_rows": blood_rows,
        "scope": "physical tmux comparison at 120x30 using a loopback provider that streams CRUSH_PLAN_START plus partial plan markdown and then keeps the SSE stream open; validates exact-line marker hiding, open card top/side borders without bottom border, streamed markdown rows, pending-turn spinner position/shape/elapsed-seconds presence, and editor busy row. Exact deterministic spinner glyphs and xterm-256 gradient colors are validated against the upstream xxh3/Go-PCG/HCL-ramp schedule; exact elapsed/frame phase and random working-placeholder wording are masked as explicitly nondeterministic.",
        "known_gaps": [
            "birth/fade wall-clock lifecycle, non-256-color terminal profiles/truecolor output, multi-chunk partial markdown wrapping, narrow sizes, byte-exact SGR emission/pixel parity, and cancellation while the stream remains open remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "tui-plan-streaming-proof-2026-12-30.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "visual_rows_match": same, "structural_failed": sorted(k for k, v in structural.items() if not v)}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
