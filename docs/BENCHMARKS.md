# Benchmark evidence

Date: 2026-12-30. Host: Linux `devin-box` 6.8.0-1060-aws, x86_64, 8 online CPUs, Intel Xeon. All scenario data is synthetic and all provider traffic is a loopback mock. These measurements compare the current incomplete Blood implementation with the exact upstream oracle; they are not a claim of feature parity.

## Paired interactive TUI benchmark, 2026-12-30

The current primary performance evidence is the complete 30-minute paired upstream/Blood report in [benchmarks/paired-2026-12-30/final30-report.md](benchmarks/paired-2026-12-30/final30-report.md), with exact raw JSON in [final30-fd511b7.json](benchmarks/paired-2026-12-30/final30-fd511b7.json). It uses upstream revision `b97e2cce1646ced0bcce9429ddc1ac8035cd56e9`, immutable Blood candidate binary SHA-256 `5daa84c1ff5188f741e9fb2d1d64ac7e80d20937caa3fba64f221948b92bf4f2` from source checkpoint `fd511b7e871c2284d78aa43feb97b87a4bde755d`, a deterministic loopback provider, identical 120x30 tmux geometry, 15 interleaved warm repeats, behavior/output-count equivalence before timing, cancellation/reconnect rows, stream-rate rows, subprocess/thread/RSS audits, and explicit negative results. Both sides completed identical 1800-second mixed workloads: 601 turns, 44 cancel turns, 35 tool turns, 19 compactions, 13 resumes, 75 resizes, zero failures, and zero end child processes. These are fixture results, not proof of feature parity or universal speed-up.

The older before/after optimization report in [benchmarks/paired-2026-12-30/report.md](benchmarks/paired-2026-12-30/report.md) remains useful for the optimization comparison, but its workload section was skipped and must not be cited as a 30-minute result. The older microbenchmarks below remain historical context and are not the current interactive-performance verdict.

## Mixed-workload harness smoke, 2026-12-30

Raw data: [workload-smoke180-2026-12-30.json](benchmarks/workload-smoke180-2026-12-30.json). This is a **180-second per side harness validation smoke**, not the required final 30-minute workload and not a final candidate comparison: the Blood binary was SHA-256 `13f2be123cfd853dcb11704461071f5db0649578bfb429d5c5b8bb47ad4cee86`, before the staged-compaction preview milestone. Both sides completed the same 64 turns, 5 cancellation turns, 3 tool turns, 2 large-transcript turns, 1 compaction, 1 resume, and 8 resizes with zero harness failures and zero end child processes. Blood/upstream ratios in that smoke were CPU-seconds 0.149x, peak RSS 0.098x, end RSS 0.090x, memory growth 0.307x, wall 0.999x. These numbers must not be cited as the final benchmark verdict because the workload duration and candidate binary are not final.

## Binaries

| Binary | Source | Size | SHA-256 |
|---|---:|---:|---|
| Blood release | this repository, `blood build --release -o /tmp/crush-blood` | 4.9 MiB | `3bf9ea734db9bf2f2a2854416e282eccd46f25a228cb7bbc5503553e8a4b69e0` |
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

The scripted mock-provider scenario creates a clean temporary Python project, drives `view` → `edit` → `bash python3 -m unittest -v` → final answer, lists the session as JSON, resumes it, and verifies that the provider receives the prior transcript. Both binaries passed all checks. Each process was launched through `/usr/bin/time -v`, so the JSON artifacts now carry maximum RSS and user/system CPU beside wall time. Wire responses use fragmented SSE tool-argument chunks. Upstream additionally performs its small-model title request; the harness treats title traffic separately and requires five coder-agent requests from both implementations.

| Metric | Blood release | upstream oracle |
|---|---:|---:|
| first run wall | 120.658 ms | 419.655 ms |
| first run maximum RSS | 6,144 KiB | 97,536 KiB |
| first run user+system CPU | 0.00 s | 0.18 s |
| resume run wall | 11.445 ms | 296.492 ms |
| resume maximum RSS | 6,016 KiB | 86,400 KiB |
| resume user+system CPU | 0.00 s | 0.13 s |
| first/resume wall ratio, Blood/upstream | 0.2875 | 1.0 |
| resume wall ratio, Blood/upstream | 0.0386 | 1.0 |
| first/resume RSS ratio, Blood/upstream | 0.0630 / 0.0696 | 1.0 |
| total HTTP requests, first run | 6 | 6 |
| coder-agent requests across first+resume | 5 | 5 |
| scenario checks | all passed | all passed |

Interpretation limits: this is one refreshed run each on one host, not a statistically strong latency comparison. The upstream binary implements substantially more behavior, uses SQLite, injects a system-reminder user message, and emits different transcript shapes. The result is useful as a baseline regression oracle, not proof that the Blood implementation is complete or faster for equivalent feature load.

## Not yet measured honestly

- TTY interactive frame rendering at 80/120/160 columns for the full-screen TUI: blocked because that TUI is missing. Real xterm screenshots of the current line-oriented bootstrap exist in `docs/ux/width-screenshots-2026-12-30.json` and adjacent PNGs.
- RSS/CPU scaling over 10/100/1000-message transcripts; single-scenario RSS/CPU now exists, but transcript-size scaling is pending.
- Full statistical streaming-latency scaling across providers and transcript sizes; initial incremental loopback first-output evidence exists in `docs/integrations/streaming-incremental-blood-2026-12-30.json`.
- Cancellation cleanup latency: superseded by the paired interactive benchmark above; provider and managed bash cancellation are now measured there.
