#!/usr/bin/env python3
"""Paired proof for upstream title-model fallback and exact title cleanup."""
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
import tui_agent_subprocess as base
from session_sqlite_live_lifecycle import normalized_rows


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def sse_response(text, finish="stop", usage=None):
    usage = usage or {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14}
    return (
        base.sse_chunk({"role": "assistant"})
        + base.sse_chunk({"content": text})
        + base.sse_chunk({}, finish)
        + base.sse_chunk({}, usage=usage)
        + "data: [DONE]\n\n"
    ).encode()


class FallbackHandler(BaseHTTPRequestHandler):
    scenario = "length_fallback"
    events = []
    payloads = []
    errors = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
            kind = "main" if payload.get("tools") else "title"
            model = payload.get("model", "")
            type(self).events.append({"kind": kind, "model": model, "time": time.monotonic()})
            type(self).payloads.append({"kind": kind, "model": model, "payload": payload})
            scenario = type(self).scenario
            if kind == "main":
                time.sleep(0.35)
                body = sse_response("answer", usage={"prompt_tokens": 101, "completion_tokens": 7, "total_tokens": 108})
            elif scenario == "length_fallback" and model == "small-model":
                body = sse_response("discarded partial", finish="length", usage={"prompt_tokens": 17, "completion_tokens": 40, "total_tokens": 57})
            elif scenario == "error_fallback" and model == "small-model":
                body = json.dumps({"error": {"message": "synthetic bad request", "type": "invalid_request_error"}}).encode()
                self.send_response(400)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            elif scenario in ("length_fallback", "error_fallback") and model == "large-model":
                body = sse_response("Large Fallback Title", usage={"prompt_tokens": 13, "completion_tokens": 5, "total_tokens": 18})
            elif scenario == "cleanup_exact":
                body = sse_response("<think>hidden\nmore</think>Visible\nSecond </think> tail <think>")
            elif scenario == "empty_long_fallback":
                body = sse_response("")
            elif scenario == "long_title_not_truncated":
                body = sse_response("x" * 65)
            else:
                body = sse_response("Generated Title")
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            type(self).errors.append(repr(exc))


def make_project(root, port, small_port=None):
    project = root / "project"
    project.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic benchmark fixture\n\nNo external data.\n")
    providers = {
        "local": {
            "type": "openai-compat",
            "base_url": f"http://127.0.0.1:{port}/v1",
            "api_key": "synthetic",
            "system_prompt_prefix": "title-prefix",
            "models": [
                dict({"id": "small-model", "pricing": {"input": 1.0, "output": 2.0}}, **({"can_reason": True, "default_max_tokens": 77} if FallbackHandler.scenario == "reasoning_title_max_tokens" else {})),
                {"id": "large-model", "pricing": {"input": 1.0, "output": 2.0}},
            ],
        }
    }
    small_ref = {"provider": "local", "model": "small-model"}
    if small_port is not None:
        providers["smalloff"] = {
            "type": "openai-compat",
            "base_url": f"http://127.0.0.1:{small_port}/v1",
            "api_key": "synthetic",
            "system_prompt_prefix": "offline-small-prefix",
            "models": [{"id": "small-model", "pricing": {"input": 1.0, "output": 2.0}}],
        }
        small_ref = {"provider": "smalloff", "model": "small-model"}
    (project / "crush.json").write_text(json.dumps({
        "providers": providers,
        "models": {
            "large": {"provider": "local", "model": "large-model"},
            "small": small_ref,
        },
    }))
    return project


