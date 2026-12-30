#!/usr/bin/env python3
"""Physical tmux proof for staged compaction preview keep/redo behavior."""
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


def run(binary, mode):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"compact-preview-{mode}-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = bp.make_project(root, server.server_port)
    data = root / "data"
    data.mkdir()
    session, _pid = bp.launch(binary, "blood", project, data, 120, 30, f"compact{mode}")
    out = {"mode": mode, "root": str(root), "passed": False}
    try:
        checks = {}
        checks["ready"] = bp.wait_text(session, "NORMAL", timeout=5)[0]
        bp.type_prompt(session, "streamsetup")
        checks["stream_seen"] = bp.wait_text(session, "stream-token-setup", timeout=5)[0]
        bp.wait_text(session, "synthetic-model", timeout=3)
        bp.type_prompt(session, "/compact")
        time.sleep(0.35)
        dialog = bp.capture(session)
        checks["dialog_seen"] = "Compact (Preview First)" in dialog and "Instructions" in dialog
        bp.send(session, "Enter")
        checks["compact_token_seen"] = bp.wait_token(session, "compact-token", timeout=10)[0]
        time.sleep(0.25)
        preview = bp.capture(session)
        checks["card_seen"] = "Session Summary" in preview
        checks["note_seen"] = "Replaced " in preview and "earlier messages" in preview
        checks["transcript_note_seen"] = "Full transcript:" in preview
        checks["preview_prompt_seen"] = "Keep this checkpoint?" in preview
        checks["legacy_line_absent"] = "compacted session" not in preview
        if mode == "redo":
            bp.send(session, "r")
            time.sleep(0.15)
            redo = bp.capture(session)
            checks["redo_prompt_seen"] = "What should the next one do differently?" in redo
            bp.send(session, "emphasize exact errors")
            bp.send(session, "Enter")
            checks["redo_recompact_seen"] = bp.wait_token(session, "compact-token", timeout=10)[0]
            time.sleep(0.25)
        bp.send(session, "Enter")
        time.sleep(0.35)
        kept = bp.capture(session)
        checks["keep_retains_replaced_rows"] = "streamsetup" in kept and "stream-token-setup" in kept
        checks["keep_card_retained"] = "Session Summary" in kept and "compact-token" in kept
        checks["keep_prompt_cleared"] = "Keep this checkpoint?" not in kept
        transcript_root = data / "compaction"
        transcript_files = sorted(str(path.relative_to(data)) for path in transcript_root.glob("*/*.txt")) if transcript_root.exists() else []
        checks["transcript_sidecar_written"] = len(transcript_files) >= (2 if mode == "redo" else 1)
        out.update({
            "passed": all(checks.values()),
            "checks": checks,
            "transcript_files": transcript_files,
            "preview_capture": preview,
            "kept_capture": kept,
        })
    finally:
        subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
        server.shutdown()
    return out


def main():
    binary = sys.argv[1] if len(sys.argv) > 1 else "/tmp/crush-blood-current"
    results = [run(binary, mode) for mode in ("keep", "redo")]
    report = {"suite": "tui_compact_preview", "binary": binary, "binary_sha256": hashlib.sha256(pathlib.Path(binary).read_bytes()).hexdigest(), "passed": all(item["passed"] for item in results), "cases": results}
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
