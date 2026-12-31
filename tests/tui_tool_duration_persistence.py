#!/usr/bin/env python3
"""Paired persistent tool-duration proof across --continue restoration."""
import json, os, pathlib, re, shutil, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from cell_sgr_compare import compare_sgr_lines
from visual_permission_parity import normalize_dynamic_placeholders


def tmux(*args):
    subprocess.run(["tmux", *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def capture(session, path):
    subprocess.run(["tmux", "capture-pane", "-p", "-e", "-t", session, "-S", "-200"], check=True, stdout=open(path, "w"), stderr=subprocess.DEVNULL)
    text = pathlib.Path(path).read_text(errors="replace")
    plain = re.sub(r"\x1b(?:\[[0-9;:?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))", "", text)
    pathlib.Path(str(path).replace(".sgr.txt", ".sgr.plain.txt")).write_text(plain)
    return plain


def response_chunks(payload):
    tool_results = {str(message.get("tool_call_id", "")) for message in payload.get("messages", []) if message.get("role") == "tool"}
    if payload.get("tools") and "durationcall_1" not in tool_results:
        args = {"command": "sleep 2.2; printf done", "description": "Wait briefly", "timeout": 120000}
        return [
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "durationcall_1", "type": "function", "function": {"name": "bash", "arguments": json.dumps(args, separators=(",", ":"))}}]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        ]
    return [
        {"choices": [{"delta": {"role": "assistant", "content": "duration-complete"}}]},
        {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}},
    ]


def durations(text):
    return [int(value) for value in re.findall(r"\(took=(\d+)s\)", text)]


def normalize_capture(text):
    text = normalize_dynamic_placeholders(text)
    text = re.sub(r"\b\d{2}:\d{2}\b", "<time>", text)
    text = re.sub(r"\(took=\d+s\)", "(took=<duration>)", text)
    return re.sub(r"~/t/c/./project", "~/t/c/<side>/project", text)