def launch(binary, project, data, prompt):
    data.mkdir(parents=True)
    env = os.environ.copy()
    env.update({"CRUSH_DISABLE_METRICS": "1", "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1", "NO_PROXY": "127.0.0.1,localhost"})
    started = time.monotonic()
    proc = subprocess.Popen(
        [binary, "--cwd", str(project), "--data-dir", str(data), "--yolo", "run", "-q", prompt],
        cwd=project,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    stdout, stderr = proc.communicate(timeout=6)
    return {"proc": proc, "stdout": stdout, "stderr": stderr, "elapsed": time.monotonic() - started, "data": data, "project": project}


def session_shape(db):
    con = sqlite3.connect(db)
    rows = con.execute("SELECT title, message_count, prompt_tokens, completion_tokens, cost, isnull(summary_message_id, ''), isnull(todos, ''), isnull(channel, '') FROM sessions".replace("isnull", "ifnull")).fetchall()
    con.close()
    return rows


def normalized_payloads(item):
    text = json.dumps(item["payloads"], sort_keys=True)
    text = text.replace(str(item["project"]), "<PROJECT>")
    payloads = json.loads(text)
    # Title and main requests are intentionally concurrent. Compare the exact
    # wire multiset, not OS/goroutine/task scheduling order.
    return sorted(payloads, key=lambda entry: json.dumps(entry, sort_keys=True))


def first_diff(left, right, path="$"):
    if type(left) is not type(right):
        return {"path": path, "upstream": left, "blood": right}
    if isinstance(left, dict):
        if set(left) != set(right):
            return {"path": path, "upstream_keys": sorted(left), "blood_keys": sorted(right)}
        for key in sorted(left):
            found = first_diff(left[key], right[key], path + "." + str(key))
            if found is not None:
                return found
        return None
    if isinstance(left, list):
        if len(left) != len(right):
            return {"path": path, "upstream_len": len(left), "blood_len": len(right), "upstream": left, "blood": right}
        for index, pair in enumerate(zip(left, right)):
            found = first_diff(pair[0], pair[1], path + f"[{index}]")
            if found is not None:
                return found
        return None
    if left != right:
        return {"path": path, "upstream": left, "blood": right}
    return None


def model_kind_counts(item):
    counts = {}
    for event in item["events"]:
        key = f"{event['kind']}:{event['model']}"
        counts[key] = counts.get(key, 0) + 1
    return counts


def run_side(binary, root, port, prompt):
    small_port = port if FallbackHandler.scenario == "error_fallback" else None
    project = make_project(root, port, small_port)
    start_index = len(FallbackHandler.events)
    result = launch(binary, project, root / "data", prompt)
    result["events"] = FallbackHandler.events[start_index:]
    result["payloads"] = FallbackHandler.payloads[start_index:]
    result["session_shape"] = session_shape(result["data"] / "crush.db")
    result["normalized_messages"] = normalized_rows(result["data"] / "crush.db", project)
    result["normalized_payloads"] = normalized_payloads(result)
    result["model_kind_counts"] = model_kind_counts(result)
    return result


def closed_port():
    import socket
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def main():
    if len(sys.argv) != 3:
        print("usage: session_title_fallback.py UPSTREAM_BIN BLOOD_BIN", file=sys.stderr)
        return 2
    upstream_bin, blood_bin = sys.argv[1:3]
    server = ThreadingHTTPServer(("127.0.0.1", 0), FallbackHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-title-fallback-proof-"))
    prompts = {
        "length_fallback": "titleprobe",
        "error_fallback": "titleprobe",
        "cleanup_exact": "titleprobe",
        "empty_long_fallback": "x" * 60,
        "long_title_not_truncated": "titleprobe",
        "reasoning_title_max_tokens": "titleprobe",
    }
    results = {}
    for scenario, prompt in prompts.items():
        FallbackHandler.scenario = scenario
        results[scenario] = {
            "upstream": run_side(upstream_bin, root / scenario / "upstream", server.server_port, prompt),
            "blood": run_side(blood_bin, root / scenario / "blood", server.server_port, prompt),
        }
    server.shutdown()
    server.server_close()

    comparisons = []
    def check(name, ok, detail=None):
        comparisons.append({"name": name, "pass": bool(ok), "detail": detail})

    for scenario in prompts:
        upstream = results[scenario]["upstream"]
        blood = results[scenario]["blood"]
        for side, item in (("upstream", upstream), ("blood", blood)):
            check(f"{scenario} {side} exits zero", item["proc"].returncode == 0, item["proc"].returncode)
            check(f"{scenario} {side} stdout exact", item["stdout"] == "answer\n", repr(item["stdout"]))
            check(f"{scenario} {side} stderr empty", not item["stderr"], item["stderr"][-500:])
            check(f"{scenario} {side} exactly one main large-model request", item["model_kind_counts"].get("main:large-model", 0) == 1, item["model_kind_counts"])
        check(f"{scenario} upstream/blood exact normalized provider payloads", upstream["normalized_payloads"] == blood["normalized_payloads"], first_diff(upstream["normalized_payloads"], blood["normalized_payloads"]))
        check(f"{scenario} upstream/blood exact request model/kind counts", upstream["model_kind_counts"] == blood["model_kind_counts"], {"upstream": upstream["model_kind_counts"], "blood": blood["model_kind_counts"]})
        check(f"{scenario} upstream/blood exact final session row", upstream["session_shape"] == blood["session_shape"], {"upstream": upstream["session_shape"], "blood": blood["session_shape"]})
        check(f"{scenario} upstream/blood exact normalized SQL messages", upstream["normalized_messages"] == blood["normalized_messages"])

    expected_counts = {
        "length_fallback": {"title:small-model": 1, "title:large-model": 1, "main:large-model": 1},
        "error_fallback": {"title:small-model": 1, "title:large-model": 1, "main:large-model": 1},
        "cleanup_exact": {"title:small-model": 1, "main:large-model": 1},
        "empty_long_fallback": {"title:small-model": 1, "main:large-model": 1},
        "long_title_not_truncated": {"title:small-model": 1, "main:large-model": 1},
        "reasoning_title_max_tokens": {"title:small-model": 1, "main:large-model": 1},
    }
    for scenario, expected in expected_counts.items():
        for side in ("upstream", "blood"):
            check(f"{scenario} {side} upstream fallback attempt counts", results[scenario][side]["model_kind_counts"] == expected, results[scenario][side]["model_kind_counts"])

    expected_titles = {
        "length_fallback": "Large Fallback Title",
        "error_fallback": "Large Fallback Title",
        "cleanup_exact": "Visible Second  tail",
        "empty_long_fallback": "x" * 49 + "…",
        "long_title_not_truncated": "x" * 65,
        "reasoning_title_max_tokens": "Generated Title",
    }
    for scenario, title in expected_titles.items():
        for side in ("upstream", "blood"):
            actual_title = results[scenario][side]["session_shape"][0][0]
            check(f"{scenario} {side} exact final title {title!r}", actual_title == title, actual_title)

    expected_costs = {
        "length_fallback": 0.000138,
        "error_fallback": 0.000138,
        "cleanup_exact": 0.000132,
        "empty_long_fallback": 0.000132,
        "long_title_not_truncated": 0.000132,
        "reasoning_title_max_tokens": 0.000132,
    }
    for scenario, expected_cost in expected_costs.items():
        for side in ("upstream", "blood"):
            actual_cost = results[scenario][side]["session_shape"][0][4]
            check(f"{scenario} {side} exact priced utility-plus-main cost", abs(actual_cost - expected_cost) < 0.000000000001, actual_cost)

    for scenario in prompts:
        for side in ("upstream", "blood"):
            title_payloads = [entry["payload"] for entry in results[scenario][side]["payloads"] if entry["kind"] == "title"]
            check(f"{scenario} {side} system prompt prefix precedes title prompt", all(len(p.get("messages", [])) == 3 and p["messages"][0].get("content") in ("title-prefix", "offline-small-prefix") and p["messages"][1].get("role") == "system" for p in title_payloads), title_payloads)
            expected_max_tokens = 77 if scenario == "reasoning_title_max_tokens" else 40
            check(f"{scenario} {side} title max_tokens exact {expected_max_tokens}", all(p.get("max_tokens") == expected_max_tokens for p in title_payloads), title_payloads)

    check("mock server errors empty", not FallbackHandler.errors, FallbackHandler.errors)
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
                    "model_kind_counts": item["model_kind_counts"],
                    "session_shape": item["session_shape"],
                    "normalized_messages": item["normalized_messages"],
                }
                for side, item in results[scenario].items()
            }
            for scenario in prompts
        },
        "scope": "Paired non-interactive loopback proof with configured distinct small/large synthetic OpenAI-compatible models, provider system_prompt_prefix values, and simple nonzero pricing. It physically covers upstream's ordered small-then-large title attempts after finish_reason=length and after a non-retryable small-provider HTTP 400, exact title request construction (prefix system message, title system prompt, max_tokens=40, reasoning-model default_max_tokens), exact think-tag/orphan cleanup with newline normalization, empty-response prompt fallback with ANSI/grapheme 50-cell ellipsis truncation, non-truncation of nonempty long model output, exact provider payloads/model counts/SQL messages/final rows/stdout/stderr/statuses, and exact priced utility-plus-main cost arithmetic (0.000132 for successful small titles, 0.000138 after large fallback).",
        "known_gaps": [
            "provider-specific title provider options, user-rename protection races, interactive lifecycle, narrow end-of-turn races, Unicode fallback fixtures beyond the already covered grapheme-width helper, and pixel parity remain open",
        ],
    }
    out = pathlib.Path("docs/ux/session-title-fallback-proof-2027-01-01.json")
    out.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n")
    failed = [item for item in comparisons if not item["pass"]]
    print(json.dumps({"passed": not failed, "failed": failed, "artifact": str(out)}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
