#!/usr/bin/env python3
"""Raw local benchmark harness for Crush binaries.

Measures cold command startup wall time in repeated subprocesses and captures
`/usr/bin/time -v` user/system CPU and maximum RSS for one representative
startup invocation. The harness reports raw data only; comparisons are derived
explicitly in the JSON and are not evidence of parity by themselves.
"""
import json
import pathlib
import statistics
import subprocess
import sys
import time

def startup(binary, repeats):
    samples = []
    for _ in range(repeats):
        started = time.perf_counter()
        proc = subprocess.run([binary, "--help"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        samples.append((time.perf_counter() - started) * 1000)
        if proc.returncode != 0:
            raise RuntimeError(f"{binary} --help exited {proc.returncode}")
    timed = subprocess.run(["/usr/bin/time", "-v", binary, "--help"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=10)
    fields = {}
    for line in timed.stderr.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()
    return {
        "wall_samples_ms": [round(x, 3) for x in samples],
        "wall_mean_ms": round(statistics.mean(samples), 3),
        "wall_median_ms": round(statistics.median(samples), 3),
        "wall_min_ms": round(min(samples), 3),
        "wall_max_ms": round(max(samples), 3),
        "user_cpu_seconds": fields.get("User time (seconds)"),
        "system_cpu_seconds": fields.get("System time (seconds)"),
        "max_rss_kib": fields.get("Maximum resident set size (kbytes)"),
        "elapsed_seconds": fields.get("Elapsed (wall clock) time (h:mm:ss or m:ss)"),
        "time_stderr": timed.stderr,
    }

def main():
    repeats = 40
    args = sys.argv[1:]
    if args and args[0].startswith("--repeats="):
        repeats = int(args.pop(0).split("=", 1)[1])
    if len(args) < 2 or len(args) % 2:
        raise SystemExit("usage: benchmark.py [--repeats=N] <label> <binary> [<label> <binary>...]")
    rows = {}
    for i in range(0, len(args), 2):
        label, binary = args[i], str(pathlib.Path(args[i + 1]).resolve())
        rows[label] = {"binary": binary, "startup": startup(binary, repeats)}
    comparison = {}
    if "blood" in rows and "upstream" in rows:
        b = rows["blood"]["startup"]; u = rows["upstream"]["startup"]
        comparison = {
            "wall_mean_ratio_blood_over_upstream": round(b["wall_mean_ms"] / u["wall_mean_ms"], 4) if u["wall_mean_ms"] else None,
            "wall_median_ratio_blood_over_upstream": round(b["wall_median_ms"] / u["wall_median_ms"], 4) if u["wall_median_ms"] else None,
            "max_rss_ratio_blood_over_upstream": round(float(b["max_rss_kib"]) / float(u["max_rss_kib"]), 4) if b["max_rss_kib"] and u["max_rss_kib"] else None,
        }
    print(json.dumps({"benchmark": "startup_help", "repeats": repeats, "rows": rows, "comparison": comparison}, indent=2, sort_keys=True))

if __name__ == "__main__":
    main()
