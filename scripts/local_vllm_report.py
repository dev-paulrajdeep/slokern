"""Generate Phase 2 Markdown tables and an SLO proposal from request traces."""

import argparse
import json
import math
from pathlib import Path
import statistics

from slokern.contracts.evidence import RawRequestMeasurement
from slokern.core.metrics.aggregate import calculate_metrics


def read_jsonl(path):
    with path.open() as source:
        for line in source:
            yield json.loads(line)


def run_result(path, rate):
    rows = [RawRequestMeasurement.model_validate(row) for row in read_jsonl(path / "requests.jsonl")]
    if not rows:
        raise ValueError(f"Missing requests in {path.name}")
    offered_duration = len(rows) / rate
    start = min(row.scheduled_at for row in rows)
    completed = max(row.completed_at for row in rows)
    metrics = calculate_metrics(rows, measurement_duration_s=offered_duration, target_offered_rate=rate)
    success = sum(row.error_type is None and row.http_status == 200 for row in rows)
    tokens = {f"{row.input_tokens}/{row.output_tokens}" for row in rows if row.error_type is None}
    telemetry = list(read_jsonl(path / "telemetry.jsonl"))
    if not telemetry or not all(sample["ac_online"] for sample in telemetry):
        raise ValueError(f"Missing AC power evidence in {path.name}")
    return {
        "name": path.name, "attempted": len(rows), "offered": rate,
        "achieved": success / max(offered_duration, completed - start),
        "ttft": metrics.ttft_ms.p95 if metrics.ttft_ms else None,
        "e2e": metrics.e2e_latency_ms.p95 if metrics.e2e_latency_ms else None,
        "errors": len(rows) - success, "token_pairs": ", ".join(sorted(tokens)),
        "temperature": telemetry[0]["gpu_temp_c"],
    }


def token_timing_audit(paths):
    total = exact = coalesced = 0
    for path in paths:
        for request in read_jsonl(path / "sse.jsonl"):
            if request["error_detail"] is not None:
                continue
            total += 1
            groups = [
                choice["token_ids"]
                for _, event in request["events"] if isinstance(event, dict)
                for choice in event.get("choices", []) if choice.get("token_ids")
            ]
            exact += sum(map(len, groups)) == request["usage"].get("completion_tokens")
            coalesced += any(len(group) > 1 for group in groups)
    return total, exact, coalesced


def number(value):
    return "—" if value is None else f"{value:.2f}"


def rows_table(rows, reasons=None):
    header = "| Run | Requests | Offered req/s | Achieved req/s | p95 TTFT ms | p95 E2E ms | Errors | Server tokens in/out | First GPU sample °C |"
    rule = "|---|---:|---:|---:|---:|---:|---:|---|---:|"
    if reasons is not None:
        header += " Knee signals |"
        rule += "---|"
    lines = [header, rule]
    for row in rows:
        line = (f"| {row['name']} | {row['attempted']} | {number(row['offered'])} | {number(row['achieved'])} | "
                f"{number(row['ttft'])} | {number(row['e2e'])} | {row['errors']} | {row['token_pairs']} | "
                f"{number(row['temperature'])} |")
        if reasons is not None:
            line += f" {', '.join(reasons[row['name']]) or '—'} |"
        lines.append(line)
    return "\n".join(lines)


def proposal(baselines, rate):
    latency = {}
    for name, key in (("ttft_ms", "ttft"), ("e2e_latency_ms", "e2e")):
        series = [row[key] for row in baselines]
        if any(value is None for value in series):
            raise ValueError("Five valid baseline percentiles are required")
        low, high = min(series), max(series)
        spread = high - low
        latency[name] = {"median_p95_ms": statistics.median(series), "min_p95_ms": low,
                         "max_p95_ms": high, "range_p95_ms": spread,
                         "proposed_p95_limit_ms": math.ceil(high + spread)}
    return {
        "state": "proposed",
        "latency_statistics": latency,
        "proposed_error_rate_limit": max(0.01, max(row["errors"] / row["attempted"] for row in baselines)),
        "proposed_request_throughput_floor_rps": round(0.95 * rate, 6),
        "proposed_minimum_valid_requests": math.ceil(0.95 * min(row["attempted"] for row in baselines)),
    }


