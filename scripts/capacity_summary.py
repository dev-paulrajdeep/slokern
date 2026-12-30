"""Recompute each completed window from its immutable local request stream."""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean

from slokern.core.metrics.capacity import score
from slokern.core.metrics.percentiles import calculate_percentiles


def read(path):
    return json.loads(path.read_text())


def _enrich_metrics(summary, rows, active):
    ok_rows = [r for r in rows if not r["error"] and r["status"] == 200]
    duration = summary["seconds"]
    good = len(ok_rows)
    total_in_tokens = sum(r["usage"]["prompt_tokens"] for r in ok_rows)
    total_out_tokens = sum(r["usage"]["completion_tokens"] for r in ok_rows)
    input_tok_s = total_in_tokens / duration
    output_tok_s = total_out_tokens / duration
    total_tok_s = (total_in_tokens + total_out_tokens) / duration

    peak_mib = max(s["used_mib"] for s in active)
    output_tok_s_per_gib = output_tok_s / (peak_mib / 1024.0) if peak_mib > 0 else None

    ttft = [(r["groups"][0][0] - r["due"]) * 1000 for r in ok_rows]
    e2e = [(r["end"] - r["due"]) * 1000 for r in ok_rows]
    ttft_stats = calculate_percentiles(ttft)
    e2e_stats = calculate_percentiles(e2e)

    if summary["grouped_requests"]:
        itl_mean_ms = itl_p50_ms = itl_p99_ms = itl_max_ms = None
    else:
        itl = []
        for r in ok_rows:
            times = [stamp for stamp, _ in r["groups"]]
            itl.extend((b - a) * 1000 for a, b in zip(times, times[1:]))
        itl_stats = calculate_percentiles(itl)
        itl_mean_ms = itl_stats.mean
        itl_p50_ms = itl_stats.p50
        itl_p99_ms = itl_stats.p99
        itl_max_ms = itl_stats.max

    watts_vals = [s["watts"] for s in active if "watts" in s]
    watts_stats = calculate_percentiles(watts_vals)
    avg_watts = watts_stats.mean
    p95_watts = watts_stats.p95
    energy_j = avg_watts * duration if avg_watts is not None else None
    output_tok_per_j = total_out_tokens / energy_j if energy_j and energy_j > 0 else None
    total_tok_per_j = (total_in_tokens + total_out_tokens) / energy_j if energy_j and energy_j > 0 else None
    j_per_req = energy_j / good if energy_j is not None and good > 0 else None

    sm_vals = [s["sm_mhz"] for s in active if "sm_mhz" in s]
    avg_sm_mhz = mean(sm_vals) if sm_vals else None
    gpu_pct_p95 = calculate_percentiles([s["gpu_pct"] for s in active if "gpu_pct" in s]).p95
    mem_pct_p95 = calculate_percentiles([s["mem_pct"] for s in active if "mem_pct" in s]).p95

    cpu_by_pid = defaultdict(list)
    for s in active:
        for pid, pct in (s.get("cpu_pct") or {}).items():
            cpu_by_pid[str(pid)].append(float(pct))
    min_presence = max(1, len(active) // 2)
    persistent = [vals for vals in cpu_by_pid.values() if len(vals) >= min_presence]
    candidates = persistent if persistent else list(cpu_by_pid.values())
    enginecore_cpu_avg = max((mean(vals) for vals in candidates), default=None)

    summary.update(
        input_tok_s=input_tok_s,
        output_tok_s=output_tok_s,
        total_tok_s=total_tok_s,
        output_tok_s_per_gib=output_tok_s_per_gib,
        output_tok_per_j=output_tok_per_j,
        total_tok_per_j=total_tok_per_j,
        j_per_req=j_per_req,
        ttft_p50_ms=ttft_stats.p50,
        ttft_p99_ms=ttft_stats.p99,
        e2e_p50_ms=e2e_stats.p50,
        e2e_p99_ms=e2e_stats.p99,
        itl_mean_ms=itl_mean_ms,
        itl_p50_ms=itl_p50_ms,
        itl_p99_ms=itl_p99_ms,
        itl_max_ms=itl_max_ms,
        avg_watts=avg_watts,
        p95_watts=p95_watts,
        avg_sm_mhz=avg_sm_mhz,
        gpu_pct_p95=gpu_pct_p95,
        mem_pct_p95=mem_pct_p95,
        enginecore_cpu_avg=enginecore_cpu_avg,
    )


def summarize(root):
    for launch in sorted(root.glob("*/launch.json")):
        arm = launch.parent
        settings = read(launch)
        samples = [json.loads(line) for line in (arm/"host.jsonl").open()]
        for path in sorted(arm.glob("*/metrics.json")):
            trial = path.parent
            plan = read(trial/"schedule.json")
            if plan["warm"]:
                continue
            rows = [json.loads(line) for line in (trial/"requests.jsonl").open()]
            summary = score(rows, plan["rate"], plan["count"], settings["policy"], sweep=plan["sweep"])
            if summary != read(path):
                raise ValueError(f"mismatched metrics {trial}")
            active = [s for s in samples if plan["start"] <= s["t"] <= max(r["end"] for r in rows)]
            if not active:
                raise ValueError("missing telemetry")
            summary.update(run=arm.name+"/"+trial.name, commit=settings["commit"],
                           first_c=read(arm/(trial.name+"-before.json"))["temp_c"],
                           peak_mib=max(s["used_mib"] for s in active),
                           peak_c=max(s["temp_c"] for s in active),
                           min_sm_mhz=min(s["sm_mhz"] for s in active),
                           sw_power_cap_frac=sum(1 for s in active if s.get("reasons", 0) & 0x04) / len(active))
            for key in ("gpu_pct","mem_pct","sm_mhz","watts","num_requests_running",
                        "num_requests_waiting","kv_cache_usage_perc","num_preemptions_total"):
                values = [s[key] for s in active if key in s]
                summary[key] = calculate_percentiles(values).p95
            _enrich_metrics(summary, rows, active)
            yield summary


if __name__ == "__main__":
    results = list(summarize(Path(sys.argv[1])))
    if results:
        writer = csv.DictWriter(sys.stdout, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)
