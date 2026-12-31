#!/usr/bin/env python3
"""Paired DuckDuckGo web_search lifecycle proof inside an isolated synthetic TLS/DNS namespace."""
import hashlib, json, os, pathlib, re, shutil, ssl, subprocess, sys, tempfile, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp
import tui_agent_subprocess as base
import coder_file_tool_wire as filewire


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def sse(payload, finish=None):
    return base.sse_chunk(payload, finish)


RESULTS_PAGE = '''<html><body><table>
<tr><td><a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fpost">Python &amp; Release</a></td></tr>
<tr><td class="result-snippet">A <b>nested</b> snippet&nbsp;one.</td></tr>
<tr><td><a class="result-link extra" href="https://direct.example/two">Second title</a></td></tr>
<tr><td class="result-snippet">Second snippet.</td></tr>
<tr><td><a class="result-link" href="https://third.example/three">Third title</a></td></tr>
<tr><td class="result-snippet">Third snippet.</td></tr>
<tr><td><a class="result-link" href="https://fourth.example/four">Fourth title</a></td></tr>
<tr><td class="result-snippet">Fourth snippet.</td></tr>
</table></body></html>'''
redirect_rows = [
    '<tr><td><a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Funicode.example%2F%CE%B2%3Fq%3Da%2Bb&amp;rut=ignored">Unicode β link</a></td></tr>',
    '<tr><td class="result-snippet">Redirect-decoded summary.</td></tr>',
]
for index in range(2, 24):
    redirect_rows.append(f'<tr><td><a class="result-link" href="https://direct.example/{index}">Direct title {index}</a></td></tr>')
    redirect_rows.append(f'<tr><td class="result-snippet">Direct snippet {index}.</td></tr>')
REDIRECT_PAGE = "<html><body><table>" + "\n".join(redirect_rows) + "</table></body></html>"



class SearchHandler(BaseHTTPRequestHandler):
    hits = []
    def log_message(self, fmt, *args):
        return
    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True).get("q", [""])[0]
        type(self).hits.append({"raw_path": self.path, "query": query, "user_agent": self.headers.get("User-Agent", ""), "accept_language": self.headers.get("Accept-Language", ""), "dnt": self.headers.get("DNT"), "time": time.monotonic()})
        if query == "rate limit probe":
            body = b'<html><body><div id="anomaly-modal">Unfortunately, bots use DuckDuckGo too</div><script src="/anomaly.js"></script></body></html>'
            status = 202
        elif query == "python release facts":
            body = RESULTS_PAGE.encode(); status = 200
        elif query == "unicode β plus + slash/":
            body = REDIRECT_PAGE.encode(); status = 200
        elif query == "anomaly body probe":
            body = b'<html><body><div id="anomaly-modal">Unfortunately, bots use DuckDuckGo too</div><script src="/anomaly.js"></script></body></html>'; status = 200
        elif query == "empty results probe":
            body = b"<html><body><table></table></body></html>"; status = 200
        elif query == "server error probe":
            body = b"<html><body>server broken</body></html>"; status = 500
        elif query == "cross agent probe":
            body = RESULTS_PAGE.encode(); status = 200
        else:
            body = b"<html><body>unexpected</body></html>"; status = 500
        self.send_response(status)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ProviderHandler(BaseHTTPRequestHandler):
    payloads = []
    def log_message(self, fmt, *args):
        return
    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))))
        type(self).payloads.append(payload)
        messages = payload.get("messages", [])
        system = str(messages[0].get("content", "")) if messages else ""
        tool_results = [m for m in messages if m.get("role") == "tool"]
        is_subagent = "web content analysis agent" in system
        is_cross_subagent = is_subagent and "cross-agent process throttle" in json.dumps(messages)
        def tool_call(call_id, name, args):
            encoded = json.dumps(args, separators=(",", ":"))
            body = "".join([
                sse({"role": "assistant"}),
                sse({"tool_calls": [{"id": call_id, "type": "function", "index": 0, "function": {"name": name, "arguments": ""}}]}),
                sse({"tool_calls": [{"index": 0, "function": {"arguments": encoded}}]}),
                sse({}, "tool_calls"),
                "data: [DONE]\n\n",
            ]).encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        if not payload.get("tools"):
            content = "synthetic-title"
        elif is_cross_subagent and len(tool_results) == 0:
            tool_call("cross_search_1", "web_search", {"query": "cross agent probe", "max_results": 3}); return
        elif is_cross_subagent:
            content = "cross-websearch-answer"
        elif is_subagent and len(tool_results) == 0:
            tool_call("search_1", "web_search", {"query": "python release facts", "max_results": 3}); return
        elif is_subagent and len(tool_results) == 1:
            tool_call("search_2", "web_search", {"query": "unicode β plus + slash/", "max_results": 25}); return
        elif is_subagent and len(tool_results) == 2:
            tool_call("search_3", "web_search", {"query": "rate limit probe", "max_results": 0}); return
        elif is_subagent and len(tool_results) == 3:
            tool_call("search_4", "web_search", {"query": "anomaly body probe"}); return
        elif is_subagent and len(tool_results) == 4:
            tool_call("search_5", "web_search", {"query": "empty results probe"}); return
        elif is_subagent and len(tool_results) == 5:
            tool_call("search_6", "web_search", {"query": "server error probe"}); return
        elif is_subagent:
            content = "websearch-answer"
        elif tool_results and len(tool_results) == 1:
            tool_call("agentic_2", "agentic_fetch", {"prompt": "cross-agent process throttle probe"}); return
        elif tool_results:
            content = "outer-complete"
        else:
            tool_call("agentic_1", "agentic_fetch", {"prompt": "research python release facts"}); return
        body = self.finish_payload(content).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def finish_payload(self, content):
        return "".join([
            sse({"role": "assistant", "content": content}),
            sse({}, "stop"),
            "data: [DONE]\n\n",
        ])


