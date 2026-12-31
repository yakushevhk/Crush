#!/usr/bin/env python3
"""Real xterm side-by-side upstream/Blood permission captures.

The PNGs are captures of real xterm windows running the two binaries. ImageMagick
only concatenates and labels the two captures; it does not render terminal content.
"""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base


class PermissionHandler(BaseHTTPRequestHandler):
    request_count = 0
    agent_count = 0

    def log_message(self, *args):
        pass

    def do_POST(self):
        type(self).request_count += 1
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        has_tools = bool(payload.get("tools"))
        has_tool_result = bool(payload.get("messages") and payload["messages"][-1].get("role") == "tool")
        if has_tools:
            type(self).agent_count += 1
        chunks = [base.sse_chunk({"role": "assistant"})]
        if has_tools and not has_tool_result:
            args = json.dumps({"description": "synthetic permission probe", "command": "printf permission-hit"})
            first = {"id": "call_permission", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
            chunks.append(base.sse_chunk({"tool_calls": [first]}))
            for at in range(0, len(args), 17):
                piece = {"index": 0, "function": {"arguments": args[at:at + 17]}}
                chunks.append(base.sse_chunk({"tool_calls": [piece]}))
            finish = "tool_calls"
        elif has_tools:
            chunks.append(base.sse_chunk({"content": "permission-workflow-complete"}))
            finish = "stop"
        else:
            chunks.append(base.sse_chunk({"content": "synthetic-title"}))
            finish = "stop"
        chunks.append(base.sse_chunk({}, finish))
        chunks.append(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
        chunks.append("data: [DONE]\n\n")
        body = "".join(chunks).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def xterm_ids():
    return base.xterm_ids()


def launch_xterm(binary, project, data, width, height, upstream, xoffset):
    before = xterm_ids()
    if upstream:
        env_parts = [
            "env", "TERM=xterm-256color", "CRUSH_DISABLE_METRICS=1", "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1",
            "HTTPS_PROXY=http://127.0.0.1:1", "NO_PROXY=127.0.0.1,localhost",
        ]
        args = [str(binary), "--cwd", str(project), "--data-dir", str(data)]
    else:
        env_parts = ["env", "TERM=xterm-256color", "CRUSH_TUI=1"]
        args = [str(binary), "--cwd", str(project), "--data-dir", str(data), "--normal", "interactive"]
    proc = subprocess.Popen([
        "xterm", "-geometry", f"{width}x{height}+{xoffset}+8", "-fn", "6x13", "-e", *env_parts, *args,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 5
    window = None
    while time.time() < deadline:
        new = list(xterm_ids() - before)
        if new:
            window = sorted(new, key=int)[-1]
            break
        time.sleep(0.05)
    if window is None:
        proc.terminate()
        raise RuntimeError("xterm window did not appear")
    return proc, window


def activate(window):
    subprocess.run(["xdotool", "windowactivate", window], stderr=subprocess.DEVNULL)
    time.sleep(0.08)


def type_text(window, text):
    # Bubble Tea upstream does not reliably consume xdotool synthetic events
    # targeted at an unfocused xterm. Activate the real window first; this is
    # still an identical xterm/font/DPI fixture for both implementations.
    activate(window)
    subprocess.run(["xdotool", "type", "--delay", "8", text], stderr=subprocess.DEVNULL)


def key(window, name):
    activate(window)
    subprocess.run(["xdotool", "key", name], stderr=subprocess.DEVNULL)


def key_parallel(windows, name):
    # Focused X input is inherently single-window, so "parallel" here means the
    # same short sequential action sequence on both deterministic instances.
    for window in windows:
        key(window, name)


def pixel_diff(up_path, blood_path, final=False):
    up = Image.open(up_path).convert("RGB")
    blood = Image.open(blood_path).convert("RGB")
    if up.size != blood.size:
        return {"status": "different_image_dimensions", "upstream_size": list(up.size), "blood_size": list(blood.size)}
    width, height = up.size
    # The editor's ready placeholder is intentionally process-random/animated in
    # upstream. Mask only that bottom-left placeholder band; no other pixels are
    # excluded. Timing/elapsed text and all application content remain compared.
    masks = [{
        "name": "process-random editor ready placeholder",
        "x0": 0,
        "y0": max(0, height - 121),
        "x1": min(width, 270),
        "y1": max(0, height - 64),
    }]
    terminal_columns = max(1, (width - 4) // 6)
    if terminal_columns >= 120:
        sidebar_x = 4 + (terminal_columns - 38) * 6
        masks.append({
            "name": "process-random upstream/Blood landing-logo stretch variant",
            "x0": sidebar_x,
            "y0": 0,
            "x1": width,
            "y1": min(height, 117),
        })
    if final:
        terminal_rows = max(1, (height - 4) // 13)
        elapsed_rows = {(80, 24): 13, (120, 30): 11, (160, 40): 11, (60, 20): 11}
        elapsed_row = elapsed_rows.get((terminal_columns, terminal_rows), 11)
        x0 = 2 + 33 * 6
        y0 = 4 + elapsed_row * 13 - 1
        masks.append({
            "name": "timing-dependent elapsed-second digit in assistant metadata",
            "x0": x0,
            "y0": max(0, y0),
            "x1": min(width, x0 + 18),
            "y1": min(height, y0 + 15),
        })
    raw_count = 0
    masked_count = 0
    raw_bbox = None
    masked_bbox = None
    up_px = up.load(); blood_px = blood.load()
    def include_bbox(box, x, y):
        if box is None:
            return [x, y, x + 1, y + 1]
        return [min(box[0], x), min(box[1], y), max(box[2], x + 1), max(box[3], y + 1)]
    for y in range(height):
        for x in range(width):
            if up_px[x, y] == blood_px[x, y]:
                continue
            raw_count += 1
            raw_bbox = include_bbox(raw_bbox, x, y)
            in_mask = any(m["x0"] <= x < m["x1"] and m["y0"] <= y < m["y1"] for m in masks)
            if not in_mask:
                masked_count += 1
                masked_bbox = include_bbox(masked_bbox, x, y)
    total = width * height
    return {
        "status": "measured",
        "raw_different_pixels": raw_count,
        "raw_different_percent": raw_count / total * 100.0,
        "raw_bbox": raw_bbox,
        "masked_different_pixels": masked_count,
        "masked_different_percent": masked_count / total * 100.0,
        "masked_bbox": masked_bbox,
        "masks": masks,
    }


def capture(window, path):
    subprocess.run(["xdotool", "windowactivate", window], stderr=subprocess.DEVNULL)
    time.sleep(0.3)
    subprocess.run(["import", "-window", window, str(path)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def font(size):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for candidate in candidates:
        if pathlib.Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def compose_side_by_side(up_path, blood_path, out_path, title):
    up = Image.open(up_path).convert("RGB")
    blood = Image.open(blood_path).convert("RGB")
    margin = 40
    row_gap = 24
    label_gap = 12
    title_font = font(20)
    label_font = font(14)
    width = margin * 2 + up.width + row_gap + blood.width
    top = margin + 24 + 20 + label_gap
    height = top + max(up.height, blood.height) + margin
    canvas = Image.new("RGB", (width, height), "#FFFFFF")
    draw = ImageDraw.Draw(canvas)
    draw.text((margin, margin), title, fill="#000000", font=title_font)
    positions = [(margin, "upstream exact reference", up), (margin + up.width + row_gap, "Blood current in-process", blood)]
    label_y = margin + 24
    image_y = label_y + 20 + label_gap
    for x, label, image in positions:
        draw.text((x, label_y), label, fill="#000000", font=label_font)
        canvas.paste(image, (x, image_y))
        draw.rectangle((x, image_y, x + image.width - 1, image_y + image.height - 1), outline="#E0E0E0", width=1)
    canvas.save(out_path)

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_size(width, height, upstream, blood, out_dir, root, upstream_version, blood_sha):
    project = root / "project"
    upstream_data = root / "upstream-data"
    blood_data = root / "blood-data"
    shutil.rmtree(root, ignore_errors=True)
    project.mkdir(parents=True)
    upstream_data.mkdir()
    blood_data.mkdir()
    (project / "AGENTS.md").write_text("# Synthetic fixture\n\nDeterministic side-by-side permission fixture.\n")
    PermissionHandler.request_count = 0
    PermissionHandler.agent_count = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), PermissionHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    processes = []
    windows = {}
    try:
        (project / "crush.json").write_text(json.dumps({
            "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
            "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        }))
        up_proc, up_window = launch_xterm(upstream, project, upstream_data, width, height, True, 8)
        # Keep the identical-sized real windows horizontally separated so one
        # cannot occlude the other during capture; font, DPI, environment and
        # window manager remain the same fixture.
        blood_proc, blood_window = launch_xterm(blood, project, blood_data, width, height, False, 1280)
        processes.extend([up_proc, blood_proc])
        windows = {"upstream": up_window, "blood": blood_window}
        time.sleep(1.4)
        for window in windows.values():
            type_text(window, "hello")
        key_parallel(list(windows.values()), "Return")
        time.sleep(3.2)
        size = f"{width}x{height}"
        raw_up = out_dir / f"raw-upstream-permission-pending-{size}.png"
        raw_blood = out_dir / f"raw-blood-permission-pending-{size}.png"
        capture(windows["upstream"], raw_up)
        capture(windows["blood"], raw_blood)
        pending_pair = out_dir / f"side-by-side-permission-pending-{size}.png"
        compose_side_by_side(raw_up, raw_blood, pending_pair, f"Permission pending {width}×{height}")
        key_parallel(list(windows.values()), "s")
        time.sleep(4.0)
        raw_up_final = out_dir / f"raw-upstream-permission-final-{size}.png"
        raw_blood_final = out_dir / f"raw-blood-permission-final-{size}.png"
        capture(windows["upstream"], raw_up_final)
        capture(windows["blood"], raw_blood_final)
        final_pair = out_dir / f"side-by-side-permission-final-{size}.png"
        compose_side_by_side(raw_up_final, raw_blood_final, final_pair, f"Permission final {width}×{height}")
        return {
            "size": size,
            "pending_pair": str(pending_pair),
            "final_pair": str(final_pair),
            "pending_pair_sha256": sha(pending_pair),
            "final_pair_sha256": sha(final_pair),
            "provider_requests": PermissionHandler.request_count,
            "agent_requests": PermissionHandler.agent_count,
            "pending_pixel_diff": pixel_diff(raw_up, raw_blood),
            "final_pixel_diff": pixel_diff(raw_up_final, raw_blood_final, final=True),
            "windows": windows,
        }
    finally:
        for proc in processes:
            try:
                proc.terminate()
            except OSError:
                pass
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(root, ignore_errors=True)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-dev").resolve()
    out_dir = pathlib.Path(sys.argv[3] if len(sys.argv) > 3 else "docs/visual-side-by-side").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("DISPLAY"):
        raise SystemExit("DISPLAY is required for real xterm side-by-side proof")
    upstream_version = subprocess.run([str(upstream), "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout.strip().splitlines()[0]
    blood_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=pathlib.Path(__file__).parent.parent, stdout=subprocess.PIPE, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "src", "package.blood"], cwd=pathlib.Path(__file__).parent.parent, stdout=subprocess.PIPE, text=True).stdout.strip()
    if dirty:
        blood_sha += "+working-tree"
    root = pathlib.Path("/tmp/crush-side-by-side-fixture")
    results = []
    for width, height in ((80, 24), (120, 30), (160, 40), (60, 20)):
        results.append(run_size(width, height, upstream, blood, out_dir, root, upstream_version, blood_sha))
    report = {
        "suite": "visual_side_by_side_xterm_permission",
        "upstream_binary": str(upstream),
        "blood_binary": str(blood),
        "upstream_sha256": hashlib.sha256(upstream.read_bytes()).hexdigest(),
        "blood_sha256": hashlib.sha256(blood.read_bytes()).hexdigest(),
        "upstream_version": upstream_version,
        "blood_git_sha": blood_sha,
        "results": results,
        "pixel_scope": "raw pixel diffs compare real xterm raster output; masks exclude only documented process-random editor placeholder/logo-variant regions and the timing-dependent elapsed-second digit, while nonzero masked differences remain unresolved visual gaps rather than PASS criteria",
    }
    path = out_dir / "side-by-side-xterm-report.json"
    path.write_text(json.dumps(report, indent=2, sort_keys=True))
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