def report(root, output, *, phase3=False):
    sweep = json.loads((root / "sweep.json").read_text())
    fp = json.loads((root / "fingerprint.json").read_text())
    knee = sweep["confirmed_knee_rps"]
    rate = 0.75 * knee
    pilot = [run_result(root / row["run"], row["rate"]) for row in sweep["runs"]]
    paths = sorted(root.glob("baseline-*"))
    if len(paths) != 5:
        raise ValueError("Expected five baseline trace directories")
    baselines = [run_result(path, rate) for path in paths]
    slos = proposal(baselines, rate)
    n, exact, coalesced = token_timing_audit(paths)
    stats = slos["latency_statistics"]
    cross_path = root / "vllm-cross-check.json"
    cross = json.loads(cross_path.read_text()) if cross_path.exists() else None
    cross_text = (
        f"The separate vLLM CLI cross-check completed {cross.get('completed', 'unknown')} requests. "
        f"It reported p95 TTFT {number(cross.get('p95_ttft_ms'))} ms and achieved "
        f"{number(cross.get('request_throughput'))} requests/s. Its gamma-distributed intervals differ "
        "from the SLOKern client’s constant arrivals."
        if cross else "There is no completed independent vLLM CLI cross-check artifact for this run."
    )
    lines = [
        "# Local vLLM benchmark report",
        "",
        "## Question",
        "",
        "At what offered rate does the fixed local Qwen3 BF16 baseline begin to queue or lose delivery, "
        "and how repeatable is its latency below that point?",
        "",
        "## Setup and method",
        "",
        f"GPU readback reported {fp['gpu'][1]} (name, total MiB, driver, compute capability). The host ran "
        f"{fp['system']['os_release']} with kernel {fp['system']['kernel']} and CPython "
        f"{fp['system']['python']}. {fp['runtime_preflight'][0]}. The model and tokenizer revision was "
        f"{fp['model_revision']}. The engine reported 4 sequences and 1024 batched tokens, "
        f"{fp['effective_attention']}, and disabled FlashInfer sampling.",
        "",
        "The client used seeded chat prompts, constant open-loop arrivals, and server usage to validate "
        "512 prompt and 64 generated tokens per successful request. Warm-up traces are separate. "
        "Errors, timeouts, and usage mismatches count as failures. Achieved rate divides successful "
        "completions by the larger of the offered window and the elapsed time through the last completion. "
        "The knee required a repeated delivery, queue-growth, or p95 TTFT signal at that rate. "
        "Five scored runs used AC power and a 2 °C tolerance from the first run’s starting temperature.",
        "",
        "## Results",
        "",
        f"The first confirmed knee was **{knee:g} requests/s**. The scored offer was **{rate:g} requests/s**.",
        "",
        rows_table(pilot, {row["run"]: row["reasons"] for row in sweep["runs"]}),
        "",
        "Any nominal sweep points above the confirmed knee were collected after scoring and did not determine the scored rate.",
        "The higher-rate points show overload for this client/server pair. They include deadline failures and "
        "may include waiting for one of the client's 128 HTTP connections.",
        "",
        rows_table(baselines),
        "",
        f"p95 TTFT had median {stats['ttft_ms']['median_p95_ms']:.2f} ms and range "
        f"{stats['ttft_ms']['min_p95_ms']:.2f}–{stats['ttft_ms']['max_p95_ms']:.2f} ms across the five "
        f"runs. The max–min spread was {stats['ttft_ms']['range_p95_ms']:.2f} ms.",
        "",
        cross_text,
        "",
        "## Proposed SLOs",
        "",
        "Each p95 latency limit is the worst baseline p95 plus its max–min spread, rounded up to a "
        "whole millisecond. The error ceiling is 1% or the worst observed baseline rate, whichever is "
        "higher. Require at least 95% of the offered rate and 95% valid requests. The throughput floor "
        "uses SLOKern's declared offer window; the achieved rates in the tables include drain.",
        "The approved Phase 3 limits are listed below." if phase3 else "Approval is pending.",
        "",
        f"- p95 TTFT ≤ {stats['ttft_ms']['proposed_p95_limit_ms']} ms",
        f"- p95 end-to-end latency ≤ {stats['e2e_latency_ms']['proposed_p95_limit_ms']} ms",
        f"- Error rate ≤ {slos['proposed_error_rate_limit']:.2%}",
        f"- Achieved request rate ≥ {slos['proposed_request_throughput_floor_rps']:g} requests/s",
        f"- Valid request count ≥ {slos['proposed_minimum_valid_requests']}",
        "",
        "## Limitations",
        "",
        "The load generator, telemetry sampler, desktop, and server share the laptop. Results apply to "
        "the fixed local workload and runtime. The campaign retained its first scored run after an inter-run "
        "cooldown overshot the target band. Separate warm-ups restored the band before scoring resumed. "
        "There is no ITL SLO. In the SSE traces, "
        f"{exact}/{n} successful requests had token-ID counts matching server usage, and {coalesced} "
        "requests had events containing multiple token IDs. SSE timestamps are client arrivals. "
        "Phase 2 produced no candidate comparison or verified winner.",
        "",
        "## Reproduce",
        "",
        "From a clone containing the Phase 2 scripts, run bash scripts/local_vllm.sh phase2 from an "
        "AC-powered Linux host with NVIDIA GPU access. It installs the pinned environment and downloads "
        "the pinned model on first run. Generate this report with the workspace Python, PYTHONPATH=src, "
        "and arguments scripts/local_vllm_report.py RUN_DIR --output REPORT.md. The generator reads request "
        "JSONL, SSE logs, and telemetry. Check artifacts and logs for tokens, usernames, and private paths "
        "before publication.",
        "",
    ]
    output.write_text("\n".join(lines))
    (root / "slo-proposal.json").write_text(json.dumps(slos, indent=2) + "\n")