def run_side(side, binary, root, out_dir):
    project = root / side / "project"
    data = root / side / "data"
    project.mkdir(parents=True)
    data.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic fixture\n")
    state = {"requests": 0, "errors": [], "payloads": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return
        def do_POST(self):
            try:
                payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode())
                state["requests"] += 1
                state["payloads"].append(payload)
                body = "".join("data: " + json.dumps(item, separators=(",", ":")) + "\n\n" for item in response_chunks(payload)) + "data: [DONE]\n\n"
                encoded = body.encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
            except Exception as exc:
                state["errors"].append(str(exc))
                try: self.send_error(500)
                except Exception: pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
    }))

    def launch(name, continued):
        session = f"crush-tool-duration-{side}-{name}-{os.getpid()}"
        cont = " --continue" if continued else ""
        if side == "upstream":
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost '{binary}' --cwd '{project}' --data-dir '{data}'{cont}"
        else:
            shell = f"cd '{project}' && exec env TERM=xterm-256color CRUSH_TUI=1 '{binary}' --cwd '{project}' --data-dir '{data}'{cont} --normal interactive"
        tmux("new-session", "-d", "-s", session, "-x", "110", "-y", "30", shell + "; sleep 3600")
        return session

    try:
        first = launch("first", False)
        try:
            time.sleep(2)
            tmux("send-keys", "-t", first, "go")
            tmux("send-keys", "-t", first, "Enter")
            prompt = ""
            deadline = time.time() + 6
            while time.time() < deadline:
                time.sleep(0.1)
                prompt = capture(first, out_dir / f"{side}-permission.sgr.txt")
                if "Permission Required" in prompt:
                    break
            permission_seen = "Permission Required" in prompt
            time.sleep(3.0)
            tmux("send-keys", "-t", first, "Enter")
            final = ""
            deadline = time.time() + 9
            while time.time() < deadline:
                time.sleep(0.2)
                final = capture(first, out_dir / f"{side}-first-final.sgr.txt")
                if "duration-complete" in final:
                    break
            time.sleep(0.4)
            final = capture(first, out_dir / f"{side}-first-final.sgr.txt")
        finally:
            subprocess.run(["tmux", "kill-session", "-t", first], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        second = launch("second", True)
        try:
            restored = ""
            deadline = time.time() + 7
            while time.time() < deadline:
                time.sleep(0.2)
                restored = capture(second, out_dir / f"{side}-restored.sgr.txt")
                if "duration-complete" in restored and "Wait briefly" in restored:
                    break
            time.sleep(0.4)
            restored = capture(second, out_dir / f"{side}-restored.sgr.txt")
        finally:
            subprocess.run(["tmux", "kill-session", "-t", second], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {
            "permission_seen": permission_seen,
            "first_completed": "duration-complete" in final,
            "restored_completed": "duration-complete" in restored and "Wait briefly" in restored,
            "final_durations": durations(final),
            "restored_durations": durations(restored),
            "provider_requests": state["requests"],
            "errors": state["errors"],
        }
    finally:
        server.shutdown(); server.server_close(); thread.join(3)


def main():
    upstream = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-upstream-bin").resolve()
    blood = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/crush-blood-timing-next").resolve()
    out_dir = pathlib.Path("docs/ux/tool-duration-persistence")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    root = pathlib.Path("/tmp/crush-tool-duration-persistence-fixture")
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    try:
        up = run_side("upstream", upstream, root, out_dir)
        bl = run_side("blood", blood, root, out_dir)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    def in_expected(values):
        return bool(values) and all(2 <= value <= 3 for value in values)
    capture_equal = {}
    for stage in ("permission", "first-final", "restored"):
        upstream_text = normalize_capture((out_dir / f"upstream-{stage}.sgr.txt").read_text(errors="replace"))
        blood_text = normalize_capture((out_dir / f"blood-{stage}.sgr.txt").read_text(errors="replace"))
        capture_equal[stage] = compare_sgr_lines(upstream_text.splitlines(), blood_text.splitlines(), canonical=True, normalize_placeholders=True)
    comparisons = {
        "permission_visible_both": up["permission_seen"] and bl["permission_seen"],
        "first_completed_exact": up["first_completed"] and bl["first_completed"],
        "restored_completed_exact": up["restored_completed"] and bl["restored_completed"],
        "permission_wait_excluded_final": in_expected(up["final_durations"]) and in_expected(bl["final_durations"]),
        "permission_wait_excluded_restored": in_expected(up["restored_durations"]) and in_expected(bl["restored_durations"]),
        "restored_duration_matches_live": up["restored_durations"][-1:] == up["final_durations"][-1:] and bl["restored_durations"][-1:] == bl["final_durations"][-1:],
        "permission_cell_sgr_exact": capture_equal["permission"]["rows"] == 0 and capture_equal["permission"]["cells"] == 0,
        "first_final_cell_sgr_exact": capture_equal["first-final"]["rows"] == 0 and capture_equal["first-final"]["cells"] == 0,
        "restored_cell_sgr_exact": capture_equal["restored"]["rows"] == 0 and capture_equal["restored"]["cells"] == 0,
        "no_server_errors": not up["errors"] and not bl["errors"],
    }
    report = {
        "date": "2026-12-31",
        "purpose": "Prove upstream-shaped persistent bash tool durations across process restart and --continue transcript restoration.",
        "method": "Paired real tmux sessions at 110x30 use one deterministic provider and a bash call sleeping 2.2 seconds. Approval is deliberately delayed three seconds after the permission appears; a correct clock excludes that wait. The process is killed after completion, relaunched with --continue, and the restored transcript must retain the same duration. Only HH:MM and the measured took= second count are normalized because wall-clock second truncation can legitimately straddle a boundary in sequential paired runs. Canonical cell+SGR comparison covers full permission, live-final, and restored screens, including shell command syntax colors and output body styling; only documented dynamic placeholders, HH:MM, the measured duration digit, and the side-specific project-path letter are normalized.",
        "upstream_sha256": __import__("hashlib").sha256(upstream.read_bytes()).hexdigest(),
        "blood_sha256": __import__("hashlib").sha256(blood.read_bytes()).hexdigest(),
        "results": {"upstream": up, "blood": bl},
        "capture_canonical": capture_equal,
        "comparisons": comparisons,
        "passed": all(comparisons.values()),
    }
    artifact = pathlib.Path("docs/ux/tui-tool-duration-persistence-proof-2026-12-31.json")
    artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [key for key, value in comparisons.items() if not value], "upstream_durations": up["restored_durations"], "blood_durations": bl["restored_durations"]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
