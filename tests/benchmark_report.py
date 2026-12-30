#!/usr/bin/env python3
"""Render paired benchmark-parity raw JSON files as a compact Markdown report."""
import json
import pathlib
import sys


def load(path):
    return json.loads(pathlib.Path(path).read_text())


def metric(data, *keys):
    cur = data
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def fmt_ms(value):
    return "FAIL" if value is None else f"{value:.1f} ms"


def fmt_num(value, unit=""):
    if value is None:
        return "FAIL"
    return f"{value:.2f}{unit}"


def fmt_optional_num(value, unit=""):
    if value is None:
        return "—"
    return f"{value:.2f}{unit}"


def fmt_kb(value):
    return "FAIL" if value is None else f"{value / 1024.0:.1f} MiB"


def row_metric(report, group, side, key="p95"):
    value = metric(report, group, side)
    if isinstance(value, dict):
        return value.get(key)
    return None


def ratio_text(a, b):
    if a is None or b in (None, 0):
        return "n/a"
    ratio = a / b
    return f"{ratio:.2f}x ({(ratio - 1.0) * 100.0:+.1f}%)"


def variance_text(report, group, side):
    value = metric(report, group, side)
    if not isinstance(value, dict):
        return "n/a"
    return f"n={value.get('n', 0)}, σ={fmt_num(value.get('stdev'))}"