def append_campaign(campaign, output):
    manifest = json.loads((campaign / "campaign.json").read_text())
    results = json.loads((campaign / "phase3-results.json").read_text())
    rate = manifest["protocol"]["offered_rate_rps"]
    policy = manifest["protocol"]["slo"]
    thresholds = ", ".join(
        f"{rule['metric_name']} {rule['operator']} {rule['threshold']:g} {rule['unit']}"
        for rule in policy["constraints"]
    )
    rows = []
    round_rows = {}
    for attempt in manifest["attempts"]:
        row = run_result(campaign / attempt["name"] / "measurement", rate)
        verdict = json.loads((campaign / attempt["name"] / "evaluation.json").read_text())["overall_verdict"]
        row["name"] = f"{attempt['name']} ({', '.join(map(str, attempt['limits']))}) {verdict}"
        rows.append(row)
        if attempt["round"] is not None:
            round_rows.setdefault(tuple(attempt["limits"]), []).append(row)
    lines = [
        "", "## Phase 3 results", "",
        f"The frozen SLO specifies {thresholds}, with at least {policy['min_sample_count']} "
        f"valid requests per {manifest['protocol']['requests']} attempts.",
        "",
        "The five configurations each ran in three seeded, randomly ordered rounds. "
        "The final repeat baseline checked restart drift. Every scored run used a fresh server.",
        "",
        rows_table(rows),
        "",
        "| Sequences / batched tokens | Feasibility | Median p95 TTFT ms | TTFT range ms | "
        "Median p95 E2E ms | E2E range ms | Achieved requests/s by round | Errors by round |",
        "|---|---|---:|---|---:|---|---|---|",
    ]

    def span(values):
        return "–".join(number(value) for value in values) if values else "—"

    def distribution(samples, metric):
        values = [sample[metric] for sample in samples]
        if not values or any(value is None for value in values):
            return None, None
        return statistics.median(values), [min(values), max(values)]

    for candidate in results["candidates"]:
        samples = round_rows[tuple(candidate["limits"])]
        ttft, ttft_range = distribution(samples, "ttft")
        e2e, e2e_range = distribution(samples, "e2e")
        lines.append(
            f"| {' / '.join(map(str, candidate['limits']))} | {candidate['verdict']} | "
            f"{number(ttft)} | {span(ttft_range)} | "
            f"{number(e2e)} | {span(e2e_range)} | "
            f"{', '.join(number(sample['achieved']) for sample in samples)} | "
            f"{', '.join(str(sample['errors']) for sample in samples)} |"
        )
    lines.extend([
        "", f"The baseline restart spread was {results['baseline_restart_spread_ms']:.2f} ms. "
        f"The tie threshold was {results['tie_threshold_ms']:.2f} ms.",
        "", results["selection"]["selection_rationale"],
        "", "The selected configuration, if any, awaits fresh post-reboot verification.", "",
    ])
    with output.open("a") as stream:
        stream.write("\n".join(lines))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--phase3", type=Path, help="Append a completed Phase 3 campaign")
    args = parser.parse_args()
    report(args.run_directory, args.output, phase3=args.phase3 is not None)
    if args.phase3:
        append_campaign(args.phase3, args.output)