def normalize_payload(payload, project, data):
    normalized = filewire.normalize_json(payload, project, data)
    text = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    text = re.sub(r"crush-fetch-[^\"\\/]+", "crush-fetch-<TMP>", text)
    return json.loads(text)



def search_tool_outputs(payloads):
    seen = {}
    for payload in payloads:
        messages = payload.get("messages", [])
        system = str(messages[0].get("content", "")) if messages else ""
        if "web content analysis agent" not in system:
            continue
        for message in messages:
            if message.get("role") != "tool":
                continue
            call_id = str(message.get("tool_call_id", ""))
            if (call_id.startswith("search_") or call_id.startswith("cross_search_")) and call_id not in seen:
                seen[call_id] = str(message.get("content", ""))
    return list(seen.values())


def found_count(text):
    match = re.match(r"Found ([0-9]+) search results:", text)
    return int(match.group(1)) if match else None

def kind(payload):
    messages = payload.get("messages", [])
    system = str(messages[0].get("content", "")) if messages else ""
    count = sum(1 for message in messages if message.get("role") == "tool")
    if not payload.get("tools"):
        return "title"
    if "web content analysis agent" in system:
        return f"subagent-results-{count}"
    return "outer-final" if count else "outer-initial"


def run_side(binary, root, provider_port):
    project = root / "project"
    project.mkdir(parents=True)
    project.joinpath("AGENTS.md").write_text("# Synthetic fixture\n")
    config = {
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{provider_port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}, "small": {"provider": "local", "model": "synthetic-model"}},
    }
    project.joinpath("crush.json").write_text(json.dumps(config))
    data = root / "data"; data.mkdir()
    env = os.environ.copy()
    env.update({"CRUSH_DISABLE_METRICS": "1", "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1", "NO_PROXY": "127.0.0.1,localhost"})
    env.pop("HTTP_PROXY", None); env.pop("HTTPS_PROXY", None); env.pop("CRUSH_TEST_DDG_LITE_ENDPOINT", None)
    before = len(ProviderHandler.payloads)
    proc = subprocess.run([binary, "--cwd", str(project), "--data-dir", str(data), "run", "-q", "x"], cwd=project, env=env, capture_output=True, text=True, timeout=45, stdin=subprocess.DEVNULL)
    return proc, ProviderHandler.payloads[before:], project, data


