#!/usr/bin/env python3
"""Paired physical proof for upstream asynchronous session-title lifecycle."""
import hashlib
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_agent_subprocess as base
from session_sqlite_live_lifecycle import normalized_rows


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


class TitleHandler(BaseHTTPRequestHandler):
    scenario = "fast_title"
    events = []
    payloads = []
    errors = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
            kind = "main" if payload.get("tools") else "title"
            type(self).events.append({"kind": kind, "time": time.monotonic()})
            type(self).payloads.append({"kind": kind, "payload": payload})
            title = kind == "title"
            usage = {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14} if title else {"prompt_tokens": 101, "completion_tokens": 7, "total_tokens": 108}
            text = "Generated Title" if title else "answer"
            if type(self).scenario == "delayed_title" and title:
                time.sleep(1.2)
            if type(self).scenario == "fast_title" and not title:
                time.sleep(0.7)
            body = (
                base.sse_chunk({"role": "assistant"})
                + base.sse_chunk({"content": text})
                + base.sse_chunk({}, "stop")
                + base.sse_chunk({}, usage=usage)
                + "data: [DONE]\n\n"
            ).encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # The delayed-title scenario intentionally proves shutdown cancels
            # the title request; peer close is the behavior under test.
            pass
        except Exception as exc:
            type(self).errors.append(repr(exc))


