# Final paired 30-minute interactive benchmark — fd511b7 candidate

Raw JSON: [final30-fd511b7.json](final30-fd511b7.json). This is the first complete non-skipped 30-minute mixed-workload run in this repository. It is a comparison of two fixed immutable binaries, not a measurement of current `main` and not a claim of feature parity.

## Fixture and reproducibility

| Item | Value |
| --- | --- |
| upstream reference | `b97e2cce1646ced0bcce9429ddc1ac8035cd56e9` |
| upstream binary sha256 / bytes | `f4285c3a7292c56ace066b30ff61cbe3c3969f30c7e180069be5dfab7faa184f` / 163650782 |
| Blood candidate source checkpoint | `fd511b7e871c2284d78aa43feb97b87a4bde755d` (`feat(tui): match model picker recents and scrolling`) |
| Blood binary sha256 / bytes | `5daa84c1ff5188f741e9fb2d1d64ac7e80d20937caa3fba64f221948b92bf4f2` / 6848600 |
| provider | deterministic loopback mock; no external network, keys, paid compute, or real data |
| geometry / host | 120x30 tmux, same host, 8 CPUs, affinity `[0, 1, 2, 3, 4, 5, 6, 7]` |
| repeats | 15 interleaved warm paired repeats; one approximate first-touch row; 15 cancellation/reconnect rows |
| behavior gate before timing | passed on both sides: startup, stream token, rate token, permission visibility, tool final; visible counts and provider/agent request counts matched exactly |
| cold caveat | one first-touch process/data-dir run with `posix_fadvise(DONTNEED)` on the binary; OS page cache was not dropped |
| capture overhead | included, not subtracted: upstream p95 1.9 ms, Blood p95 1.9 ms |

## Headline timings

| Metric | Upstream | Blood fd511b7 | Blood/upstream | n/variance |
| --- | ---: | ---: | ---: | --- |
| startup-to-usable warm p50 | 77.9 ms | 2.1 ms | 0.027x | n=15; upstream σ=5.66, Blood σ=1.32 |
| startup-to-usable warm p95 | 89.5 ms | 5.7 ms | 0.064x (-93.6%) | n=15 |
| startup first-touch approximation | 165.1 ms | 1.9 ms | 0.012x | n=1; not a true cold-cache measurement |
| input-to-visible p50 | 1.9 ms | 1.9 ms | 0.997x | n=15; capture overhead included |
| input-to-visible p95 | 3.3 ms | 2.1 ms | 0.643x | n=15 |
| stream TTFT/first visible token p50 | 69.5 ms | 70.1 ms | 1.009x | n=15 |
| stream TTFT/first visible token p95 | 76.7 ms | 70.8 ms | 0.923x | n=15; negative result: Blood mean ratio 1.013x |
| provider cancellation p95 | 62.5 ms | 45.4 ms | 0.727x | 15/15 rows passed on both sides |
| managed bash cancellation p95 | 105.7 ms | 108.1 ms | 1.023x | 15/15 rows passed on both sides |
| error/reconnect recovery p95 | 5027.0 ms | 5023.2 ms | 0.999x | 15/15 rows reconnected with exactly 2 provider attempts on both sides |

## Idle, footprint, and stream throughput

| Metric | Upstream | Blood fd511b7 | Blood/upstream |
| --- | ---: | ---: | ---: |
| idle CPU in one second | 0.00s | 0.00s | n/a |
| idle RSS | 95.6 MiB | 6.9 MiB | 0.072x |
| idle threads | 14 | 5 | 0.357x |
| idle child processes | 0 | 0 | n/a |
| binary bytes | 163650782 | 6848600 | 0.042x |
| installation footprint bytes | 163650782 | 6848600 | 0.042x |

| Offered rate | Upstream measured | Blood measured | PASS upstream/Blood |
| --- | ---: | ---: | --- |
| 1/s, 20 events | 1.05/s in 19.11s | 1.05/s in 19.11s | `True` / `True` |
| 10/s, 100 events | 10.01/s in 9.99s | 10.00/s in 10.00s | `True` / `True` |
| 100/s, 500 events | 147.71/s in 3.39s | 99.52/s in 5.02s | `True` / `True` |

Negative result: at the 100 events/s row Blood completed in 5.02s while upstream completed in 3.39s. Blood sustained approximately the offered rate; upstream drained/batched faster than the nominal offered rate in this harness. This is not hidden output loss: final tokens were required and visible/provider counts matched.

## 30-minute mixed workload

The workload ran for 1800s per side and included typing, streaming, tools, large transcripts, `/compact`, resume, permissions, cancellation, and resize. Both sides passed with zero harness failures, zero end child processes, and identical externally visible workload counts.

| Metric | Upstream | Blood fd511b7 | Blood/upstream |
| --- | ---: | ---: | ---: |
| wall seconds | 1800.211s | 1800.389s | 1.000x |
| completed turns | 601 | 601 | 1.000x |
| cancel turns | 44 | 44 | 1.000x |
| tool turns | 35 | 35 | 1.000x |
| compactions | 19 | 19 | 1.000x |
| resumes | 13 | 13 | 1.000x |
| resizes | 75 | 75 | 1.000x |
| CPU seconds | 41.85s | 5.29s | 0.126x (-87.4%) |
| CPU percent of wall | 2.32% | 0.29% | — |
| start RSS | 90.5 MiB | 6.9 MiB | 0.076x |
| peak RSS | 104.4 MiB | 12.1 MiB | 0.116x (-88.4%) |
| end RSS | 99.4 MiB | 9.0 MiB | 0.091x (-90.9%) |
| memory growth over workload | 8.9 MiB | 2.1 MiB | 0.241x (-75.9%) |
| peak threads | 15 | 6 | 0.400x |
| end threads | 15 | 6 | 0.400x |
| peak child processes | 1 | 1 | — |
| end child processes | 0 | 0 | — |
| failures | 0 | 0 | — |

Session switch/close memory rows are noisy because closing/resuming correctly releases memory. Across 22 sampled switch rows, max positive growth was 1196 KiB upstream and 64 KiB Blood; mean growth was -7498.5 KiB upstream and -1353.6 KiB Blood. Raw rows are in the JSON.

## Target verdicts and limits

| Target | Measured result | Verdict |
| --- | --- | --- |
| startup p95 -30% at equal visible behavior | 0.064x Blood/upstream (93.6% lower) | PASS vs upstream baseline in this fixture |
| active CPU-seconds -25% | 0.126x Blood/upstream (87.4% lower) | PASS vs upstream baseline in this fixture |
| memory -25% | peak RSS 0.116x, end RSS 0.091x, workload growth 0.241x | PASS vs upstream baseline in this fixture |
| no regression/output loss/subprocess leak | identical workload counts, output-loss audit passed, zero failures/end children | PASS in this harness |
| universal speed-up | not measured; TTFT mean ratio 1.013x and 100/s completion is a negative result | NOT CLAIMED |

The optimization before/after table in [report.md](report.md) remains separate because it compares older fixed before/after binaries. This final30 file has no Blood-before workload column: the before run intentionally skipped workload, so no before/after workload comparison is fabricated. The Blood binary is much smaller and uses fewer resources here partly because full upstream functionality is not yet implemented; equal behavior is only asserted for the deterministic scenarios actually measured. These results do not prove feature parity or universal production performance.
