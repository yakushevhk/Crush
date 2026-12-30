#!/usr/bin/env python3
"""Run only the paired long mixed-workload portion of benchmark_parity."""
import argparse
import hashlib
import json
import os
import pathlib
import shutil
import sys
import threading
import time
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import benchmark_parity as bp


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("upstream")
    parser.add_argument("blood")
    parser.add_argument("out_dir")
    parser.add_argument("--width", type=int, default=120)
    parser.add_argument("--height", type=int, default=30)
    parser.add_argument("--workload-seconds", type=float, default=1800)
    args = parser.parse_args()
    upstream = pathlib.Path(args.upstream).resolve()
    blood = pathlib.Path(args.blood).resolve()
    out_dir = pathlib.Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    root = pathlib.Path(f"/tmp/crush-workload-{os.getpid()}")
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    bp.BenchHandler.close_times = {}
    bp.BenchHandler.drop_attempts = {}
    bp.BenchHandler.request_count = 0
    bp.BenchHandler.agent_count = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), bp.BenchHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    started = time.time()
    try:
        project = bp.make_project(root, server.server_port)
        workload = {}
        for side in ("upstream", "blood"):
            print(f"[workload] {side}", flush=True)
            workload[side] = bp.run_mixed_workload(upstream if side == "upstream" else blood, side, project, root, args.width, args.height, args.workload_seconds, bp.BenchHandler)
        report = {
            "suite": "benchmark_mixed_workload_only",
            "created_unix": started,
            "wall_seconds": time.time() - started,
            "upstream_reference_sha": "b97e2cce1646ced0bcce9429ddc1ac8035cd56e9",
            "binaries": {
                side: {
                    "path": str(binary),
                    "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
                    "size_bytes": binary.stat().st_size,
                }
                for side, binary in (("upstream", upstream), ("blood", blood))
            },
            "fixture": {
                "width": args.width,
                "height": args.height,
                "provider": "deterministic loopback OpenAI-compatible SSE; no external network or keys",
                "requested_seconds_per_side": args.workload_seconds,
                "ordering": "upstream then Blood; sampler belongs to each measured process only",
                "cpu_count": os.cpu_count(),
                "affinity": sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
            },
            "provider": {"requests": bp.BenchHandler.request_count, "agent_requests": bp.BenchHandler.agent_count},
            "mixed_30_minute_workload": workload,
            "mixed_workload_comparison": bp.workload_comparison(workload),
            "memory_growth_after_session_switch_close": {
                side: bp.memory_switch_summary(workload.get(side, {}).get("memory_switch_rows", []))
                for side in ("upstream", "blood")
            },
        }
        path = out_dir / "benchmark-workload.json"
        path.write_text(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if all(row.get("passed") for row in workload.values()) else 1
    finally:
        server.shutdown(); server.server_close(); thread.join(3)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
