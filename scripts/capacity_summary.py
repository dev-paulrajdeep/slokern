"""Recompute each completed window from its immutable local request stream."""
import csv
import json
import sys
from pathlib import Path

from slokern.core.metrics.capacity import score
from slokern.core.metrics.percentiles import calculate_percentiles


def read(path):
    return json.loads(path.read_text())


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
            yield summary


if __name__ == "__main__":
    results = list(summarize(Path(sys.argv[1])))
    if results:
        writer = csv.DictWriter(sys.stdout, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)
