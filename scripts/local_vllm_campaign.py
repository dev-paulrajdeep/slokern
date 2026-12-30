"""Run the frozen local vLLM search campaign through pre-reboot selection."""

import argparse
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import random
import statistics

import aiohttp
from pydantic import BaseModel, ConfigDict

from local_vllm_benchmark import (
    MAX_WAIT_SECONDS,
    URL,
    Run,
    bench,
    dump,
    fingerprint,
    fixture,
    scored_temperature,
    thermal_gate,
)
from slokern.contracts.enums import FeasibilityVerdict, RankingObjective
from slokern.contracts.metrics import MetricSet
from slokern.contracts.search import CandidateSummary, SearchResult
from slokern.contracts.spec import SLOSpec
from slokern.contracts.verdict import FeasibilityResult
from slokern.core.evaluator.evaluate import evaluate_slo
from slokern.core.search.candidate_id import generate_candidate_id
from slokern.core.search.grid import extract_ranking_metric
from slokern.core.search.rank import EvaluatedCandidate, rank_candidates


class Protocol(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    slo: SLOSpec
    requests: int
    offered_rate_rps: float
    rounds: int
    order_seed: int
    reference_gpu_temp_c: float
    prior_ttft_spread_ms: float
    campaign_deadline_s: int
    baseline: tuple[int, int]
    candidates: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class Attempt:
    name: str
    limits: tuple[int, int]
    round: int | None


@dataclass
class Observation:
    attempt: Attempt
    metric: MetricSet
    verdict: FeasibilityResult
    errors: int
    temperature_c: float


def candidate_id(limits):
    return generate_candidate_id(
        "Qwen/Qwen3-1.7B", "vllm",
        {"max_num_seqs": limits[0], "max_num_batched_tokens": limits[1]},
    )


def attempts_for(protocol, dry_run):
    settings = [protocol.baseline, *protocol.candidates]
    if len(settings) != 5 or len(set(settings)) != 5:
        raise ValueError("Expected five distinct configurations")
    if dry_run:
        return [Attempt(f"preflight-{i + 1:02d}", pair, None) for i, pair in enumerate(settings)]
    rng = random.Random(protocol.order_seed)
    schedule = []
    for round_index in range(1, protocol.rounds + 1):
        order = rng.sample(settings, len(settings))
        schedule.extend(Attempt(f"round-{round_index}-{index + 1:02d}", pair, round_index)
                        for index, pair in enumerate(order))
    return [*schedule, Attempt("repeat-baseline", protocol.baseline, None)]


@asynccontextmanager
async def managed_server(directory, limits):
    launcher_log = directory.parent / "launcher.log"
    with launcher_log.open("ab") as log:
        process = await asyncio.create_subprocess_exec(
            "bash", "scripts/local_vllm.sh", "baseline", str(directory), *(str(x) for x in limits),
            stdout=log, stderr=log,
        )
        try:
            async with asyncio.timeout(1200):
                while not (directory / "server.pid").is_file():
                    if process.returncode is not None:
                        raise RuntimeError(f"Server exited {process.returncode}. See {launcher_log}")
                    await asyncio.sleep(1)
            yield
        finally:
            if process.returncode is None:
                process.terminate()
            await asyncio.wait_for(process.wait(), timeout=60)


def observation_from(path, attempt, policy):
    summary = json.loads((path / "summary.json").read_text())
    metric = MetricSet.model_validate(summary["metrics"])
    # The achieved-rate SLO includes queue drain. The generator validity fields
    # still use the offer window so a server backlog is counted as a failure.
    achieved = summary["achieved_with_drain_rps"]
    metric = metric.model_copy(update={"request_throughput_rps": achieved, "achieved_load_rps": achieved})
    verdict = evaluate_slo(metric, policy)
    return Observation(attempt, metric, verdict, summary["failures"], summary["start_gpu"]["gpu_temp_c"])


async def measure(attempt, root, protocol, session, prompts, dry_run):
    directory = root / attempt.name
    measurement = directory / "measurement"
    if (measurement / "summary.json").exists() and not dry_run:
        return observation_from(measurement, attempt, protocol.slo), prompts
    if directory.exists():
        raise RuntimeError(f"Incomplete attempt retained at {directory}; inspect before resuming")
    directory.mkdir()
    server = directory / "server"
    print(f"{attempt.name} starting server with limits {attempt.limits}", flush=True)
    async with managed_server(server, attempt.limits):
        fp = await fingerprint(session, server, attempt.limits)
        dump(directory / "fingerprint.json", fp)
        if prompts is None:
            snapshot = (server / "model-snapshot.txt").read_text().strip()
            prompts = fixture(snapshot)
            dump(root / "prompts-seed-42.json", prompts)
        if dry_run:
            result = await bench(session, prompts[-16:],
                                 Run(directory / "probe", 1, 1, True, f"{root.name}-{attempt.name}-probe"),
                                 fp, await thermal_gate(None))
            if result["successful"] != 1:
                raise RuntimeError(f"Fixed-length probe failed for {attempt.limits}")
            print(f"{attempt.name} readback passed for {attempt.limits}", flush=True)
            return None, prompts
        warmup_prompts = prompts[-16:]
        warmup = await bench(session, warmup_prompts,
                             Run(directory / "warmup", 1, 8, True, f"{root.name}-{attempt.name}-warmup"),
                             fp, await thermal_gate(None))
        if warmup["successful"] != 8:
            raise RuntimeError(f"Warm-up validation failed for {attempt.limits}")
        start = await scored_temperature(session, warmup_prompts, directory, fp, f"{root.name}-{attempt.name}",
                                         protocol.reference_gpu_temp_c, await thermal_gate(None))
        await bench(session, prompts,
                    Run(measurement, protocol.offered_rate_rps, protocol.requests, run_id=f"{root.name}-{attempt.name}"),
                    fp, start)
        observation = observation_from(measurement, attempt, protocol.slo)
        dump(directory / "evaluation.json", observation.verdict.model_dump(mode="json"))
    print(f"{attempt.name} {observation.verdict.overall_verdict.value}, server stopped", flush=True)
    return observation, prompts


def combine_verdicts(observations):
    verdicts = [observation.verdict.overall_verdict for observation in observations]
    if FeasibilityVerdict.INCONCLUSIVE in verdicts:
        return FeasibilityVerdict.INCONCLUSIVE
    if FeasibilityVerdict.INFEASIBLE in verdicts:
        return FeasibilityVerdict.INFEASIBLE
    return FeasibilityVerdict.FEASIBLE


def percentile(metric, attribute):
    distribution = getattr(metric, attribute)
    return distribution.p95 if distribution is not None else None


def characterize(root, protocol, observations):
    rows = []
    summaries = {}
    evidence = []
    base_id = candidate_id(protocol.baseline)
    baseline_restarts = [percentile(run.metric, "ttft_ms") for run in observations
                         if run.attempt.limits == protocol.baseline]
    repeat = observations[-1]
    baseline_values = [value for value in baseline_restarts if value is not None]
    spread = max(baseline_values) - min(baseline_values) if baseline_values else 0
    tie = max(protocol.prior_ttft_spread_ms, spread)
    for limits in [protocol.baseline, *protocol.candidates]:
        runs = [observation for observation in observations
                if observation.attempt.limits == limits and observation.attempt.round is not None]
        if len(runs) != protocol.rounds:
            raise RuntimeError(f"Incomplete scored rounds for {limits}")
        cid = candidate_id(limits)
        verdict = combine_verdicts(runs)
        ttft = [percentile(run.metric, "ttft_ms") for run in runs]
        e2e = [percentile(run.metric, "e2e_latency_ms") for run in runs]
        median_ttft = statistics.median(ttft) if all(value is not None for value in ttft) else None
        median_e2e = statistics.median(e2e) if all(value is not None for value in e2e) else None
        if median_ttft is None:
            verdict = FeasibilityVerdict.INCONCLUSIVE
        representative = next((run.metric for run in runs if percentile(run.metric, "ttft_ms") == median_ttft),
                              runs[0].metric)
        ranking_metric = extract_ranking_metric(representative, RankingObjective.MIN_P95_TTFT)
        summary_metric = ranking_metric if verdict == FeasibilityVerdict.FEASIBLE else None
        summaries[cid] = CandidateSummary(verdict=verdict, ranking_metric=summary_metric)
        evidence.append(EvaluatedCandidate(cid, verdict, summary_metric, representative))
        rows.append({
            "candidate_id": cid, "limits": list(limits), "verdict": verdict.value,
            "median_p95_ttft_ms": median_ttft,
            "range_p95_ttft_ms": [min(ttft), max(ttft)] if median_ttft is not None else None,
            "median_p95_e2e_ms": median_e2e,
            "range_p95_e2e_ms": [min(e2e), max(e2e)] if median_e2e is not None else None,
            "achieved_rps": [run.metric.achieved_load_rps for run in runs],
            "errors": [run.errors for run in runs], "runs": [run.attempt.name for run in runs],
        })
    ranked = rank_candidates(evidence, RankingObjective.MIN_P95_TTFT, leading_tie_threshold=tie)
    selected = ranked[0].candidate_id if ranked else None
    rationale = (
        f"Selected the leading feasible candidate within the {tie:.3f} ms tie threshold; "
        "canonical candidate ID breaks leading ties."
        if selected else "No configuration met the frozen SLOs in all three rounds."
    )
    baseline_metric = summaries[base_id].ranking_metric
    if selected and baseline_metric is not None:
        best = min(item.ranking_metric for item in ranked if item.ranking_metric is not None)
        if baseline_metric - best <= tie:
            selected = base_id
            rationale = f"No measurable improvement over baseline within the {tie:.3f} ms tie threshold."
    if repeat.verdict.overall_verdict != FeasibilityVerdict.FEASIBLE or len(baseline_values) != protocol.rounds + 1:
        selected = None
        rationale = "The repeat baseline failed the frozen SLOs or baseline restart evidence is incomplete."
    result = SearchResult(
        experiment_id=root.name, baseline_candidate_id=base_id,
        tested_candidates=list(dict.fromkeys(candidate_id(observation.attempt.limits)
                                            for observation in observations if observation.attempt.round is not None)),
        candidate_summaries=summaries, ranking_objective=RankingObjective.MIN_P95_TTFT,
        selected_candidate_id=selected, selection_rationale=rationale, stopping_reason="space_exhausted",
    )
    dump(root / "search_result.json", result.model_dump(mode="json"))
    dump(root / "phase3-results.json", {
        "candidates": rows, "baseline_restart_p95_ttft_ms": baseline_restarts,
        "baseline_restart_spread_ms": spread, "tie_threshold_ms": tie,
        "repeat_baseline": {"run": repeat.attempt.name, "p95_ttft_ms": percentile(repeat.metric, "ttft_ms"),
                            "p95_e2e_ms": percentile(repeat.metric, "e2e_latency_ms"),
                            "achieved_rps": repeat.metric.achieved_load_rps, "errors": repeat.errors,
                            "verdict": repeat.verdict.overall_verdict.value},
        "selection": result.model_dump(mode="json"),
    })
    if selected is not None:
        chosen = next(row for row in rows if row["candidate_id"] == selected)
        dump(root / "frozen_selection.json", {
            "candidate_id": selected, "effective_limits": chosen["limits"],
            "baseline_limits": list(protocol.baseline), "frozen_slo": protocol.slo.model_dump(mode="json"),
            "offered_rate_rps": protocol.offered_rate_rps, "requests": protocol.requests,
            "tie_threshold_ms": tie, "verification": "NOT RUN",
        })
    print(rationale, flush=True)


async def main(root, dry_run):
    protocol = Protocol.model_validate_json(Path("experiments/configs/local_vllm_phase3.json").read_text())
    root.mkdir(parents=True, exist_ok=True)
    if (root / "search_result.json").exists():
        raise RuntimeError("This campaign has already completed")
    plan = attempts_for(protocol, dry_run)
    manifest = {"dry_run": dry_run, "protocol": protocol.model_dump(mode="json"),
                "attempts": [{"name": a.name, "limits": list(a.limits), "round": a.round} for a in plan]}
    manifest_path = root / "campaign.json"
    if manifest_path.exists():
        if json.loads(manifest_path.read_text()) != manifest or dry_run:
            raise RuntimeError("Existing campaign manifest does not match")
    else:
        dump(manifest_path, manifest)
    fixture_path = root / "prompts-seed-42.json"
    prompts = json.loads(fixture_path.read_text()) if fixture_path.is_file() else None
    observations = []
    async with asyncio.timeout(protocol.campaign_deadline_s):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=MAX_WAIT_SECONDS),
                                         connector=aiohttp.TCPConnector(limit=128)) as session:
            for attempt in plan:
                observation, prompts = await measure(attempt, root, protocol, session, prompts, dry_run)
                if observation is not None:
                    observations.append(observation)
    if not dry_run:
        characterize(root, protocol, observations)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="Read back and probe each configuration once")
    arguments = parser.parse_args()
    asyncio.run(main(arguments.root.resolve(), arguments.dry_run))