def inner():
    upstream, blood, cert, key, artifact_path = sys.argv[2:7]
    ProviderHandler.payloads = []
    SearchHandler.hits = []
    provider = ThreadingHTTPServer(("127.0.0.1", 0), ProviderHandler)
    provider.daemon_threads = True
    search = ThreadingHTTPServer(("127.0.0.1", 443), SearchHandler)
    search.daemon_threads = True
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    search.socket = context.wrap_socket(search.socket, server_side=True)
    threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in (provider, search)]
    for thread in threads: thread.start()
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-websearch-mitm-"))
    try:
        up_proc, up_payloads, up_project, up_data = run_side(upstream, root / "up", provider.server_port)
        up_hit_count = len(SearchHandler.hits)
        up_hits = list(SearchHandler.hits)
        SearchHandler.hits.clear()
        bl_proc, bl_payloads, bl_project, bl_data = run_side(blood, root / "bl", provider.server_port)
        bl_hits = list(SearchHandler.hits)
    finally:
        provider.shutdown(); search.shutdown(); provider.server_close(); search.server_close()
        for thread in threads: thread.join(3)
    up_norm_all = [normalize_payload(payload, up_project, up_data) for payload in up_payloads]
    bl_norm_all = [normalize_payload(payload, bl_project, bl_data) for payload in bl_payloads]
    up_title = [payload for payload, normalized in zip(up_payloads, up_norm_all) if not payload.get("tools")]
    bl_title = [payload for payload, normalized in zip(bl_payloads, bl_norm_all) if not payload.get("tools")]
    up_norm = [normalized for payload, normalized in zip(up_payloads, up_norm_all) if payload.get("tools")]
    bl_norm = [normalized for payload, normalized in zip(bl_payloads, bl_norm_all) if payload.get("tools")]
    expected_queries = ["python release facts", "unicode β plus + slash/", "rate limit probe", "anomaly body probe", "empty results probe", "server error probe", "cross agent probe"]
    up_outputs = search_tool_outputs(up_payloads)
    bl_outputs = search_tool_outputs(bl_payloads)
    def public_hit(hit):
        return {key: value for key, value in hit.items() if key != "time"}
    def gaps(hits):
        return [hits[index + 1]["time"] - hits[index]["time"] for index in range(len(hits) - 1)]
    up_gaps = gaps(up_hits)
    bl_gaps = gaps(bl_hits)
    comparisons = {
        "returncodes_equal_zero": up_proc.returncode == 0 and bl_proc.returncode == 0,
        "stdout_exact": up_proc.stdout == bl_proc.stdout,
        "stderr_empty": not up_proc.stderr and not bl_proc.stderr,
        "provider_wire_exact": up_norm == bl_norm,
        "title_wire_exact": len(up_title) == len(bl_title) == 1 and up_title[0] == bl_title[0],
        "result_cardinalities_exact": len(up_outputs) == len(bl_outputs) == 7 and [found_count(text) for text in up_outputs[:2]] == [3, 20] and [found_count(text) for text in bl_outputs[:2]] == [3, 20] and [found_count(text) for text in up_outputs[6:]] == [3] and [found_count(text) for text in bl_outputs[6:]] == [3],
        "rate_limit_and_error_texts_exact": len(up_outputs) == len(bl_outputs) == 7 and up_outputs == bl_outputs and up_outputs[2].startswith("Failed to search: DuckDuckGo is rate-limiting this machine.") and up_outputs[3].startswith("Failed to search: DuckDuckGo is rate-limiting this machine.") and up_outputs[4] == "No results found. Try rephrasing your search." and up_outputs[5] == "Failed to search: search failed with status code: 500",
        "provider_kinds_exact": [kind(p) for p in up_payloads if p.get("tools")] == [kind(p) for p in bl_payloads if p.get("tools")],
        "search_hit_count_exact": len(up_hits) == len(bl_hits) == 7,
        "search_queries_exact": [hit["query"] for hit in up_hits] == [hit["query"] for hit in bl_hits] == expected_queries,
        "raw_query_encoding_exact": [hit["raw_path"] for hit in up_hits] == [hit["raw_path"] for hit in bl_hits],
        "public_hit_shape_valid": all(set(public_hit(hit)) == {"raw_path", "query", "user_agent", "accept_language", "dnt"} and hit["dnt"] in (None, "0", "1") for hit in up_hits + bl_hits),
        "search_throttle_gap_count_exact": len(up_gaps) == len(bl_gaps) == 6,
        "search_throttle_gap_floor": all(gap >= 0.45 for gap in up_gaps + bl_gaps),
        "random_headers_present": all(hit["user_agent"].startswith("Mozilla/5.0") and hit["accept_language"].startswith("en-") for hit in up_hits + bl_hits),
        "temporary_directories_removed": not list(up_data.glob("crush-fetch-*")) and not list(bl_data.glob("crush-fetch-*")),
    }
    report = {
        "date": "2026-12-31",
        "purpose": "Prove real web_search execution inside synchronous agentic_fetch search mode against the exact upstream binary without external network access.",
        "method": "An isolated user+mount+network namespace maps lite.duckduckgo.com to loopback, replaces only that namespace's CA bundle with a synthetic test CA, and serves a TLS DuckDuckGo Lite fixture on 127.0.0.1:443. The deterministic provider drives six searches in one fetch subagent plus a seventh search in a second independent fetch subagent, covering result parsing, max_results 3 truncation, input 25 clamping to 20 results, Unicode/space/slash query escaping, DuckDuckGo redirect decoding, 202 anomaly/rate-limit error, HTTP-200 anomaly-marker rate-limit error, empty results, HTTP-500 error wording, formatted tool results, child completion, outer continuation, cross-subagent process throttle state, and cleanup. Decoded provider wires and search query wire paths are compared exactly; the concurrent independent title request is classified separately because its observed ordering against the first agent request is nondeterministic in both implementations. Random User-Agent/Accept-Language values are checked for presence and browser shape but not equality because upstream deliberately randomizes them. Wall-clock hit times are not compared exactly because the randomized 0.5-2 second upstream throttle is intentionally nondeterministic; the proof requires all six subsequent hit-to-hit gaps in both implementations to be at least 0.45 seconds.",
        "upstream_sha256": sha256(upstream),
        "blood_sha256": sha256(blood),
        "comparisons": comparisons,
        "search_output_facts": {
            "upstream_found_counts": [found_count(text) for text in up_outputs],
            "blood_found_counts": [found_count(text) for text in bl_outputs],
            "upstream_error_or_empty_outputs": up_outputs[2:],
            "blood_error_or_empty_outputs": bl_outputs[2:],
        },
        "upstream_kinds": [kind(p) for p in up_payloads],
        "blood_kinds": [kind(p) for p in bl_payloads],
        "ordering_note": "The independent title-generation request is concurrent with the first agent request in both implementations, so its position in the observed request list is nondeterministic. Exact comparisons sort it into a separate title class and compare the tool-using agent sequence in order.",
        "upstream_search_hits": up_hits,
        "blood_search_hits": bl_hits,
        "search_throttle_gap_seconds": {"upstream": up_gaps, "blood": bl_gaps},
        "stdout": {"upstream": up_proc.stdout, "blood": bl_proc.stdout},
        "stderr": {"upstream": up_proc.stderr, "blood": bl_proc.stderr},
        "passed": all(comparisons.values()),
    }
    if not comparisons["provider_wire_exact"]:
        report["upstream_wires"] = up_norm
        report["blood_wires"] = bl_norm
    pathlib.Path(artifact_path).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    shutil.rmtree(root, ignore_errors=True)
    print(json.dumps({"passed": report["passed"], "failed": sorted(k for k, v in comparisons.items() if not v)}))
    if not report["passed"]:
        raise SystemExit(1)


