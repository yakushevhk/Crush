#!/usr/bin/env python3
"""Paired upstream/Blood performance benchmark using deterministic loopback traffic."""
import argparse
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import select
import statistics
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import tui_agent_subprocess as base

CLK_TCK = os.sysconf(os.sysconf_names.get("SC_CLK_TCK", "SC_CLK_TCK"))


def now():
    return time.perf_counter()


def progress(message):
    print(f"[benchmark] {message}", file=sys.stderr, flush=True)


def percentile(values, pct):
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * pct / 100.0
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    frac = pos - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac


def summary(values):
    return {
        "n": len(values),
        "mean": statistics.mean(values) if values else None,
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "stdev": statistics.stdev(values) if len(values) > 1 else 0.0,
    }


def ratio_summary(numerator, denominator):
    out = {}
    for key in ("mean", "p50", "p95", "min", "max"):
        a = numerator.get(key)
        b = denominator.get(key)
        out[key] = (a / b) if a is not None and b not in (None, 0) else None
    return out


class BenchHandler(BaseHTTPRequestHandler):
    lock = threading.Lock()
    close_times = {}
    drop_attempts = {}
    retry_attempt_times = {}
    request_count = 0
    agent_count = 0
    request_models = []
    compaction_payloads = []
    chat_payloads = []
    tool_prompt_delays = {}
    hiddenstream_release = True

    def log_message(self, *args):
        pass

    def user_text(self, payload):
        raw = ""
        for message in reversed(payload.get("messages", [])):
            if message.get("role") != "user":
                continue
            content = message.get("content", "")
            if isinstance(content, str):
                raw = content
            elif isinstance(content, list):
                raw = "".join(part.get("text", "") for part in content if isinstance(part, dict))
            if raw:
                break
        # Legacy bootstrap builds wrapped project context into the user turn.
        # Upstream-shaped requests carry that context in the system prompt, so
        # ordinary user text is already plain here.
        return raw.strip()

    def send_headers(self):
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.end_headers()

    def write(self, text):
        self.wfile.write(text.encode())
        self.wfile.flush()

    def finish_payload(self, content, usage=True):
        chunks = [base.sse_chunk({"role": "assistant"})]
        if content:
            chunks.append(base.sse_chunk({"content": content}))
        chunks.append(base.sse_chunk({}, "stop"))
        if usage:
            chunks.append(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
        chunks.append("data: [DONE]\n\n")
        return "".join(chunks)

    def do_POST(self):
        type(self).request_count += 1
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length))
        with type(self).lock:
            type(self).request_models.append({
                "model": payload.get("model", ""),
                "has_tools": bool(payload.get("tools")),
                "tool_names": [tool.get("function", {}).get("name", "") for tool in payload.get("tools", []) if isinstance(tool, dict)],
                "system_has_plan_markers": "<!-- CRUSH_PLAN_READY -->" in "".join(str(message.get("content", "")) for message in payload.get("messages", []) if isinstance(message, dict) and message.get("role") == "system"),
            })
        has_tools = bool(payload.get("tools"))
        if has_tools:
            type(self).agent_count += 1
        text = self.user_text(payload)
        messages = payload.get("messages", [])
        with type(self).lock:
            type(self).chat_payloads.append(payload)
        if text.startswith("Write the checkpoint"):
            with type(self).lock:
                type(self).compaction_payloads.append(payload)
        # A tool continuation is distinguished by the latest wire message, not
        # by whether any earlier transcript entry was a tool result. Using `any`
        # makes every later first-step request look like a continuation after
        # the first tool use in a long session.
        has_tool_result = bool(messages and messages[-1].get("role") == "tool")
        try:
            if "partialfailcompact" in text:
                chunks = [base.sse_chunk({"role": "assistant"}), base.sse_chunk({"content": "compact-"}), 'data: {"bad"}\n\n']
                body = "".join(chunks).encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                for chunk in chunks:
                    self.wfile.write(chunk.encode())
                    self.wfile.flush()
                    time.sleep(0.25)
                return
            if "failcompact" in text:
                self.send_response(400)
                self.send_header("content-type", "application/json")
                body = json.dumps({"error": {"message": "synthetic checkpoint failure", "type": "invalid_request_error"}}).encode()
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if "slowcompact" in text:
                chunks = [base.sse_chunk({"role": "assistant"})]
                for piece in ("compact-", "tok", "en"):
                    chunks.append(base.sse_chunk({"content": piece}))
                chunks.append(base.sse_chunk({}, "stop"))
                chunks.append(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
                chunks.append("data: [DONE]\n\n")
                body = "".join(chunks).encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                time.sleep(0.6)
                sent = 0
                for chunk in chunks:
                    encoded = chunk.encode()
                    self.wfile.write(encoded)
                    self.wfile.flush()
                    sent += len(encoded)
                    time.sleep(0.65)
                return
            if text.startswith("Write a compaction summary") or text.startswith("Write the checkpoint"):
                body = self.finish_payload("compact-token").encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if not has_tools:
                title_delay = getattr(type(self), 'title_delay', 0.0)
                if title_delay:
                    time.sleep(title_delay)
                body = self.finish_payload("synthetic-title").encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if text.startswith("drop-"):
                key = text.strip()
                with type(self).lock:
                    attempts = type(self).drop_attempts.get(key, 0) + 1
                    type(self).drop_attempts[key] = attempts
                if attempts == 1:
                    # Close without any response bytes. This audits client error
                    # and reconnect/retry behavior without using external network.
                    self.close_connection = True
                    return
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": f"reconnect-token-{key}"}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("hang_"):
                key = text.strip()
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                started = time.time()
                while time.time() - started < 3:
                    try:
                        self.write(": ping\n\n")
                    except OSError:
                        with type(self).lock:
                            type(self).close_times[key] = time.perf_counter()
                        return
                    try:
                        readable, _, _ = select.select([self.connection], [], [], 0)
                        if readable and self.connection.recv(1) == b"":
                            with type(self).lock:
                                type(self).close_times[key] = time.perf_counter()
                            return
                    except (OSError, ValueError):
                        with type(self).lock:
                            type(self).close_times[key] = time.perf_counter()
                        return
                    time.sleep(0.01)
                return
            if text.startswith("rate_"):
                parts = text.strip().split("_")
                rate = int(parts[1])
                count = int(parts[2])
                index = parts[3]
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                for item in range(count):
                    piece = f"rate-token-{index}" if item == count - 1 else "x"
                    self.write(base.sse_chunk({"content": piece}))
                    if rate > 0 and item + 1 < count:
                        time.sleep(1.0 / rate)
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": count, "total_tokens": count + 4}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("retryhang"):
                key = text.strip()
                with type(self).lock:
                    attempts = type(self).drop_attempts.get(key, 0) + 1
                    type(self).drop_attempts[key] = attempts
                if attempts == 1:
                    body = b"retry later"
                    self.send_response(503)
                    self.send_header("content-type", "text/plain")
                    self.send_header("content-length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                started = time.time()
                while time.time() - started < 3:
                    try:
                        self.write(": ping\n\n")
                    except OSError:
                        return
                    time.sleep(0.05)
                return
            if text.startswith("retryafter"):
                key = text.strip()
                now = time.perf_counter()
                with type(self).lock:
                    type(self).retry_attempt_times.setdefault(key, []).append(now)
                    attempts = len(type(self).retry_attempt_times[key])
                if attempts == 1:
                    body = b"rate limited"
                    self.send_response(503)
                    self.send_header("content-type", "text/plain")
                    self.send_header("retry-after-ms", "120")
                    self.send_header("content-length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = self.finish_payload("retry after ok").encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if text.startswith("openpartial"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": "# Heading\n\nPartial **bold** response with unicode ☃"}))
                started = time.time()
                while time.time() - started < 3:
                    try:
                        self.write(": ping\n\n")
                    except OSError:
                        return
                    time.sleep(0.05)
                return
            if text.startswith("planopen"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": "<!-- CRUSH_PLAN_START -->\n\n# Plan\n\n## Critical Files\n\n- src/example.py"}))
                started = time.time()
                while time.time() - started < 3:
                    try:
                        self.write(": ping\n\n")
                    except OSError:
                        return
                    time.sleep(0.05)
                return
            if text.startswith("planready"):
                content = "<!-- CRUSH_PLAN_START -->\n\n# Plan\n\n## Critical Files\n\n- src/example.py\n\nImplementation steps are deterministic.\n\n<!-- CRUSH_PLAN_READY -->"
                body = self.finish_payload(content).encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if text.startswith("cutfill"):
                body = self.finish_payload("cutfill-response").encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if text.startswith("hiddenstream"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": "hidden-alpha-one "}))
                time.sleep(1.5)
                self.write(base.sse_chunk({"content": "hidden-alpha-two "}))
                if type(self).hiddenstream_release:
                    time.sleep(2.5)
                else:
                    while not type(self).hiddenstream_release:
                        time.sleep(0.05)
                self.write(base.sse_chunk({"content": "hidden-alpha-three "}))
                time.sleep(1.5)
                self.write(base.sse_chunk({"content": "hidden-alpha-final"}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 8, "total_tokens": 12}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("stream"):
                index = text.strip().replace("stream", "") or "0"
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                time.sleep(0.04)
                self.write(base.sse_chunk({"content": f"stream-token-{index}"}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("prunebig") and not has_tool_result:
                index = text.strip().replace("prunebig", "") or "0"
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                args = json.dumps({"description": "large deterministic pruning fixture", "command": "python3 -c 'print(\"x\"*3800,end=\"\")'"})
                first = {"id": f"prunecall_{index}", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
                self.write(base.sse_chunk({"tool_calls": [first]}))
                piece = {"index": 0, "function": {"arguments": args}}
                self.write(base.sse_chunk({"tool_calls": [piece]}))
                self.write(base.sse_chunk({}, "tool_calls"))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("toolcancel") and not has_tool_result:
                index = text.strip().replace("toolcancel", "") or "0"
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                args = json.dumps({"description": "benchmark cancellable bash", "command": "sleep 3"})
                first = {"id": f"cancelcall_{index}", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
                self.write(base.sse_chunk({"tool_calls": [first]}))
                piece = {"index": 0, "function": {"arguments": args}}
                self.write(base.sse_chunk({"tool_calls": [piece]}))
                self.write(base.sse_chunk({}, "tool_calls"))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("toolhiddenlive") and not has_tool_result:
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                args = json.dumps({"description": "benchmark hidden live bash", "command": "echo one; sleep 5; echo two; sleep 2"})
                first = {"id": "hiddencall_livealpha", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
                self.write(base.sse_chunk({"tool_calls": [first]}))
                piece = {"index": 0, "function": {"arguments": args}}
                self.write(base.sse_chunk({"tool_calls": [piece]}))
                self.write(base.sse_chunk({}, "tool_calls"))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("toolhiddensess") and not has_tool_result:
                suffix = text.strip().replace("toolhiddensess", "")
                delay = type(self).tool_prompt_delays.get(text.strip(), 0)
                if delay:
                    time.sleep(delay)
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                command = "sleep 14" if suffix == "alpha" else "sleep 6"
                args = json.dumps({"description": f"benchmark hidden session {suffix}", "command": command})
                first = {"id": f"hiddencall_sess{suffix}", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
                self.write(base.sse_chunk({"tool_calls": [first]}))
                piece = {"index": 0, "function": {"arguments": args}}
                self.write(base.sse_chunk({"tool_calls": [piece]}))
                self.write(base.sse_chunk({}, "tool_calls"))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("toolhiddenrepeat") and not has_tool_result:
                delay = type(self).tool_prompt_delays.get(text.strip(), 0)
                if delay:
                    time.sleep(delay)
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                args = json.dumps({"description": "benchmark hidden repeat bash", "command": "sleep 10"})
                first = {"id": "hiddencall_repeatalpha", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
                self.write(base.sse_chunk({"tool_calls": [first]}))
                piece = {"index": 0, "function": {"arguments": args}}
                self.write(base.sse_chunk({"tool_calls": [piece]}))
                self.write(base.sse_chunk({}, "tool_calls"))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("toolhiddenout") and not has_tool_result:
                delay = type(self).tool_prompt_delays.get(text.strip(), 0)
                if delay:
                    time.sleep(delay)
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                args = json.dumps({"description": "benchmark hidden output bash", "command": "echo hidden-output; sleep 6"})
                first = {"id": "hiddencall_outalpha", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
                self.write(base.sse_chunk({"tool_calls": [first]}))
                piece = {"index": 0, "function": {"arguments": args}}
                self.write(base.sse_chunk({"tool_calls": [piece]}))
                self.write(base.sse_chunk({}, "tool_calls"))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("toolhiddenseq") and not has_tool_result:
                delay = type(self).tool_prompt_delays.get(text.strip(), 0)
                if delay:
                    time.sleep(delay)
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                args = json.dumps({"description": "benchmark hidden sequence one", "command": "sleep 2"})
                first = {"id": "hiddencall_seqone", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
                self.write(base.sse_chunk({"tool_calls": [first]}))
                piece = {"index": 0, "function": {"arguments": args}}
                self.write(base.sse_chunk({"tool_calls": [piece]}))
                self.write(base.sse_chunk({}, "tool_calls"))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("toolhidden") and not has_tool_result:
                delay = type(self).tool_prompt_delays.get(text.strip(), 0)
                if delay:
                    time.sleep(delay)
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                args = json.dumps({"description": "benchmark hidden bash", "command": "sleep 6"})
                first = {"id": "hiddencall_alpha", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
                self.write(base.sse_chunk({"tool_calls": [first]}))
                piece = {"index": 0, "function": {"arguments": args}}
                self.write(base.sse_chunk({"tool_calls": [piece]}))
                self.write(base.sse_chunk({}, "tool_calls"))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("tool") and not has_tool_result:
                index = text.strip().replace("tool", "") or "0"
                delay = type(self).tool_prompt_delays.get(text.strip(), 0)
                if delay:
                    time.sleep(delay)
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                args = json.dumps({"description": "benchmark permission tool", "command": f"printf tool-complete-{index}"})
                first = {"id": f"call_{index}", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
                self.write(base.sse_chunk({"tool_calls": [first]}))
                piece = {"index": 0, "function": {"arguments": args}}
                self.write(base.sse_chunk({"tool_calls": [piece]}))
                self.write(base.sse_chunk({}, "tool_calls"))
                self.write("data: [DONE]\n\n")
                return
            if has_tool_result:
                encoded_payload = json.dumps(payload)
                if "hiddencall_seqone" in encoded_payload and "hiddencall_seqtwo" not in encoded_payload:
                    self.send_headers()
                    self.write(base.sse_chunk({"role": "assistant"}))
                    args = json.dumps({"description": "benchmark hidden sequence two", "command": "sleep 6"})
                    first = {"id": "hiddencall_seqtwo", "type": "function", "index": 0, "function": {"name": "bash", "arguments": ""}}
                    self.write(base.sse_chunk({"tool_calls": [first]}))
                    piece = {"index": 0, "function": {"arguments": args}}
                    self.write(base.sse_chunk({"tool_calls": [piece]}))
                    self.write(base.sse_chunk({}, "tool_calls"))
                    self.write("data: [DONE]\n\n")
                    return
                token = "tool-final"
                # Use the newest occurrence in the serialized transcript. Earlier
                # turns remain embedded in the request history, so the first regex
                # match can belong to an old tool call rather than the continuation
                # currently being answered.
                cancel_matches = re.findall(r"cancelcall_([A-Za-z0-9_-]+)", json.dumps(payload))
                if cancel_matches:
                    token = "cancel-final-" + cancel_matches[-1]
                for hidden_suffix in ("alpha", "gamma"):
                    if f"hiddencall_sess{hidden_suffix}" in encoded_payload:
                        token = f"hidden-final-{hidden_suffix}"
                if "hiddencall_repeatalpha" in encoded_payload:
                    token = "hidden-final-repeat-alpha"
                if "hiddencall_outalpha" in json.dumps(payload):
                    delay = type(self).tool_prompt_delays.get("hidden-final-out-alpha", 0)
                    if delay:
                        time.sleep(delay)
                    token = "hidden-final-out-alpha"
                if "hiddencall_livealpha" in json.dumps(payload):
                    token = "hidden-final-live-alpha"
                if "hiddencall_alpha" in json.dumps(payload):
                    delay = type(self).tool_prompt_delays.get("hidden-final-alpha", 0)
                    if delay:
                        time.sleep(delay)
                    token = "hidden-final-alpha"
                if "hiddencall_seqtwo" in encoded_payload:
                    delay = type(self).tool_prompt_delays.get("hidden-final-seq", 0)
                    if delay:
                        time.sleep(delay)
                    token = "hidden-final-seq"
                matches = re.findall(r"tool-complete-([A-Za-z0-9_-]+)", json.dumps(payload))
                if matches:
                    token = "tool-final-" + matches[-1]
                body = self.finish_payload(token).encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if text.startswith("markdown_mouse"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": "Paragraph **bold** and `code` plus [link](https://example.com).\n\n- item one\n- item two\n\n> quote line\n\n"}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 12, "total_tokens": 16}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("markdown_wrap_mouse"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": "Alpha **bold** and `code` plus [link](https://example.com) then gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon.\n\n"}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 24, "total_tokens": 28}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("markdown_scroll_mouse"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                paragraphs = []
                for label in ("Alpha", "Beta", "Gamma", "Delta", "Zeta"):
                    paragraphs.append(label + " **bold** and `code` plus [link](https://example.com) then gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon.")
                self.write(base.sse_chunk({"content": "\n\n".join(paragraphs) + "\n\n"}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 90, "total_tokens": 94}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("multi_a"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                for piece in ("aaa000\n\n", "aaa001\n\n", "aaa002\n\n"):
                    self.write(base.sse_chunk({"content": piece}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("multi_b"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": "bbb000\n\n"}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("words_"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                for piece in ("alpha beta gamma\n\n", "line001\n\n", "line002\n\n", "line003\n\n", "line004\n\n", "line005\n\n"):
                    self.write(base.sse_chunk({"content": piece}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 6, "total_tokens": 10}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("userwrap"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": "user wrap seen\n\n"}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("wrap_alpha"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon\n\n"}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 21, "total_tokens": 25}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("wrap_hard"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n\n"}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("headings"):
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                self.write(base.sse_chunk({"content": "# Hone\n\n## Htwo\n\n### Hthree\n\n#### Hfour\n\n##### Hfive\n\n###### Hsix\n\n"}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": 6, "total_tokens": 10}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("lines_"):
                count = int(text.strip().split("_")[1])
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                for item in range(count):
                    piece = f"line{item:03d}\n\n"
                    self.write(base.sse_chunk({"content": piece}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": count, "total_tokens": count + 4}))
                self.write("data: [DONE]\n\n")
                return
            if text.startswith("big_"):
                parts = text.strip().split("_")
                count = int(parts[1])
                index = parts[2]
                self.send_headers()
                self.write(base.sse_chunk({"role": "assistant"}))
                for item in range(count):
                    piece = f"big-token-{index}" if item == count - 1 else ("x\n" if item % 80 == 79 else "x")
                    self.write(base.sse_chunk({"content": piece}))
                self.write(base.sse_chunk({}, "stop"))
                self.write(base.sse_chunk({}, usage={"prompt_tokens": 4, "completion_tokens": count, "total_tokens": count + 4}))
                self.write("data: [DONE]\n\n")
                return
            body = self.finish_payload(f"bench-response-{text.strip() or 'empty'}").encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return


def ssl_error_tuple():
    try:
        import ssl
        return (ssl.SSLError,)
    except Exception:
        return (OSError,)


def tmux(*args):
    return subprocess.run(["tmux", *map(str, args)], capture_output=True, text=True)


def capture(session):
    result = tmux("capture-pane", "-t", session, "-p")
    return result.stdout


def send(session, *keys):
    return subprocess.run(["tmux", "send-keys", "-t", session, *map(str, keys)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_text(session, needle, timeout=5.0):
    start = now()
    deadline = start + timeout
    polls = 0
    while now() < deadline:
        polls += 1
        text = capture(session)
        joined = "".join(line.rstrip() for line in text.splitlines())
        if needle in text or needle in joined:
            return True, now() - start, polls
        time.sleep(0.002)
    return False, now() - start, polls




def wait_token(session, needle, timeout=5.0):
    """Wait for a stream token even when terminal wrapping splits it across rows.

    Whitespace is removed because both renderers wrap long unbroken assistant
    text without inserting logical characters; sidebar content occupies the
    same captured rows. The token strings are unique enough that whitespace
    removal cannot create a false positive in this fixture.
    """
    start = now()
    deadline = start + timeout
    polls = 0
    compact_needle = "".join(str(needle).split())
    while now() < deadline:
        text = capture(session)
        polls += 1
        if compact_needle in "".join(text.split()):
            return True, now() - start, polls
        time.sleep(0.02)
    text = capture(session)
    polls += 1
    return compact_needle in "".join(text.split()), now() - start, polls


def wait_idle(session, timeout=5.0):
    start = now()
    time.sleep(0.1)
    while now() - start < timeout:
        if "esc cancel" not in capture(session):
            return True, now() - start
        time.sleep(0.005)
    return False, now() - start


def kill(session):
    subprocess.run(["tmux", "kill-session", "-t", session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def proc_stats(pid):
    try:
        stat = pathlib.Path(f"/proc/{pid}/stat").read_text()
        after = stat[stat.rfind(")") + 2:].split()
        status = pathlib.Path(f"/proc/{pid}/status").read_text()
        rss_kb = 0
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                rss_kb = int(line.split()[1])
        parents = {}
        for proc in pathlib.Path("/proc").iterdir():
            if not proc.name.isdigit():
                continue
            try:
                other = (proc / "stat").read_text()
                ppid = int(other[other.rfind(")") + 2:].split()[1])
                parents[int(proc.name)] = ppid
            except Exception:
                pass
        children = set()
        frontier = [pid]
        while frontier:
            current = frontier.pop()
            for child, ppid in parents.items():
                if ppid == current and child not in children:
                    children.add(child)
                    frontier.append(child)
        return {
            "pid": pid,
            "utime_ticks": int(after[11]),
            "stime_ticks": int(after[12]),
            "cpu_ticks": int(after[11]) + int(after[12]),
            "threads": int(after[17]),
            "rss_kb": rss_kb,
            "children": len(children),
        }
    except (FileNotFoundError, ProcessLookupError, IndexError, ValueError):
        return None


def launch(binary, side, project, data, width, height, unique, global_data=None, extra_args="", extra_env="", start_delay=0):
    session = f"bench-{side}-{unique}-{os.getpid()}"
    pidfile = pathlib.Path(f"/tmp/{session}.pid")
    try:
        pidfile.unlink()
    except FileNotFoundError:
        pass
    if side == "upstream":
        env = "TERM=xterm-256color CRUSH_DISABLE_METRICS=1 CRUSH_DISABLE_PROVIDER_AUTO_UPDATE=1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost"
        args = f"{shlex.quote(str(binary))} --cwd {shlex.quote(str(project))} --data-dir {shlex.quote(str(data))}"
    else:
        env = "TERM=xterm-256color CRUSH_TUI=1"
        args = f"{shlex.quote(str(binary))} --cwd {shlex.quote(str(project))} --data-dir {shlex.quote(str(data))} --normal interactive"
    if extra_args:
        args += " " + extra_args
    if global_data is not None:
        pathlib.Path(global_data).mkdir(parents=True, exist_ok=True)
        env += f" CRUSH_GLOBAL_DATA={shlex.quote(str(global_data))}"
    if extra_env:
        env += " " + extra_env
    delay = f"sleep {start_delay} && " if start_delay else ""
    command = f"cd {shlex.quote(str(project))} && echo $$ > {shlex.quote(str(pidfile))} && {delay}exec env {env} {args}"
    result = tmux("new-session", "-d", "-s", session, "-x", width, "-y", height, command)
    if result.returncode != 0 and "server exited unexpectedly" in result.stderr:
        time.sleep(0.08)
        result = tmux("new-session", "-d", "-s", session, "-x", width, "-y", height, command)
    if result.returncode != 0:
        raise RuntimeError(result.stderr)
    pid = None
    deadline = time.time() + 2
    while time.time() < deadline:
        try:
            pid = int(pidfile.read_text().strip())
            break
        except (FileNotFoundError, ValueError):
            time.sleep(0.01)
    return session, pid


def advise_binary_cold_cache(binary):
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        fd = os.open(binary, os.O_RDONLY)
        try:
            return libc.posix_fadvise(fd, 0, 0, 4) == 0
        finally:
            os.close(fd)
    except Exception:
        return False


def measure_startup(binary, side, project, root, width, height, iteration, cold):
    cold_cache_advised = advise_binary_cold_cache(binary) if cold else False
    data = root / f"data-{side}-{iteration}-{'cold' if cold else 'warm'}"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True)
    session = pid = None
    try:
        start = now()
        session, pid = launch(binary, side, project, data, width, height, f"s{iteration}{side}")
        found, elapsed, polls = wait_text(session, "NORMAL", timeout=5)
        return {
            "side": side,
            "cold": cold,
            "iteration": iteration,
            "passed": found,
            "startup_ms": elapsed * 1000,
            "polls": polls,
            "pid": pid,
        }
    finally:
        if session:
            kill(session)


def measure_idle(binary, side, project, root, width, height):
    data = root / f"idle-{side}"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True)
    session, pid = launch(binary, side, project, data, width, height, f"idle{side}")
    try:
        found, _, _ = wait_text(session, "NORMAL", timeout=5)
        if not found or pid is None:
            return {"passed": False}
        time.sleep(0.7)
        first = proc_stats(pid)
        time.sleep(1.0)
        second = proc_stats(pid)
        if not first or not second:
            return {"passed": False}
        cpu_seconds = (second["cpu_ticks"] - first["cpu_ticks"]) / CLK_TCK
        return {
            "passed": True,
            "idle_cpu_percent": cpu_seconds * 100.0,
            "idle_cpu_seconds_in_one_second": cpu_seconds,
            "rss_kb": second["rss_kb"],
            "threads": second["threads"],
            "children": second["children"],
        }
    finally:
        kill(session)


def measure_input_latency(sessions, repeats):
    out = {"upstream": [], "blood": []}
    chars = "ZXQJVKFLYBPGWUR"
    for index in range(repeats):
        order = ("upstream", "blood") if index % 2 == 0 else ("blood", "upstream")
        for side in order:
            session = sessions[side]
            send(session, "C-u")
            time.sleep(0.03)
            visible_before = capture(session)
            available = [candidate for candidate in chars if candidate not in visible_before]
            ch = available[index % len(available)] if available else chars[index % len(chars)]
            start = now()
            send(session, ch)
            found, elapsed, polls = wait_text(session, ch, timeout=2)
            if found:
                out[side].append(elapsed * 1000)
            else:
                out[side].append(None)
            send(session, "C-u")
            time.sleep(0.02)
    return out


def measure_streaming_ttft(sessions, repeats):
    out = {"upstream": [], "blood": []}
    for index in range(repeats):
        order = ("upstream", "blood") if index % 2 == 0 else ("blood", "upstream")
        for side in order:
            session = sessions[side]
            token = f"stream-token-{index}"
            send(session, f"stream{index}")
            time.sleep(0.02)
            start = now()
            send(session, "Enter")
            found, elapsed, polls = wait_token(session, token, timeout=5)
            if found:
                out[side].append(elapsed * 1000)
                wait_idle(session, timeout=5)
            else:
                out[side].append(None)
            time.sleep(0.06)
    return out


def measure_capture_overhead(sessions, repeats=20):
    out = {}
    for side, session in sessions.items():
        values = []
        for _ in range(repeats):
            start = now()
            capture(session)
            values.append((now() - start) * 1000)
        out[side] = summary(values)
        out[side]["raw_ms"] = values
    return out


def measure_behavior_equivalence(binary, side, project, root, width, height, handler):
    data = root / f"equivalence-{side}"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True)
    with handler.lock:
        before_requests = handler.request_count
        before_agent = handler.agent_count
    session, pid = launch(binary, side, project, data, width, height, f"eq{side}")
    checks = {}
    try:
        checks["startup"] = wait_text(session, "NORMAL", timeout=5)[0]
        type_prompt(session, "streamverify")
        checks["stream_token"] = wait_token(session, "stream-token-verify", timeout=5)[0]
        if checks["stream_token"]: wait_idle(session, timeout=5)
        type_prompt(session, "toolverify")
        checks["permission_visible"] = wait_text(session, "Allow", timeout=5)[0]
        if checks["permission_visible"]:
            time.sleep(1.0)
            send(session, "s")
            checks["tool_final"] = wait_token(session, "tool-final-verify", timeout=10)[0]
            if checks["tool_final"]: wait_idle(session, timeout=5)
        else:
            checks["tool_final"] = False
        type_prompt(session, "rate_10_5_verifyrate")
        checks["rate_token"] = wait_token(session, "rate-token-verifyrate", timeout=5)[0]
        if checks["rate_token"]: wait_idle(session, timeout=5)
        text = capture(session)
        joined = "".join(line.rstrip() for line in text.splitlines())
        visible_counts = {
            "stream_token": joined.count("stream-token-verify"),
            "tool_final": joined.count("tool-final-verify"),
            "rate_token": joined.count("rate-token-verifyrate"),
        }
        time.sleep(0.1)
        with handler.lock:
            requests = handler.request_count - before_requests
            agent_requests = handler.agent_count - before_agent
        return {
            "passed": all(checks.values()),
            "checks": checks,
            "visible_counts": visible_counts,
            "provider_request_count": requests,
            "provider_agent_request_count": agent_requests,
        }
    finally:
        kill(session)


def measure_bash_cancel(sessions, data_map, repeats):
    out = {"upstream": [], "blood": []}
    rows = {"upstream": [], "blood": []}
    for index in range(repeats):
        order = ("upstream", "blood") if index % 2 == 0 else ("blood", "upstream")
        for side in order:
            session = sessions[side]
            pid = data_map[side]["pid"]
            wait_idle(session, timeout=12)
            send(session, "C-u")
            time.sleep(0.02)
            send(session, f"toolcancel{index}")
            time.sleep(0.02)
            send(session, "Enter")
            pre = proc_stats(pid)
            if pre and pre["children"] != 0:
                out[side].append(None)
                rows[side].append({"index": index, "passed": False, "reason": "child process existed before row", "children_before": pre["children"]})
                continue
            busy, _ = wait_text(session, "esc cancel", timeout=3)[:2]
            if not busy:
                out[side].append(None)
                rows[side].append({"index": index, "passed": False, "reason": "busy indicator did not appear"})
                continue
            time.sleep(0.25)
            # Give the managed command a moment to start, then use upstream's
            # double-Escape gesture. Cancellation latency is measured to the
            # disappearance of the busy footer; child-process disappearance is
            # recorded separately as a cleanup audit because upstream's
            # embedded shell may execute this safe command without a child.
            child_started = False
            child_scan_start = now()
            while now() - child_scan_start < 0.2:
                stats = proc_stats(pid)
                if stats and stats["children"] > 0:
                    child_started = True
                    break
                time.sleep(0.005)
            send(session, "Escape")
            time.sleep(0.18)
            start = now()
            send(session, "Escape")
            child_gone_ms = None
            if child_started:
                deadline = start + 3
                while now() < deadline:
                    stats = proc_stats(pid)
                    if stats and stats["children"] == 0:
                        child_gone_ms = (now() - start) * 1000
                        break
                    time.sleep(0.005)
            idle, idle_elapsed = wait_idle(session, timeout=4)
            elapsed = idle_elapsed * 1000
            final_text = capture(session)
            final_token = f"cancel-final-{index}"
            completed_after_cancel = final_token in final_text or final_token in "".join(line.rstrip() for line in final_text.splitlines())
            interrupted_visible = "Tool call interrupted" in final_text
            cancellation_effective = idle and not completed_after_cancel
            out[side].append(elapsed if cancellation_effective else None)
            rows[side].append({
                "index": index,
                "passed": cancellation_effective,
                "elapsed_ms": elapsed if cancellation_effective else None,
                "child_started": child_started,
                "child_gone_ms": child_gone_ms,
                "interrupted_visible": interrupted_visible,
                "completed_after_cancel": completed_after_cancel,
                "reason": "" if cancellation_effective else "busy footer remained after double-Escape" if not idle else "completed reply appeared after cancellation",
            })
            time.sleep(0.04)
    return {"summary_ms": out, "rows": rows}


def measure_rates(sessions):
    specs = [(1, 20), (10, 100), (100, 500)]
    out = {}
    for rate, count in specs:
        side_rows = {}
        for side in ("upstream", "blood"):
            session = sessions[side]
            token = f"rate-token-{rate}"
            prompt = f"rate_{rate}_{count}_{rate}"
            send(session, "C-u")
            time.sleep(0.03)
            send(session, prompt)
            time.sleep(0.02)
            start = now()
            send(session, "Enter")
            timeout = max(8, count / rate + 4)
            found, elapsed, polls = wait_token(session, token, timeout=timeout)
            wait_idle(session, timeout=max(6, count / rate + 5))
            completed_wall = elapsed if found else None
            side_rows[side] = {
                "offered_events_per_second": rate,
                "events": count,
                "passed": found,
                "measurement_outcome": "completed" if found else "timeout_before_final_token",
                "wall_seconds": completed_wall,
                "observed_wait_seconds": elapsed,
                "timeout_seconds": timeout,
                "end_to_end_events_per_second": count / completed_wall if completed_wall and completed_wall > 0 else None,
                # If the final token did not arrive by the timeout, actual
                # sustained throughput is strictly below count/elapsed. Keep
                # that only as an upper bound; never report the timeout ceiling
                # as a measured completed rate.
                "upper_bound_events_per_second": None if found else count / elapsed if elapsed > 0 else None,
            }
        out[str(rate)] = side_rows
    return out


def measure_error_reconnect(sessions, handler, repeats):
    out = {"upstream": [], "blood": []}
    rows = {"upstream": [], "blood": []}
    for index in range(repeats):
        order = ("upstream", "blood") if index % 2 == 0 else ("blood", "upstream")
        for side in order:
            session = sessions[side]
            wait_idle(session, timeout=12)
            key = f"drop-{side}-{index}"
            token = f"reconnect-token-{key}"
            send(session, "C-u")
            time.sleep(0.02)
            send(session, key)
            time.sleep(0.02)
            start = now()
            send(session, "Enter")
            found, elapsed, polls = wait_text(session, token, timeout=6)
            if found:
                wait_idle(session, timeout=12)
                out[side].append(elapsed * 1000)
            else:
                out[side].append(None)
            with handler.lock:
                attempts = handler.drop_attempts.get(key, 0)
            rows[side].append({
                "index": index,
                "passed": found,
                "elapsed_ms": elapsed * 1000 if found else None,
                "provider_attempts": attempts,
                "outcome": "reconnected" if found and attempts >= 2 else "no_reconnect" if attempts == 1 else "timeout_or_unexpected_attempts" if not found else "unexpected_success_without_drop_retry",
            })
            time.sleep(0.04)
    return {"summary_ms": out, "rows": rows}


def measure_cancel(sessions, handler, repeats):
    out = {"upstream": [], "blood": []}
    rows = {"upstream": [], "blood": []}
    for index in range(repeats):
        order = ("upstream", "blood") if index % 2 == 0 else ("blood", "upstream")
        for side in order:
            session = sessions[side]
            key = f"hang_{side}_{index}"
            # Never cascade measurements into a busy/queued turn. The synthetic
            # hang is only three seconds, so even a failed cancellation drains
            # quickly and the next row remains independent.
            wait_idle(session, timeout=5)
            send(session, "C-u")
            time.sleep(0.02)
            send(session, key)
            time.sleep(0.02)
            send(session, "Enter")
            busy, busy_elapsed = wait_text(session, "esc cancel", timeout=3)[:2]
            if not busy:
                out[side].append(None)
                rows[side].append({"index": index, "passed": False, "reason": "busy indicator did not appear"})
                continue
            time.sleep(0.04)
            send(session, "Escape")
            time.sleep(0.18)
            start = now()
            send(session, "Escape")
            deadline = start + 3
            close = None
            while now() < deadline:
                with handler.lock:
                    if key in handler.close_times:
                        close = handler.close_times[key]
                        break
                time.sleep(0.005)
            idle, idle_elapsed = wait_idle(session, timeout=4)
            if close is not None:
                out[side].append(max(0.0, close - start) * 1000)
                rows[side].append({"index": index, "passed": True, "elapsed_ms": max(0.0, close - start) * 1000, "idle_after_ms": idle_elapsed * 1000})
            else:
                out[side].append(None)
                rows[side].append({"index": index, "passed": False, "reason": "provider connection close not observed", "idle": idle})
            time.sleep(0.04)
    return {"summary_ms": out, "rows": rows}


def type_prompt(session, prompt):
    send(session, "C-u")
    time.sleep(0.015)
    send(session, prompt)
    time.sleep(0.015)
    send(session, "Enter")


def sample_processes(pidbox, stop, result):
    peak_rss = 0
    peak_threads = 0
    peak_children = 0
    last = None
    while not stop.is_set():
        row = proc_stats(pidbox[0]) if pidbox[0] is not None else None
        if row:
            peak_rss = max(peak_rss, row["rss_kb"])
            peak_threads = max(peak_threads, row["threads"])
            peak_children = max(peak_children, row["children"])
            last = row
        time.sleep(0.1)
    result["peak_rss_kb"] = peak_rss
    result["peak_threads"] = peak_threads
    result["peak_children"] = peak_children
    result["last"] = last


def run_mixed_workload(binary, side, project, root, width, height, duration, handler):
    """Run a deterministic mixed interactive workload and sample process cost.

    Actions are paced as a user workflow: each model action completes before
    the next one, with think time padding each cycle. This intentionally
    exercises typing, streaming, larger streamed transcripts, bash permission,
    cancellation, resize, compaction, and restart/resume without relying on
    implementation-specific queue behavior.
    """
    data = root / f"workload-{side}"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True)
    session, pid = launch(binary, side, project, data, width, height, f"w{side}")
    pidbox = [pid]
    stop = threading.Event()
    sample = {}
    sampler = threading.Thread(target=sample_processes, args=(pidbox, stop, sample), daemon=True)
    resume_count = 0
    compact_count = 0
    try:
        found, _, _ = wait_text(session, "NORMAL", timeout=5)
        if not found or pid is None:
            return {"passed": False, "error": "TUI did not become usable"}
        sampler.start()
        start_stats = proc_stats(pidbox[0])
        start = now()
        end = start + duration
        failures = []
        failure_debug = {}
        turns = 0
        tool_turns = 0
        cancels = 0
        resizes = 0
        big_turns = 0
        memory_switch_rows = []
        cpu_carry_ticks = 0
        cpu_baseline_ticks = start_stats["cpu_ticks"] if start_stats else 0

        def complete_prompt(prompt, token, timeout=8):
            type_prompt(session, prompt)
            ok = wait_token(session, token, timeout=timeout)[0]
            if ok:
                wait_idle(session, timeout=5)
            return ok

        def record_failure(label):
            failures.append(label)
            failure_debug[label] = capture(session)[-3000:]

        def complete_big_prompt(prompt, timeout):
            # Large transcripts are a rendering stressor, not a visual-loss
            # gate: exact visible-count equality is already enforced before
            # timing. A terminal may legitimately stop following a very large
            # transcript across resize, so require completion/idle here.
            type_prompt(session, prompt)
            return wait_idle(session, timeout=timeout)

        ok = complete_big_prompt("big_1000_start", timeout=15)
        if ok:
            big_turns += 1
        else:
            record_failure("big_1000_start")

        halfway_big_sent = False
        index = 0
        while now() < end:
            index += 1
            cycle_start = now()
            if not halfway_big_sent and now() >= start + duration / 2:
                halfway_big_sent = True
                if complete_big_prompt("big_10000_mid", timeout=30):
                    big_turns += 1
                else:
                    record_failure("big_10000_mid")
            elif index % 17 == 0:
                token = f"tool-final-{index}"
                type_prompt(session, f"tool{index}")
                permitted = wait_text(session, "Allow", timeout=5)[0]
                if permitted:
                    time.sleep(1.0)
                    send(session, "a")
                    if wait_text(session, token, timeout=10)[0]:
                        wait_idle(session, timeout=5)
                        tool_turns += 1
                        turns += 1
                    else:
                        record_failure(f"tool-final{index}")
                else:
                    record_failure(f"tool-permission{index}")
            elif index % 13 == 0:
                key = f"hang_w{index}"
                type_prompt(session, key)
                time.sleep(0.12)
                send(session, "Escape")
                time.sleep(0.18)
                send(session, "Escape")
                time.sleep(0.18)
                cancels += 1
                turns += 1
            elif index % 7 == 0:
                token = f"rate-token-w{index}"
                if complete_prompt(f"rate_20_10_w{index}", token, timeout=6):
                    turns += 1
                else:
                    record_failure(f"rate{index}")
            else:
                token = f"stream-token-w{index}"
                if complete_prompt(f"streamw{index}", token, timeout=5):
                    turns += 1
                else:
                    record_failure(f"stream{index}")

            if index % 8 == 0:
                tmux("resize-window", "-t", session, "-x", 100 if index % 16 == 0 else width, "-y", height)
                resizes += 1
            if index % 30 == 0 and now() < end - 2:
                type_prompt(session, "/compact")
                # Upstream collects optional compaction instructions in a
                # dialog before starting the provider request. Submit that
                # dialog when it appears; implementations without the dialog
                # start compaction immediately. This keeps the user intent
                # identical without injecting text into a non-dialog editor.
                if wait_text(session, "Instructions", timeout=1.5)[0]:
                    send(session, "Enter")
                if wait_token(session, "compact-token", timeout=20)[0]:
                    # Upstream preview mode stages the checkpoint and asks the
                    # user to keep it before adoption. Accept that prompt when
                    # present; direct compaction implementations do not show it.
                    if wait_text(session, "Keep this checkpoint?", timeout=0.8)[0]:
                        send(session, "Enter")
                    compact_count += 1
                    wait_idle(session, timeout=5)
                else:
                    record_failure(f"compact{index}")
            if index % 45 == 0 and now() < end - 2:
                before = proc_stats(pidbox[0])
                if before:
                    cpu_carry_ticks += before["cpu_ticks"] - cpu_baseline_ticks
                kill(session)
                time.sleep(0.08)
                session, newpid = launch(binary, side, project, data, width, height, f"w{side}r{index}")
                pidbox[0] = newpid
                restarted_stats = proc_stats(pidbox[0])
                cpu_baseline_ticks = restarted_stats["cpu_ticks"] if restarted_stats else 0
                if wait_text(session, "NORMAL", timeout=5)[0]:
                    resume_count += 1
                    after = proc_stats(pidbox[0])
                    if before and after:
                        memory_switch_rows.append({"index": index, "before_close_rss_kb": before["rss_kb"], "after_resume_rss_kb": after["rss_kb"], "growth_kb": after["rss_kb"] - before["rss_kb"]})
                else:
                    record_failure(f"resume{index}")
            if index % 60 == 0 and now() < end - 1:
                before = proc_stats(pidbox[0])
                type_prompt(session, "/new")
                time.sleep(0.12)
                after = proc_stats(pidbox[0])
                if before and after:
                    memory_switch_rows.append({"index": index, "before_new_rss_kb": before["rss_kb"], "after_new_rss_kb": after["rss_kb"], "growth_kb": after["rss_kb"] - before["rss_kb"]})

            # Deterministic user think-time. A three-second floor makes the
            # thirty-minute workload mixed rather than a pure synthetic flood.
            floor = 3.0
            remaining = end - now()
            elapsed_cycle = now() - cycle_start
            if remaining > floor and elapsed_cycle < floor:
                time.sleep(min(floor - elapsed_cycle, remaining - 0.2))

        # Drain any in-flight final turn, then measure while the UI is still open.
        time.sleep(0.2)
        wall = now() - start
        end_stats = proc_stats(pidbox[0])
        stop.set()
        sampler.join(2)
        cpu_seconds = None
        if end_stats:
            cpu_seconds = (cpu_carry_ticks + end_stats["cpu_ticks"] - cpu_baseline_ticks) / CLK_TCK
        return {
            "passed": not failures,
            "requested_seconds": duration,
            "wall_seconds": wall,
            "completed_turns": turns,
            "tool_turns": tool_turns,
            "cancel_turns": cancels,
            "big_turns": big_turns,
            "compact_count": compact_count,
            "resume_count": resume_count,
            "resize_count": resizes,
            "failures": failures,
            "failure_debug_tail": failure_debug,
            "cpu_seconds": cpu_seconds,
            "cpu_percent_of_wall": (cpu_seconds / wall * 100.0) if cpu_seconds is not None and wall > 0 else None,
            "start_rss_kb": start_stats["rss_kb"] if start_stats else None,
            "end_rss_kb": end_stats["rss_kb"] if end_stats else None,
            "memory_growth_kb": (end_stats["rss_kb"] - start_stats["rss_kb"]) if start_stats and end_stats else None,
            "memory_switch_rows": memory_switch_rows,
            "peak_rss_kb": sample.get("peak_rss_kb"),
            "threads_end": end_stats["threads"] if end_stats else None,
            "peak_threads": sample.get("peak_threads"),
            "children_end": end_stats["children"] if end_stats else None,
            "peak_children": sample.get("peak_children"),
        }
    finally:
        stop.set()
        kill(session)


def memory_switch_summary(rows):
    growths = [row.get("growth_kb") for row in rows if row.get("growth_kb") is not None]
    if not growths:
        return {"status": "BLOCKED", "reason": "no session switch/new rows completed", "rows": rows}
    return {
        "status": "measured",
        "n": len(growths),
        "mean_growth_kb": statistics.mean(growths),
        "max_growth_kb": max(growths),
        "min_growth_kb": min(growths),
        "rows": rows,
    }


def workload_comparison(workload):
    if not isinstance(workload, dict) or "upstream" not in workload or "blood" not in workload:
        return {"status": "skipped"}
    up = workload["upstream"]
    blood = workload["blood"]
    def ratio(key):
        a = blood.get(key)
        b = up.get(key)
        return a / b if a is not None and b not in (None, 0) else None
    return {
        "status": "measured" if up.get("passed") and blood.get("passed") else "failed_or_incomplete",
        "cpu_seconds_ratio_blood_over_upstream": ratio("cpu_seconds"),
        "peak_rss_ratio_blood_over_upstream": ratio("peak_rss_kb"),
        "end_rss_ratio_blood_over_upstream": ratio("end_rss_kb"),
        "memory_growth_ratio_blood_over_upstream": ratio("memory_growth_kb"),
        "wall_ratio_blood_over_upstream": ratio("wall_seconds"),
        "completed_turns": {"upstream": up.get("completed_turns"), "blood": blood.get("completed_turns")},
        "failures": {"upstream": up.get("failures"), "blood": blood.get("failures")},
        "children_end": {"upstream": up.get("children_end"), "blood": blood.get("children_end")},
    }


def clean(values):
    return [x for x in values if x is not None and x == x]


def make_project(root, port):
    project = root / "project"
    project.mkdir(parents=True)
    (project / "AGENTS.md").write_text("# Synthetic benchmark fixture\n\nNo external data.\n")
    (project / "crush.json").write_text(json.dumps({
        "providers": {"local": {"type": "openai-compat", "base_url": f"http://127.0.0.1:{port}/v1", "api_key": "synthetic", "models": [{"id": "synthetic-model"}]}},
        "models": {"large": {"provider": "local", "model": "synthetic-model"}},
        "permissions": {"safe_commands": ["sleep 2", "sleep 3", "sleep 5", "sleep 6", "sleep 10", "sleep 12", "sleep 14"]},
    }))
    return project


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("upstream")
    parser.add_argument("blood")
    parser.add_argument("out_dir")
    parser.add_argument("--repeats", type=int, default=15)
    parser.add_argument("--width", type=int, default=120)
    parser.add_argument("--height", type=int, default=30)
    parser.add_argument("--workload-seconds", type=float, default=1800)
    parser.add_argument("--skip-workload", action="store_true")
    args = parser.parse_args()
    upstream_source = pathlib.Path(args.upstream).resolve()
    blood_source = pathlib.Path(args.blood).resolve()
    out_dir = pathlib.Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    # Freeze both executables before measurement. Callers may keep rebuilding
    # their normal development binary while the long mixed workload runs; the
    # benchmark must measure one exact immutable SHA-256 from start to finish.
    upstream = out_dir / "upstream-benchmark-binary"
    blood = out_dir / "blood-benchmark-binary"
    shutil.copy2(upstream_source, upstream)
    shutil.copy2(blood_source, blood)
    root = pathlib.Path(f"/tmp/crush-bench-{os.getpid()}")
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    BenchHandler.close_times = {}
    BenchHandler.drop_attempts = {}
    BenchHandler.request_count = 0
    BenchHandler.agent_count = 0
    BenchHandler.request_models = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), BenchHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    started_wall = now()
    try:
        project = make_project(root, server.server_port)
        behavior = {}
        for side in ("upstream", "blood"):
            progress(f"behavior equivalence {side}")
            behavior[side] = measure_behavior_equivalence(upstream if side == "upstream" else blood, side, project, root, args.width, args.height, BenchHandler)
        behavior_equivalent = (
            behavior["upstream"]["passed"]
            and behavior["blood"]["passed"]
            and behavior["upstream"]["visible_counts"] == behavior["blood"]["visible_counts"]
            and behavior["upstream"]["provider_request_count"] == behavior["blood"]["provider_request_count"]
            and behavior["upstream"]["provider_agent_request_count"] == behavior["blood"]["provider_agent_request_count"]
        )
        startup = {"upstream": [], "blood": []}
        cold = {"upstream": [], "blood": []}
        startup_rows = {"upstream": [], "blood": []}
        for iteration in range(args.repeats + 1):
            order = ("upstream", "blood") if iteration % 2 == 0 else ("blood", "upstream")
            for side in order:
                binary = upstream if side == "upstream" else blood
                label = "cold" if iteration == 0 else f"warm {iteration}/{args.repeats}"
                progress(f"startup {side} {label}")
                row = measure_startup(binary, side, project, root, args.width, args.height, iteration, iteration == 0)
                startup_rows[side].append(row)
                (cold if iteration == 0 else startup)[side].append(row["startup_ms"] if row["passed"] else None)

        idle = {side: measure_idle(upstream if side == "upstream" else blood, side, project, root, args.width, args.height) for side in ("upstream", "blood")}

        sessions = {}
        data_map = {}
        for side in ("upstream", "blood"):
            binary = upstream if side == "upstream" else blood
            data = root / f"interactive-{side}"
            data.mkdir(parents=True, exist_ok=True)
            session, pid = launch(binary, side, project, data, args.width, args.height, f"i{side}")
            found, _, _ = wait_text(session, "NORMAL", timeout=5)
            if not found:
                raise RuntimeError(f"{side} interactive benchmark TUI did not become usable")
            sessions[side] = session
            data_map[side] = {"data": str(data), "pid": pid}
        try:
            progress("capture overhead")
            capture_overhead = measure_capture_overhead(sessions)
            progress("input latency")
            input_lat = measure_input_latency(sessions, args.repeats)
            ttft = measure_streaming_ttft(sessions, args.repeats)
            progress("streaming rates")
            rates = measure_rates(sessions)
            cancel_rows = measure_cancel(sessions, BenchHandler, args.repeats)
            cancel = cancel_rows["summary_ms"]
            progress("bash cancellation")
            bash_cancel = measure_bash_cancel(sessions, data_map, args.repeats)
            progress("error/reconnect audit")
            reconnect = measure_error_reconnect(sessions, BenchHandler, args.repeats)
        finally:
            for session in sessions.values():
                kill(session)

        binary_rows = {}
        for side, binary in (("upstream", upstream), ("blood", blood)):
            size = binary.stat().st_size
            binary_rows[side] = {
                "path": str(binary),
                "source_path": str(upstream_source if side == "upstream" else blood_source),
                "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
                "size_bytes": size,
                "installation_footprint_bytes": size,
                "installation_footprint_method": "single benchmark executable only; shared OS runtime libraries are outside both installations and are not counted",
            }

        workload = {}
        if not args.skip_workload:
            for side in ("upstream", "blood"):
                progress(f"mixed workload {side}")
                workload[side] = run_mixed_workload(upstream if side == "upstream" else blood, side, project, root, args.width, args.height, args.workload_seconds, BenchHandler)
        else:
            workload = {"status": "skipped", "requested_seconds": args.workload_seconds}

        report = {
            "suite": "benchmark_parity",
            "behavior_equivalence_before_timing": behavior,
            "behavior_equivalent_visible_counts": behavior_equivalent,
            "capture_measurement_overhead_ms": capture_overhead,
            "created_unix": time.time(),
            "upstream_reference_sha": "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9",
            "binaries": binary_rows,
            "fixture": {
                "width": args.width,
                "height": args.height,
                "provider": "deterministic loopback OpenAI-compatible SSE; no external network or keys",
                "interleaving": "side order alternates every repeat",
                "cpu_allocation": "same host; both processes inherit the identical unrestricted scheduler affinity mask measured at benchmark runtime",
                "cpu_count": os.cpu_count(),
                "affinity": sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
                "measurement_overhead": "tmux send-keys/capture-pane polling is included and identical for both sides; it is not subtracted",
                "cold_definition": "one first-touch process/data-dir run with posix_fadvise(DONTNEED) applied to the binary; OS page cache is not dropped, so this is only an approximate cold-cache benchmark",
            },
            "provider": {"requests": BenchHandler.request_count, "agent_requests": BenchHandler.agent_count},
            "startup": {
                "raw_rows": startup_rows,
                "first_touch": {side: summary(clean(vals)) for side, vals in cold.items()},
                "warm": {side: summary(clean(vals)) for side, vals in startup.items()},
                "speedup_blood_over_upstream_warm": ratio_summary(summary(clean(startup["blood"])), summary(clean(startup["upstream"]))),
            },
            "idle": idle,
            "input_to_visible_ms": {side: summary(clean(vals)) for side, vals in input_lat.items()},
            "input_to_visible_raw_ms": input_lat,
            "stream_ttft_ms": {side: summary(clean(vals)) for side, vals in ttft.items()},
            "stream_ttft_raw_ms": ttft,
            "stream_ttft_ratio_blood_over_upstream": ratio_summary(summary(clean(ttft["blood"])), summary(clean(ttft["upstream"]))),
            "offered_stream_rates": rates,
            "provider_cancel_ms": {side: summary(clean(vals)) for side, vals in cancel.items()},
            "provider_cancel_raw_ms": cancel,
            "provider_cancel_rows": cancel_rows["rows"],
            "bash_cancel_ms": {side: summary(clean(vals)) for side, vals in bash_cancel["summary_ms"].items()},
            "bash_cancel_raw": bash_cancel,
            "provider_cancel_ratio_blood_over_upstream": ratio_summary(summary(clean(cancel["blood"])), summary(clean(cancel["upstream"]))),
            "error_reconnect_ms": {side: summary(clean(vals)) for side, vals in reconnect["summary_ms"].items()},
            "error_reconnect_rows": reconnect["rows"],
            "output_loss_audit": {
                "status": "passed" if behavior_equivalent else "failed",
                "method": "visible final-token counts and provider request counts compared before any timing; stream-rate rows separately require final tokens rather than counting timeout ceilings as output",
            },
            "memory_growth_after_session_switch_close": {
                side: memory_switch_summary(workload.get(side, {}).get("memory_switch_rows", [])) if isinstance(workload, dict) and isinstance(workload.get(side), dict) else {"status": "skipped"}
                for side in ("upstream", "blood")
            },
            "mixed_30_minute_workload": workload,
            "mixed_workload_comparison": workload_comparison(workload),
            "total_benchmark_wall_seconds_before_workload": now() - started_wall,
        }
        path = out_dir / "benchmark-parity.json"
        path.write_text(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
