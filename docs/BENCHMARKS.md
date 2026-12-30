# Benchmark evidence

Date: 2026-12-30. Host: Linux `devin-box` 6.8.0-1060-aws, x86_64, 8 online CPUs, Intel Xeon. All scenario data is synthetic and all provider traffic is a loopback mock. These measurements compare the current incomplete Blood implementation with the exact upstream oracle; they are not a claim of feature parity.

## Binaries

| Binary | Source | Size | SHA-256 |
|---|---:|---:|---|
| Blood release | this repository, `blood build --release -o /tmp/crush-blood` | 4.6 MiB | `8e152a26ed1c2d72d88fd6d88653f7b715f7a286fec4e68fc348225f9e1b80c1` |
| upstream oracle | `charmbracelet/crush` `b97e2cce1646ced0bcce9429ddc1ac8035cd56e9`, Go 1.27.5, `CGO_ENABLED=0 GOEXPERIMENT=greenteagc go build` | 157 MiB | `f4285c3a7292c56ace066b30ff61cbe3c3969f30c7e180069be5dfab7faa184f` |

## Startup `--help`

Raw data: [startup-2026-12-30.json](benchmarks/startup-2026-12-30.json); 80 repeated subprocesses per binary plus `/usr/bin/time -v` for one representative invocation.

| Metric | Blood | upstream | Blood/upstream |
|---|---:|---:|---:|
| wall mean | 1.604 ms | 35.154 ms | 0.0456 |
| wall median | 1.328 ms | 32.028 ms | 0.0415 |
| maximum RSS | 3,200 KiB | 57,472 KiB | 0.0557 |
| user CPU in timed invocation | 0.00 s | 0.01 s | not meaningful at this granularity |
| system CPU in timed invocation | 0.00 s | 0.01 s | not meaningful at this granularity |

## Synthetic edit/test/resume scenario

Raw data:

- [Blood scenario JSON](benchmarks/synthetic-edit-test-resume-blood-2026-12-30.json)
- [upstream scenario JSON](benchmarks/synthetic-edit-test-resume-upstream-2026-12-30.json)

The scripted mock-provider scenario creates a clean temporary Python project, drives `view` → `edit` → `bash python3 -m unittest -v` → final answer, lists the session as JSON, resumes it, and verifies that the provider receives the prior transcript. Both binaries passed all checks. Wire responses use fragmented SSE tool-argument chunks. Upstream additionally performs its small-model title request; the harness treats title traffic separately and requires five coder-agent requests from both implementations.

| Metric | Blood release | upstream oracle |
|---|---:|---:|
| first run wall | 123.006 ms | 368.878 ms |
| resume run wall | 10.857 ms | 295.438 ms |
| total HTTP requests, first run | 6 | 6 |
| coder-agent requests across first+resume | 5 | 5 |
| scenario checks | all passed | all passed |

Interpretation limits: this is one run each on one host, not a statistically strong latency comparison. The upstream binary implements substantially more behavior, uses SQLite, injects a system-reminder user message, and emits different transcript shapes. The result is useful as a baseline regression oracle, not proof that the Blood implementation is complete or faster for equivalent feature load.

## Not yet measured honestly

- TTY interactive frame rendering at 80/120/160 columns for the full-screen TUI: blocked because that TUI is missing. Real xterm screenshots of the current line-oriented bootstrap exist in `docs/ux/width-screenshots-2026-12-30.json` and adjacent PNGs.
- RSS/CPU scaling over 10/100/1000-message transcripts.
- Full statistical streaming-latency scaling across providers and transcript sizes; initial incremental loopback first-output evidence exists in `docs/integrations/streaming-incremental-blood-2026-12-30.json`.
- Cancellation cleanup latency: blocked because cancellation is missing.