def main():
    if len(sys.argv) not in (4, 5):
        raise SystemExit("usage: benchmark_report.py BEFORE_JSON AFTER_JSON OUT_MD [WORKLOAD_JSON]")
    before = load(sys.argv[1])
    after = load(sys.argv[2])
    out = pathlib.Path(sys.argv[3])
    if len(sys.argv) == 5:
        workload_file = load(sys.argv[4])
        after = dict(after)
        after["mixed_30_minute_workload"] = workload_file.get("mixed_30_minute_workload")
        after["mixed_workload_comparison"] = workload_file.get("mixed_workload_comparison")
        after["memory_growth_after_session_switch_close"] = workload_file.get("memory_growth_after_session_switch_close")
        after["workload_source_file"] = str(sys.argv[4])
    lines = []
    lines.append("# Paired upstream/Blood performance report")
    lines.append("")
    lines.append("Raw JSON inputs are committed beside this report. `Blood before` is the pre-optimization binary; `Blood after` is the measured candidate. Positive `%` in the ratio columns means after is larger/slower; negative means smaller/faster. All timed rows include identical tmux capture/send-key overhead on both sides and are not overhead-subtracted.")
    lines.append("")
    lines.append("## Reproducibility")
    lines.append("")
    lines.append("| Item | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| upstream reference | `{after.get('upstream_reference_sha')}` |")
    for name, report in (("before", before), ("after", after)):
        blood = metric(report, "binaries", "blood") or {}
        up = metric(report, "binaries", "upstream") or {}
        lines.append(f"| {name} upstream sha256 / bytes | `{up.get('sha256')}` / {up.get('size_bytes')} |")
        lines.append(f"| {name} Blood sha256 / bytes | `{blood.get('sha256')}` / {blood.get('size_bytes')} |")
    lines.append(f"| behavior equivalence before timing | `{after.get('behavior_equivalent_visible_counts')}` |")
    lines.append(f"| cold measurement caveat | {metric(after, 'fixture', 'cold_definition')} |")
    lines.append(f"| CPU allocation | {metric(after, 'fixture', 'cpu_allocation')}; count={metric(after, 'fixture', 'cpu_count')}, affinity={metric(after, 'fixture', 'affinity')} |")
    lines.append("")
    lines.append("## Timings and resources")
    lines.append("")
    lines.append("| Metric | Upstream | Blood before | Blood after | after/upstream | after/before | n/variance |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | --- |")

    def timed_row(label, group, unit="ms"):
        up = row_metric(after, group, "upstream")
        b0 = row_metric(before, group, "blood")
        b1 = row_metric(after, group, "blood")
        if unit == "ms":
            vals = [fmt_ms(up), fmt_ms(b0), fmt_ms(b1)]
        else:
            vals = [fmt_num(up), fmt_num(b0), fmt_num(b1)]
        lines.append(f"| {label} p95 | {vals[0]} | {vals[1]} | {vals[2]} | {ratio_text(b1, up)} | {ratio_text(b1, b0)} | after Blood {variance_text(after, group, 'blood')} |")

    timed_row("startup-to-usable warm", "startup", "unused")
    # startup has a nested warm group, so replace the incorrect direct row just appended.
    lines.pop()
    up = metric(after, "startup", "warm", "upstream", "p95")
    b0 = metric(before, "startup", "warm", "blood", "p95")
    b1 = metric(after, "startup", "warm", "blood", "p95")
    startup_n = metric(after, "startup", "warm", "blood", "n")
    startup_stdev = metric(after, "startup", "warm", "blood", "stdev")
    lines.append(f"| startup-to-usable warm p95 | {fmt_ms(up)} | {fmt_ms(b0)} | {fmt_ms(b1)} | {ratio_text(b1, up)} | {ratio_text(b1, b0)} | after Blood n={startup_n}, σ={fmt_num(startup_stdev)} |")
    upc = metric(after, "startup", "first_touch", "upstream", "p95")
    b0c = metric(before, "startup", "first_touch", "blood", "p95")
    b1c = metric(after, "startup", "first_touch", "blood", "p95")
    cold_n = metric(after, "startup", "first_touch", "blood", "n")
    lines.append(f"| startup-to-usable first-touch/cold approximation p95 | {fmt_ms(upc)} | {fmt_ms(b0c)} | {fmt_ms(b1c)} | {ratio_text(b1c, upc)} | {ratio_text(b1c, b0c)} | after Blood n={cold_n} (single first-touch row; OS cache not dropped) |")
    timed_row("input-to-visible", "input_to_visible_ms")
    timed_row("stream TTFT/first visible token", "stream_ttft_ms")
    timed_row("provider cancel", "provider_cancel_ms")
    timed_row("bash cancel", "bash_cancel_ms")
    timed_row("error/reconnect recovery", "error_reconnect_ms")

    lines.append("")

    lines.append("## Optimization target verdicts")
    lines.append("")
    lines.append("| Target | after/upstream | after/before | required | verdict |")
    lines.append("| --- | ---: | ---: | ---: | --- |")
    for label, upstream_path, blood_path, required in (
        ("startup warm p95 -30%", ("startup", "warm", "upstream", "p95"), ("startup", "warm", "blood", "p95"), 0.70),
        ("idle RSS -25%", ("idle", "upstream", "rss_kb"), ("idle", "blood", "rss_kb"), 0.75),
    ):
        up = metric(after, *upstream_path)
        b0 = metric(before, *blood_path)
        b1 = metric(after, *blood_path)
        ratio_up = b1 / up if b1 is not None and up not in (None, 0) else None
        ratio_before = b1 / b0 if b1 is not None and b0 not in (None, 0) else None
        baseline_verdict = "BLOCKED" if ratio_up is None else "baseline PASS" if ratio_up <= required else "baseline FAIL"
        optimization_verdict = "n/a" if ratio_before is None else "optimization regression" if ratio_before > 1.0 else "optimization improvement/no regression"
        verdict = f"{baseline_verdict}; {optimization_verdict}"
        lines.append(f"| {label} | {'n/a' if ratio_up is None else f'{ratio_up:.2f}x'} | {'n/a' if ratio_before is None else f'{ratio_before:.2f}x'} | ≤{required:.2f}x after/upstream; after/before reported separately | {verdict} |")
    workload_after = metric(after, "mixed_30_minute_workload") or {}
    workload_cmp = metric(after, "mixed_workload_comparison") or {}
    cpu_ratio = workload_cmp.get("cpu_seconds_ratio_blood_over_upstream")
    if workload_after.get("status") == "skipped":
        lines.append("| active CPU-seconds -25% | n/a | n/a | ≤0.75x after/upstream | BLOCKED/SKIPPED: no mixed workload in this run |")
    elif cpu_ratio is None:
        lines.append("| active CPU-seconds -25% | n/a | n/a | ≤0.75x after/upstream | BLOCKED: workload missing/incomplete CPU measurement |")
    else:
        verdict = "PASS" if cpu_ratio <= 0.75 else "FAIL (negative result kept)"
        lines.append(f"| active CPU-seconds -25% | {cpu_ratio:.2f}x | n/a (no before workload) | ≤0.75x after/upstream | {verdict} |")
    lines.append("")
    lines.append("## Idle and footprint")
    lines.append("")
    lines.append("| Metric | Upstream | Blood before | Blood after | after/upstream | after/before |")
    lines.append("| --- | ---: | ---: | ---: | ---: | --- |")
    for label, key, formatter in (
        ("idle CPU in one second", "idle_cpu_seconds_in_one_second", lambda v: fmt_num(v, " s")),
        ("idle RSS", "rss_kb", fmt_kb),
        ("threads", "threads", lambda v: "FAIL" if v is None else str(int(v))),
        ("child processes", "children", lambda v: "FAIL" if v is None else str(int(v))),
    ):
        up = metric(after, "idle", "upstream", key)
        b0 = metric(before, "idle", "blood", key)
        b1 = metric(after, "idle", "blood", key)
        lines.append(f"| {label} | {formatter(up)} | {formatter(b0)} | {formatter(b1)} | {ratio_text(b1, up)} | {ratio_text(b1, b0)} |")
    for label, key in (("binary bytes", "size_bytes"), ("installation footprint bytes", "installation_footprint_bytes")):
        up = metric(after, "binaries", "upstream", key)
        b0 = metric(before, "binaries", "blood", key)
        b1 = metric(after, "binaries", "blood", key)
        lines.append(f"| {label} | {up} | {b0} | {b1} | {ratio_text(b1, up)} | {ratio_text(b1, b0)} |")

    lines.append("")
    lines.append("## Stream rates and measurement overhead")
    lines.append("")
    lines.append("| Offered rate | Upstream measured | Blood after measured | upper bounds on failed rows | PASS upstream/Blood |")
    lines.append("| --- | ---: | ---: | ---: | --- |")
    for rate, row in sorted((metric(after, "offered_stream_rates") or {}).items(), key=lambda item: int(item[0])):
        up = row.get("upstream", {})
        blood = row.get("blood", {})
        bounds = f"up≤{fmt_optional_num(up.get('upper_bound_events_per_second'), '/s')}, blood≤{fmt_optional_num(blood.get('upper_bound_events_per_second'), '/s')}"
        lines.append(f"| {rate}/s, {up.get('events')} events | {fmt_num(up.get('end_to_end_events_per_second'), '/s')} | {fmt_num(blood.get('end_to_end_events_per_second'), '/s')} | {bounds} | `{up.get('passed')}` / `{blood.get('passed')}` |")
    cap = metric(after, "capture_measurement_overhead_ms") or {}
    lines.append("")
    lines.append(f"tmux capture overhead p95: upstream {fmt_ms(metric(cap, 'upstream', 'p95'))}, Blood {fmt_ms(metric(cap, 'blood', 'p95'))}; this overhead remains included in interactive latency rows.")

    lines.append("")
    lines.append("## Mixed workload")
    lines.append("")
    workload = metric(after, "mixed_30_minute_workload") or {}
    if workload.get("status") == "skipped":
        lines.append("BLOCKED/SKIPPED: this run used `--skip-workload`; no 30-minute claim is made.")
    else:
        lines.append("| Metric | Upstream | Blood after | after/upstream |")
        lines.append("| --- | ---: | ---: | --- |")
        up = workload.get("upstream", {})
        blood = workload.get("blood", {})
        for label, key, formatter in (
            ("wall seconds", "wall_seconds", lambda v: fmt_num(v, " s")),
            ("active CPU seconds", "cpu_seconds", lambda v: fmt_num(v, " s")),
            ("peak RSS", "peak_rss_kb", fmt_kb),
            ("memory growth", "memory_growth_kb", fmt_kb),
            ("completed turns", "completed_turns", lambda v: "FAIL" if v is None else str(int(v))),
            ("end child processes", "children_end", lambda v: "FAIL" if v is None else str(int(v))),
        ):
            a = up.get(key); b = blood.get(key)
            lines.append(f"| {label} | {formatter(a)} | {formatter(b)} | {ratio_text(b, a)} |")
        lines.append("")
        lines.append(f"failures: upstream `{up.get('failures')}`, Blood `{blood.get('failures')}`; compacts `{up.get('compact_count')}`/`{blood.get('compact_count')}`, resumes `{up.get('resume_count')}`/`{blood.get('resume_count')}`, cancellations `{up.get('cancel_turns')}`/`{blood.get('cancel_turns')}`.")

    memory_rows = metric(after, "memory_growth_after_session_switch_close") or {}
    lines.append("")
    lines.append("## Memory growth after session switch/close/new")
    lines.append("")
    lines.append("| Side | status | n | mean growth | max growth |")
    lines.append("| --- | --- | ---: | ---: | ---: |")
    for side in ("upstream", "blood"):
        row = memory_rows.get(side) or {}
        lines.append(f"| {side} | `{row.get('status')}` | {row.get('n', 0)} | {fmt_optional_num(row.get('mean_growth_kb'), ' KiB')} | {fmt_optional_num(row.get('max_growth_kb'), ' KiB')} |")

    lines.append("")
    lines.append("## Error/reconnect and output-loss audit")
    lines.append("")
    reconnect_rows = metric(after, "error_reconnect_rows") or {}
    for side in ("upstream", "blood"):
        rows = reconnect_rows.get(side) or []
        if rows:
            passed = sum(1 for row in rows if row.get("passed"))
            attempts = [row.get("provider_attempts") for row in rows]
            lines.append(f"{side}: {passed}/{len(rows)} reconnection rows passed; provider attempts per row: {attempts}.")
        else:
            lines.append(f"{side}: BLOCKED, no reconnection rows recorded.")
    output_audit = metric(after, "output_loss_audit") or {}
    behavior_rows = metric(after, "behavior_equivalence_before_timing") or {}
    up_behavior = behavior_rows.get("upstream") or {}
    blood_behavior = behavior_rows.get("blood") or {}
    exact_behavior_counts = (
        up_behavior.get("visible_counts") == blood_behavior.get("visible_counts")
        and up_behavior.get("provider_request_count") == blood_behavior.get("provider_request_count")
        and up_behavior.get("provider_agent_request_count") == blood_behavior.get("provider_agent_request_count")
    )
    audit_status = "passed" if output_audit.get("status") == "passed" and exact_behavior_counts else "failed"
    lines.append(f"output-loss audit: `{audit_status}` — {output_audit.get('method')}; exact visible/provider/agent request count equality `{exact_behavior_counts}`")
    lines.append("")
    lines.append("## Cancellation rows")
    lines.append("")
    for group, label in (("provider_cancel_rows", "provider"), ("bash_cancel_raw", "bash")):
        rows = metric(after, group, "blood") if group == "provider_cancel_rows" else metric(after, group, "rows", "blood")
        if rows:
            passed = sum(1 for row in rows if row.get("passed"))
            lines.append(f"Blood {label} cancellation: {passed}/{len(rows)} rows passed; failures are explicit in raw JSON.")
    lines.append("")
    lines.append("Negative results are intentional evidence, not target claims. `baseline PASS` compares Blood after with the same-run upstream binary; `optimization regression/improvement` compares Blood after with Blood before across separate paired runs and is sensitive to host load drift. Universal speed-up is not claimed.")
    out.write_text("\n".join(lines) + "\n")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