def outer():
    upstream = str(pathlib.Path(sys.argv[1]).resolve())
    blood = str(pathlib.Path(sys.argv[2]).resolve())
    work = pathlib.Path(tempfile.mkdtemp(prefix="crush-websearch-cert-"))
    try:
        ca_key = work / "ca.key"; ca_crt = work / "ca.crt"; leaf_key = work / "leaf.key"; leaf_csr = work / "leaf.csr"; leaf_crt = work / "leaf.crt"
        ext = work / "leaf.ext"
        ext.write_text("subjectAltName=DNS:lite.duckduckgo.com\nextendedKeyUsage=serverAuth\n")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-sha256", "-days", "2", "-nodes", "-subj", "/CN=Crush Synthetic Search CA", "-keyout", str(ca_key), "-out", str(ca_crt)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=lite.duckduckgo.com", "-keyout", str(leaf_key), "-out", str(leaf_csr)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["openssl", "x509", "-req", "-in", str(leaf_csr), "-CA", str(ca_crt), "-CAkey", str(ca_key), "-CAcreateserial", "-days", "2", "-sha256", "-extfile", str(ext), "-out", str(leaf_crt)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        hosts = work / "hosts"
        hosts.write_text(pathlib.Path("/etc/hosts").read_text() + "\n127.0.0.1 lite.duckduckgo.com\n")
        script = str(pathlib.Path(__file__).resolve())
        artifact = str((pathlib.Path.cwd() / "docs/ux/agentic-fetch-websearch-mitm-proof-2026-12-31.json").resolve())
        shell = (
            f"mount --bind {hosts} /etc/hosts && "
            f"mount --bind {ca_crt} /etc/ssl/certs/ca-certificates.crt && "
            "ip link set lo up && "
            f"exec python3 {script} --inner {upstream} {blood} {leaf_crt} {leaf_key} {artifact}"
        )
        proc = subprocess.run(["unshare", "-Urmn", "sh", "-c", shell], text=True, capture_output=True, timeout=120)
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(proc.returncode)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--inner":
        inner()
    elif len(sys.argv) >= 3:
        outer()
    else:
        raise SystemExit("usage: run_agentic_fetch_websearch_mitm.py UPSTREAM_BINARY BLOOD_BINARY")
