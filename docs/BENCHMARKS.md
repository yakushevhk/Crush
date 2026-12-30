# Benchmark evidence

Date: 2026-12-30. Host: Linux `devin-box` 6.8.0-1060-aws, x86_64, 8 online CPUs, Intel Xeon. All scenario data is synthetic and all provider traffic is a loopback mock. These measurements compare the current incomplete Blood implementation with the exact upstream oracle; they are not a claim of feature parity.

## Binaries

| Binary | Source | Size | SHA-256 |
|---|---:|---:|---|
| Blood release | this repository, `blood build --release -o /tmp/crush-blood` | 4.5 MiB | `48dec093e93845156623112ccf23231b48c2dc5500c5d96a2db17476b6bf5663` |
| upstream oracle | `charmbracelet/crush` `b97e2cce1646ced0bcce9429ddc1ac8035cd56e9`, Go 1.27.5, `CGO_ENABLED=0 GOEXPERIMENT=greenteagc go build` | 157 MiB | `f4285c3a7292c56ace066b30ff61cbe3c3969f30c7e180069be5dfab7faa184f` |

## Startup `--help`

Raw data: [startup-2026-12-30.json](benchmarks/startup-2026-12-30.json); 80 repeated subprocesses per binary plus `/usr/bin/time -v` for one representative invocation.

| Metric | Blood | upstream | Blood/upstream |
|---|---:|---:|---:|
| wall mean | 1.490 ms | 34.891 ms | 0.0427 |
| wall median | 1.312 ms | 31.934 ms | 0.0411 |
| maximum RSS | 3,200 KiB | 58,624 KiB | 0.0546 |
| user CPU in timed invocation | 0.00 s | 0.01 s | not meaningful at this granularity |
| system CPU in timed invocation | 0.00 s | 0.01 s | not meaningful at this granularity |

## Synthetic edit/test/resume scenario

Raw data:

- [Blood scenario JSON](benchmarks/synthetic-edit-test-resume-blood-2026-12-30.json)
- [upstream scenario JSON](benchmarks/synthetic-edit-test-resume-upstream-2026-12-30.json)

The scripted mock-provider scenario creates a clean temporary Python project, drives `view` → `edit` → `bash python3 -m unittest -v` → final answer, lists the session as JSON, resumes it, and verifies that the provider receives the prior transcript. Both binaries passed all checks. Wire responses use fragmented SSE tool-argument chunks. Upstream additionally performs its small-model title request; the harness treats title traffic separately and requires five coder-agent requests from both implementations.

| Metric | Blood release | upstream oracle |
|---|---:|---:|
| first run wall | 126.734 ms | 368.109 ms |
| resume run wall | 8.188 ms | 306.455 ms |
| total HTTP requests, first run | 6 | 6 |
| coder-agent requests across first+resume | 5 | 5 |
| scenario checks | all passed | all passed |

Interpretation limits: this is one run each on one host, not a statistically strong latency comparison. The upstream binary implements substantially more behavior, uses SQLite, injects a system-reminder user message, and emits different transcript shapes. The result is useful as a baseline regression oracle, not proof that the Blood implementation is complete or faster for equivalent feature load.

## Not yet measured honestly

- TTY interactive frame rendering at 80/120/160 columns: blocked because the full-screen Blood TUI is missing.
- RSS/CPU scaling over 10/100/1000-message transcripts.
- Incremental streaming latency: blocked because Blood buffers complete SSE bodies before accumulation.
- Cancellation cleanup latency: blocked because cancellation is missing.