def launch(binary, side_root, port):
    side_root.mkdir(parents=True)
    project = bp.make_project(side_root, port)
    data = side_root / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    started = time.monotonic()
    proc = subprocess.Popen(
        [binary, "--cwd", str(project), "--data-dir", str(data), "--yolo", "run", "-q", "titleprobe"],
        cwd=project,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    stdout, stderr = proc.communicate(timeout=5)
    elapsed = time.monotonic() - started
    return {"proc": proc, "stdout": stdout, "stderr": stderr, "elapsed": elapsed, "data": data, "project": project}


def session_shape(db):
    con = sqlite3.connect(db)
    rows = con.execute("SELECT title, message_count, prompt_tokens, completion_tokens, cost, ifnull(summary_message_id, ''), ifnull(todos, ''), ifnull(channel, '') FROM sessions").fetchall()
    con.close()
    return rows


def normalized_payloads(item):
    text = json.dumps(item["payloads"], sort_keys=True)
    text = text.replace(str(item["project"]), "<PROJECT>")
    return json.loads(text)


def run_side(binary, root, port):
    start_index = len(TitleHandler.events)
    result = launch(binary, root, port)
    events = TitleHandler.events[start_index:]
    payloads = TitleHandler.payloads[start_index:]
    result["events"] = events
    result["payloads"] = payloads
    result["session_shape"] = session_shape(result["data"] / "crush.db")
    result["normalized_messages"] = normalized_rows(result["data"] / "crush.db", result["project"])
    result["normalized_payloads"] = normalized_payloads(result)
    result["kinds"] = [event["kind"] for event in events]
    if len(events) >= 2:
        result["request_start_gap"] = events[1]["time"] - events[0]["time"]
    else:
        result["request_start_gap"] = None
    return result


def main():
    if len(sys.argv) != 3:
        print("usage: session_title_async.py UPSTREAM_BIN BLOOD_BIN", file=sys.stderr)
        return 2
    upstream_bin, blood_bin = sys.argv[1:3]
    server = ThreadingHTTPServer(("127.0.0.1", 0), TitleHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-title-async-proof-"))
    results = {}
    for scenario in ("delayed_title", "fast_title"):
        TitleHandler.scenario = scenario
        results[scenario] = {
            "upstream": run_side(upstream_bin, root / scenario / "upstream", server.server_port),
            "blood": run_side(blood_bin, root / scenario / "blood", server.server_port),
        }
    server.shutdown()
    server.server_close()

    comparisons = []
    def check(name, ok, detail=None):
        comparisons.append({"name": name, "pass": bool(ok), "detail": detail})

    for scenario in ("delayed_title", "fast_title"):
        upstream = results[scenario]["upstream"]
        blood = results[scenario]["blood"]
        for side, item in (("upstream", upstream), ("blood", blood)):
            check(f"{scenario} {side} exits zero", item["proc"].returncode == 0, item["proc"].returncode)
            check(f"{scenario} {side} stdout is exact answer", item["stdout"] == "answer\n", repr(item["stdout"]))
            check(f"{scenario} {side} stderr empty", not item["stderr"], item["stderr"][-500:])
            check(f"{scenario} {side} exactly title then main provider requests", item["kinds"] == ["title", "main"], item["kinds"])
            check(f"{scenario} {side} title and main requests overlap startup", item["request_start_gap"] is not None and item["request_start_gap"] < 0.5, item["request_start_gap"])
            check(f"{scenario} {side} title payload shape", len(item["payloads"]) == 2 and item["payloads"][0]["kind"] == "title" and not item["payloads"][0]["payload"].get("tools") and item["payloads"][0]["payload"].get("max_tokens") == 40, item["payloads"][0]["payload"] if item["payloads"] else None)
            check(f"{scenario} {side} main payload shape", len(item["payloads"]) == 2 and item["payloads"][1]["kind"] == "main" and bool(item["payloads"][1]["payload"].get("tools")), item["payloads"][1]["kind"] if len(item["payloads"]) > 1 else None)
            expected_title = "Untitled Session" if scenario == "delayed_title" else "Generated Title"
            exact_session = [(expected_title, 2, 101, 7, 0.0, "", "", "")]
            check(f"{scenario} {side} final session title/message-count/context usage exact", item["session_shape"] == exact_session, item["session_shape"])
            if scenario == "delayed_title":
                check(f"{scenario} {side} main turn does not wait for delayed title", item["elapsed"] < 0.8, item["elapsed"])
            else:
                check(f"{scenario} {side} slow main turn still waits for main response", item["elapsed"] > 0.5, item["elapsed"])
        check(f"{scenario} upstream and blood normalized SQL messages exactly match", upstream["normalized_messages"] == blood["normalized_messages"], {"upstream": upstream["normalized_messages"], "blood": blood["normalized_messages"]})
        check(f"{scenario} upstream and blood provider payloads exactly match", upstream["normalized_payloads"] == blood["normalized_payloads"])
        check(f"{scenario} upstream and blood final session rows exactly match", upstream["session_shape"] == blood["session_shape"], {"upstream": upstream["session_shape"], "blood": blood["session_shape"]})
    check("mock server errors empty", not TitleHandler.errors, TitleHandler.errors)

    artifact = {
        "upstream_binary_sha256": sha256(upstream_bin),
        "blood_binary_sha256": sha256(blood_bin),
        "comparisons": comparisons,
        "passed": sum(1 for item in comparisons if item["pass"]),
        "total": len(comparisons),
        "cases": {
            scenario: {
                side: {
                    "stdout": item["stdout"],
                    "elapsed": item["elapsed"],
                    "request_kinds": item["kinds"],
                    "request_start_gap": item["request_start_gap"],
                    "session_shape": item["session_shape"],
                    "normalized_messages": item["normalized_messages"],
                }
                for side, item in results[scenario].items()
            }
            for scenario in results
        },
        "scope": "Paired non-interactive loopback proof with one synthetic OpenAI-compatible provider. In delayed_title the title request sleeps 1.2 seconds while the main response is immediate; both implementations start title and main requests together, finish the main turn without waiting for the delayed title, cancel title generation at shutdown, save upstream's Untitled Session fallback, and preserve final main context usage. In fast_title the title response is immediate while the main response sleeps 0.7 seconds; both implementations complete title generation in the background, save Generated Title, and reproduce upstream's context-token ownership where the later assistant step supersedes additive title token counters. The proof compares statuses, stdout/stderr, request ordering/counts, exact normalized provider payloads, elapsed bounds, final session rows, and normalized SQL message rows.",
        "known_gaps": [
            "small-model failure/length fallback to the large model, exact think-tag cleanup, user-rename protection races, cost-priced provider fixtures, title completion in the narrow window after the final step but before turn return, interactive title lifecycle, and pixel parity remain open",
        ],
    }
    out = pathlib.Path("docs/ux/session-title-async-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    failed = [item for item in comparisons if not item["pass"]]
    print(json.dumps({"passed": not failed, "failed": failed, "artifact": str(out)}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
