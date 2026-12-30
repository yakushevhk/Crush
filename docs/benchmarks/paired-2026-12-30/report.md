# Paired upstream/Blood performance report

Raw JSON inputs are committed beside this report. `Blood before` is the pre-optimization binary; `Blood after` is the measured candidate. Positive `%` in the ratio columns means after is larger/slower; negative means smaller/faster. All timed rows include identical tmux capture/send-key overhead on both sides and are not overhead-subtracted.

## Reproducibility

| Item | Value |
| --- | --- |
| upstream reference | `b97e2cce1646ced0bcce9429ddc1ac8035cd56e9` |
| before upstream sha256 / bytes | `f4285c3a7292c56ace066b30ff61cbe3c3969f30c7e180069be5dfab7faa184f` / 163650782 |
| before Blood sha256 / bytes | `a9a24d97e02e33e428d3f9263f9caf95e81e1e77c54ea98f66c290faf481ac3e` / 6457320 |
| after upstream sha256 / bytes | `f4285c3a7292c56ace066b30ff61cbe3c3969f30c7e180069be5dfab7faa184f` / 163650782 |
| after Blood sha256 / bytes | `0f64d7fde52e5eeed43dfffdfe875360cbf1e47a618cc3962513529fa28a8739` / 6463272 |
| behavior equivalence before timing | `True` |
| cold measurement caveat | one first-touch process/data-dir run with posix_fadvise(DONTNEED) applied to the binary; OS page cache is not dropped, so this is only an approximate cold-cache benchmark |
| CPU allocation | same host; both processes inherit the identical unrestricted scheduler affinity mask measured at benchmark runtime; count=8, affinity=[0, 1, 2, 3, 4, 5, 6, 7] |

## Timings and resources

| Metric | Upstream | Blood before | Blood after | after/upstream | after/before | n/variance |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| startup-to-usable warm p95 | 94.7 ms | 5.7 ms | 8.3 ms | 0.09x (-91.2%) | 1.47x (+46.7%) | after Blood n=15, σ=3.36 |
| startup-to-usable first-touch/cold approximation p95 | 225.8 ms | 1.8 ms | 2.6 ms | 0.01x (-98.8%) | 1.47x (+46.5%) | after Blood n=1 (single first-touch row; OS cache not dropped) |
| input-to-visible p95 | 3.2 ms | 4.5 ms | 6.4 ms | 1.97x (+96.6%) | 1.41x (+40.7%) | after Blood n=15, σ=2.37 |
| stream TTFT/first visible token p95 | 74.1 ms | 62.5 ms | 59.4 ms | 0.80x (-19.9%) | 0.95x (-5.1%) | after Blood n=15, σ=3.95 |
| provider cancel p95 | 65.1 ms | 45.3 ms | 59.7 ms | 0.92x (-8.2%) | 1.32x (+31.8%) | after Blood n=15, σ=6.99 |
| bash cancel p95 | 110.2 ms | 105.5 ms | 110.9 ms | 1.01x (+0.6%) | 1.05x (+5.1%) | after Blood n=15, σ=3.13 |
| error/reconnect recovery p95 | 5042.8 ms | FAIL | 5032.8 ms | 1.00x (-0.2%) | n/a | after Blood n=15, σ=9.11 |

## Optimization target verdicts

| Target | after/upstream | after/before | required | verdict |
| --- | ---: | ---: | ---: | --- |
| startup warm p95 -30% | 0.09x | 1.47x | ≤0.70x after/upstream; after/before reported separately | baseline PASS; optimization regression |
| idle RSS -25% | 0.07x | 1.02x | ≤0.75x after/upstream; after/before reported separately | baseline PASS; optimization regression |
| active CPU-seconds -25% | n/a | n/a | ≤0.75x after/upstream | BLOCKED/SKIPPED: no mixed workload in this run |

## Idle and footprint

| Metric | Upstream | Blood before | Blood after | after/upstream | after/before |
| --- | ---: | ---: | ---: | ---: | --- |
| idle CPU in one second | 0.00 s | 0.00 s | 0.00 s | n/a | n/a |
| idle RSS | 90.6 MiB | 6.5 MiB | 6.6 MiB | 0.07x (-92.7%) | 1.02x (+2.3%) |
| threads | 13 | 4 | 4 | 0.31x (-69.2%) | 1.00x (+0.0%) |
| child processes | 0 | 0 | 0 | n/a | n/a |
| binary bytes | 163650782 | 6457320 | 6463272 | 0.04x (-96.1%) | 1.00x (+0.1%) |
| installation footprint bytes | 163650782 | 6457320 | 6463272 | 0.04x (-96.1%) | 1.00x (+0.1%) |

## Stream rates and measurement overhead

| Offered rate | Upstream measured | Blood after measured | upper bounds on failed rows | PASS upstream/Blood |
| --- | ---: | ---: | ---: | --- |
| 1/s, 20 events | 1.05/s | 1.05/s | up≤—, blood≤— | `True` / `True` |
| 10/s, 100 events | 10.00/s | 10.01/s | up≤—, blood≤— | `True` / `True` |
| 100/s, 500 events | 96.38/s | 96.78/s | up≤—, blood≤— | `True` / `True` |

tmux capture overhead p95: upstream 3.0 ms, Blood 5.1 ms; this overhead remains included in interactive latency rows.

## Mixed workload

BLOCKED/SKIPPED: this run used `--skip-workload`; no 30-minute claim is made.

## Memory growth after session switch/close/new

| Side | status | n | mean growth | max growth |
| --- | --- | ---: | ---: | ---: |
| upstream | `skipped` | 0 | — | — |
| blood | `skipped` | 0 | — | — |

## Error/reconnect and output-loss audit

upstream: 15/15 reconnection rows passed; provider attempts per row: [2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2].
blood: 15/15 reconnection rows passed; provider attempts per row: [2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2].
output-loss audit: `passed` — visible final-token counts and provider request counts compared before any timing; stream-rate rows separately require final tokens rather than counting timeout ceilings as output; exact visible/provider/agent request count equality `True`

## Cancellation rows

Blood provider cancellation: 15/15 rows passed; failures are explicit in raw JSON.
Blood bash cancellation: 15/15 rows passed; failures are explicit in raw JSON.

Negative results are intentional evidence, not target claims. `baseline PASS` compares Blood after with the same-run upstream binary; `optimization regression/improvement` compares Blood after with Blood before across separate paired runs and is sensitive to host load drift. Universal speed-up is not claimed.
