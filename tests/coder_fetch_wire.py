#!/usr/bin/env python3
"""Paired physical wire proof for standalone fetch output formats."""
import gzip
import hashlib
import json
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import coder_file_tool_wire as filewire
import benchmark_parity as bp
import tui_agent_subprocess as base


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


HTML_PAGE = '<html><head><title>T</title><style>x</style><script>bad</script></head><body><h1>Heading</h1><p>Hello <a href="https://example.test">link</a></p><ul><li>one</li><li>two</li></ul></body></html>'


class FetchHandler(filewire.FileToolHandler):
    page_hits = []
    other_port = 0

    def do_GET(self):
        type(self).page_hits.append({"path": self.path, "host": self.headers.get("host", ""), "user_agent": self.headers.get("user-agent", ""), "authorization": self.headers.get("authorization", "")})
        if self.path.startswith("/foreign"):
            body = b"foreign ok"
            self.send_response(200)
            self.send_header("content-type", "text/plain; charset=utf-8")
        elif self.path.startswith("/html"):
            body = HTML_PAGE.encode()
            self.send_response(200)
            self.send_header("content-type", "text/html; charset=utf-8")
        elif self.path.startswith("/plain"):
            body = b"plain text\nsecond line\n"
            self.send_response(200)
            self.send_header("content-type", "text/plain; charset=utf-8")
        elif self.path.startswith("/redir"):
            self.send_response(302)
            self.send_header("location", "/html")
            self.send_header("content-length", "0")
            self.end_headers()
            return
        elif self.path.startswith("/loop"):
            self.send_response(302)
            self.send_header("location", "/loop")
            self.send_header("content-length", "0")
            self.end_headers()
            return
        elif self.path.startswith("/nolocation"):
            self.send_response(302)
            self.send_header("content-type", "text/plain")
            body = b"redirect without location"
        elif self.path.startswith("/big"):
            body = (b"abcdefghij " * 10000)
            self.send_response(200)
            self.send_header("content-type", "text/plain; charset=utf-8")
        elif self.path.startswith("/slowhead"):
            time.sleep(2)
            body = b"slow"
            self.send_response(200)
            self.send_header("content-type", "text/plain")
        elif self.path.startswith("/gzip"):
            body = gzip.compress(b"gzip plain text\n")
            self.send_response(200)
            self.send_header("content-type", "text/plain; charset=utf-8")
            self.send_header("content-encoding", "gzip")
        elif self.path.startswith("/secrets"):
            body = b"""anthropic sk-ant-abcdefghijklmnopqrstuvwxyz
openai sk-abcdefghijklmnopqrstuvwxyz
github ghp_abcdefghijklmnopqrstuvwxyzabcdefghij
gitlab glpat-abcdefghijklmnopqrst
slack xoxb-1234567890-abcdefghij
google AIzaSyabcdefghijklmnopqrstuvwxyz123456789
stripe sk_live_abcdefghijklmnop
huggingface hf_abcdefghijklmnopqrstuvwxyzabcd
jwt eyJabcdefghijkl.eyJabcdefghijkl.abcdefghijkl
url https://user:password123@example.com/path
bearer Authorization: Bearer abcdefghijklmnop
generic api_key=supersecret123
""" + (
                "aws AKIA" + "ABCDEFGHIJKLMNOP" + "\n"
                + "npm npm_" + "abcdefghijklmnopqrstuvwxyzabcdefghij" + "\n"
                + "pypi pypi-AgEIcHlwaS5vcmc" + "abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwx" + "\n"
                + "sendgrid SG." + "abcdefghijklmnopqrstuv" + "." + "abcdefghijklmnopqrstuvwxyzabcdefghijklmnopq" + "\n"
                + "digitalocean dop_v1_" + "0123456789abcdef" * 4 + "\n"
                + "groq gsk_" + "abcdefghijklmnopqrstuvwxyzabcdefghijklmn" + "\n"
                + "xai xai-" + "abcdefghijklmnopqrstuvwxyzabcdefghijklmn" + "\n"
                + "replicate r8_" + "abcdefghijklmnopqrstuvwxyzabcd" + "\n"
                + "shopify shpat_" + "0123456789abcdef" * 2 + "\n"
                + "linear lin_api_" + "abcdefghijklmnopqrstuvwxyzabcdefghijklmn" + "\n"
                + "basic Authorization: Basic YWJjZGVmZ2hpams=\n"
                + "docker {\"auth\":\"YWJjZGVmZ2hpams=\"}\n"
                + "netrc machine service.test login user password netrcpass123\n"
                + "url2 https://user:password123@service.test/path\n"
                + "pem -----BEGIN PRIVATE KEY-----\n"
                + "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/=\n"
                + "-----END PRIVATE KEY-----\n"
            ).encode()
            self.send_response(200)
            self.send_header("content-type", "text/plain; charset=utf-8")
        elif self.path.startswith("/gzipbig"):
            rnd = random.Random(377)
            raw = bytes(33 + rnd.randrange(94) for _ in range(160000))
            body = gzip.compress(raw)
            self.send_response(200)
            self.send_header("content-type", "text/plain; charset=utf-8")
            self.send_header("content-encoding", "gzip")
        elif self.path.startswith("/badgzip"):
            body = b"notgzip"
            self.send_response(200)
            self.send_header("content-type", "text/plain")
            self.send_header("content-encoding", "gzip")
        elif self.path.startswith("/trungzip"):
            body = gzip.compress(b"truncated gzip text")[:12]
            self.send_response(200)
            self.send_header("content-type", "text/plain")
            self.send_header("content-encoding", "gzip")
        elif self.path.startswith("/badcrc"):
            body = bytearray(gzip.compress(b"bad crc text"))
            body[-5] ^= 1
            body = bytes(body)
            self.send_response(200)
            self.send_header("content-type", "text/plain")
            self.send_header("content-encoding", "gzip")
        elif self.path.startswith("/invalid"):
            body = b"bad\xffutf8"
            self.send_response(200)
            self.send_header("content-type", "text/plain")
        elif self.path.startswith("/status"):
            body = b"nope"
            self.send_response(500)
            self.send_header("content-type", "text/plain")
        else:
            body = b"missing"
            self.send_response(404)
            self.send_header("content-type", "text/plain")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_side(binary, side_root, port, yolo):
    import os
    base = side_root
    base.mkdir(parents=True)
    project = bp.make_project(base, port)
    (project / "a.txt").write_text("alpha\nbeta\ngamma\n")
    data = base / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update({
        "CRUSH_DISABLE_METRICS": "1",
        "CRUSH_DISABLE_PROVIDER_AUTO_UPDATE": "1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    command = [binary, "--cwd", str(project), "--data-dir", str(data)]
    if yolo:
        command.append("--yolo")
    command += ["run", "-q", "x"]
    before = len(FetchHandler.chat_payloads)
    proc = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    payloads = [payload for payload in FetchHandler.chat_payloads[before:] if payload.get("tools")]
    return proc, payloads, project, data


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: coder_fetch_wire.py UPSTREAM_BINARY BLOOD_BINARY")
    upstream_bin, blood_bin = sys.argv[1:3]
    root = pathlib.Path(tempfile.mkdtemp(prefix="crush-fetch-wire-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), FetchHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    foreign_server = ThreadingHTTPServer(("127.0.0.1", 0), FetchHandler)
    foreign_server.daemon_threads = True
    threading.Thread(target=foreign_server.serve_forever, daemon=True).start()
    FetchHandler.other_port = foreign_server.server_port

    def url(path):
        return f"http://127.0.0.1:{server.server_port}{path}"

    cases = [
        {"name": "markdown_html", "args": {"url": url("/html"), "format": "markdown"}},
        {"name": "text_html", "args": {"url": url("/html"), "format": "text"}},
        {"name": "html_html", "args": {"url": url("/html"), "format": "html"}},
        {"name": "markdown_plain", "args": {"url": url("/plain"), "format": "markdown"}},
        {"name": "text_plain", "args": {"url": url("/plain"), "format": "text"}},
        {"name": "status_500", "args": {"url": url("/status"), "format": "markdown"}},
        {"name": "invalid_utf8", "args": {"url": url("/invalid"), "format": "markdown"}},
        {"name": "redirect_html", "args": {"url": url("/redir"), "format": "markdown"}},
        {"name": "redirect_absolute", "args": {"url": url("/redirabs"), "format": "markdown"}},
        {"name": "redirect_cross_origin", "args": {"url": url("/redircross"), "format": "markdown"}},
        {"name": "redirect_userinfo", "args": {"url": url("/rediruserinfo"), "format": "markdown"}},
        {"name": "redirect_query", "args": {"url": url("/redirquery"), "format": "markdown"}},
        {"name": "redirect_dotdot", "args": {"url": url("/dir/start"), "format": "markdown"}},
        {"name": "redirect_fragment", "args": {"url": url("/redirfragment"), "format": "markdown"}},
        {"name": "big_plain_markdown", "args": {"url": url("/big"), "format": "markdown"}},
        {"name": "timeout_one", "args": {"url": url("/slowhead"), "format": "markdown", "timeout": 1}},
        {"name": "redirect_loop", "args": {"url": url("/loop"), "format": "markdown"}},
        {"name": "redirect_no_location", "args": {"url": url("/nolocation"), "format": "markdown"}},
        {"name": "malformed_port", "args": {"url": "http://127.0.0.1:bad/x", "format": "markdown"}},
        {"name": "malformed_escape", "args": {"url": url("/bad%zz"), "format": "markdown"}},
        {"name": "gzip_plain", "args": {"url": url("/gzip"), "format": "markdown"}},
        {"name": "gzip_bad_magic", "args": {"url": url("/badgzip"), "format": "markdown"}},
        {"name": "gzip_truncated", "args": {"url": url("/trungzip"), "format": "markdown"}},
        {"name": "gzip_bad_crc", "args": {"url": url("/badcrc"), "format": "markdown"}},
        {"name": "gzip_big_cap", "args": {"url": url("/gzipbig"), "format": "markdown"}},
        {"name": "secret_redaction", "args": {"url": url("/secrets"), "format": "markdown"}},
    ]
    results = {}
    try:
        for case in cases:
            FetchHandler.chat_payloads = []
            FetchHandler.tool_chain = [("fetch", case["args"])]
            case_root = root / case["name"]
            FetchHandler.page_hits = []
            up_proc, up_payloads, up_project, up_data = run_side(upstream_bin, case_root / "up", server.server_port, True)
            up_hits = list(FetchHandler.page_hits)
            FetchHandler.page_hits = []
            blood_proc, blood_payloads, blood_project, blood_data = run_side(blood_bin, case_root / "bl", server.server_port, True)
            blood_hits = list(FetchHandler.page_hits)
            up_norm = [filewire.normalize_json(payload, up_project, up_data) for payload in up_payloads]
            blood_norm = [filewire.normalize_json(payload, blood_project, blood_data) for payload in blood_payloads]
            up_tool = next((m for payload in up_norm[1:] for m in payload.get("messages", []) if m.get("role") == "tool"), {})
            blood_tool = next((m for payload in blood_norm[1:] for m in payload.get("messages", []) if m.get("role") == "tool"), {})
            result = {
                "returncodes_equal_zero": up_proc.returncode == 0 and blood_proc.returncode == 0,
                "payload_count_exact": len(up_payloads) == 2 and len(blood_payloads) == 2,
                "upstream_payload_count": len(up_payloads),
                "blood_payload_count": len(blood_payloads),
                "upstream_stdout": up_proc.stdout[-1000:],
                "blood_stdout": blood_proc.stdout[-1000:],
                "upstream_first_tools": [t.get("function", {}).get("name") for t in (up_payloads[0].get("tools", []) if up_payloads else [])],
                "blood_first_tools": [t.get("function", {}).get("name") for t in (blood_payloads[0].get("tools", []) if blood_payloads else [])],
                "all_requests_exact": up_norm == blood_norm,
                "tool_results_exact": up_tool == blood_tool,
                "page_hits_exact": up_hits == blood_hits,
                "upstream_page_hits": up_hits,
                "blood_page_hits": blood_hits,
                "upstream_tool_result": up_tool,
                "blood_tool_result": blood_tool,
                "upstream_stderr": up_proc.stderr[-1000:],
                "blood_stderr": blood_proc.stderr[-1000:],
            }
            result["passed"] = all(value for key, value in result.items() if isinstance(value, bool))
            results[case["name"]] = result
    finally:
        server.shutdown()
        server.server_close()
        foreign_server.shutdown()
        foreign_server.server_close()
        shutil.rmtree(root, ignore_errors=True)

    structural = {f"{name}.{key}": value for name, result in results.items() for key, value in result.items() if isinstance(value, bool)}
    passed = all(structural.values())
    artifact = {
        "passed": passed,
        "upstream_binary": upstream_bin,
        "upstream_sha256": sha256(upstream_bin),
        "blood_binary": blood_bin,
        "blood_sha256": sha256(blood_bin),
        "cases": results,
        "structural": structural,
        "scope": "physical paired loopback proof at exact upstream SHA. Each case emits one fetch call in --yolo noninteractive mode, uses one local server for provider and page traffic, and compares complete decoded request sequences after normalizing only machine-specific project/data paths.",
        "known_gaps": [
            "measured simple HTML/text/status/UTF-8/redirect/oversized plaintext/one-second timeout/malformed-URL cases only; redirect downgrade/timeout races, exact token-boundary/redaction breadth, permissions UI, multi-member gzip breadth, and full goquery/html-to-markdown breadth remain open",
        ],
    }
    out = pathlib.Path(__file__).parent.parent / "docs" / "ux" / "coder-fetch-wire-proof-2026-12-31.json"
    out.write_text(json.dumps(artifact, indent=2) + "\n")
    print(json.dumps({"passed": passed, "failed": sorted(k for k, v in structural.items() if not v), "case_passed": {name: result["passed"] for name, result in results.items()}}))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
