"""
Purpose: `slokern report`: summarize legacy experiments (`search_result.json`) or capacity/bench runs (with `--compare` and `--json`).
Owner: Rajdeep (Architecture & Implementation)
Authority: Aligned with AGENTS.md Section 1, 3, 5, 8 and DEC-0014
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Optional

from slokern.contracts.config import CandidateConfig
from slokern.contracts.enums import FeasibilityVerdict
from slokern.contracts.report import BaselineSummary, SearchSummary
from slokern.contracts.run import RunRecord
from slokern.contracts.search import SearchResult
from slokern.contracts.spec import ExperimentSpec
from slokern.contracts.verification import VerificationRecord
from slokern.dashboard.loader import _strip_internal, build_comparison, load_dataset
from slokern.engine.reporting.report_builder import (
    build_report_artifact,
    write_report_artifacts,
)


def _fmt(val: Any, digits: int = 2, suffix: str = "") -> str:
    if val is None:
        return "MISSING"
    try:
        return f"{float(val):.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return str(val)


def _has_capacity_runs(path: Path) -> bool:
    return any(path.glob("*/launch.json")) or any(path.glob("*/*/launch.json")) or (path / "launch.json").is_file()


def _load_capacity_runs(path: Path) -> dict[str, Any]:
    if (path / "launch.json").is_file():
        return load_dataset(path.parent)
    return load_dataset(path)


def _report_capacity(
    experiment_path: Path,
    *,
    compare_path: Path | None = None,
    json_output: bool = False,
    output_dir: str | None = None,
) -> int:
    ds = _load_capacity_runs(experiment_path)
    runs = [_strip_internal(r) for r in ds["runs"]]
    if not runs:
        msg = f"No completed benchmark windows found under '{experiment_path}'."
        if json_output:
            print(json.dumps({"ok": False, "provenance": "MISSING", "error": msg}))
        else:
            print(f"[ERROR] {msg}", file=sys.stderr)
        return 1

    comparison: dict[str, Any]
    if compare_path is not None:
        if not compare_path.exists() or not compare_path.is_dir():
            msg = f"Compare directory not found: {compare_path}"
            if json_output:
                print(json.dumps({"ok": False, "error": msg}))
            else:
                print(f"[ERROR] {msg}", file=sys.stderr)
            return 1
        ds_b = _load_capacity_runs(compare_path)
        runs_b = [_strip_internal(r) for r in ds_b["runs"]]
        tagged_a = [{**r, "profile": "baseline"} for r in runs if r.get("verdict") == "FEASIBLE"]
        tagged_b = [{**r, "profile": "tuned"} for r in runs_b if r.get("verdict") == "FEASIBLE"]
        comparison = {
            "mode": "two_dir",
            "dir_a": str(experiment_path),
            "dir_b": str(compare_path),
            **build_comparison(tagged_a + tagged_b),
        }
    else:
        comparison = {"mode": "within_dir", **build_comparison(runs)}

    payload = {
        "ok": True,
        "format": "capacity",
        "provenance": ds["provenance"],
        "source": str(experiment_path),
        "run_count": len(runs),
        "slo": ds["slo"],
        "runs": runs,
        "comparison": comparison,
    }

    if output_dir:
        out_p = Path(output_dir)
        out_p.mkdir(parents=True, exist_ok=True)
        (out_p / "summary.json").write_text(json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8")

    if json_output:
        print(json.dumps(payload, indent=2, allow_nan=False))
        return 0

    print(f"SLOKern Capacity Report [{ds['provenance']}] — {experiment_path} ({len(runs)} run(s))")
    print("-" * 96)
    print(f"{'RUN':<30} {'PROF':<9} {'OFFER':>6} {'ACH':>6} {'TTFT95':>7} {'E2E95':>8} {'ITL99':>7} {'VRAM':>7} {'VERDICT':<12}")
    for r in runs:
        print(
            f"{str(r.get('display_name') or r['run_id'])[:29]:<30} "
            f"{str(r.get('profile') or '-'):<9} "
            f"{_fmt(r.get('offered_rps'), 2):>6} "
            f"{_fmt(r.get('achieved_rps'), 2):>6} "
            f"{_fmt(r.get('ttft_p95_ms'), 1):>7} "
            f"{_fmt(r.get('e2e_p95_ms'), 1):>8} "
            f"{_fmt(r.get('itl_p99_ms'), 1):>7} "
            f"{_fmt(r.get('peak_mib'), 0):>7} "
            f"{str(r.get('verdict') or 'MISSING'):<12}"
        )

    if comparison.get("status") == "OK":
        bm = comparison["baseline"]["metrics"]
        tm = comparison["tuned"]["metrics"]
        print("-" * 96)
        print("Baseline vs Tuned (FEASIBLE peak-rate means):")
        for key, label, unit in (
            ("achieved_rps", "Achieved req/s", "req/s"),
            ("output_tok_s", "Output tok/s", "tok/s"),
            ("ttft_p95_ms", "TTFT p95", "ms"),
            ("e2e_p95_ms", "E2E p95", "ms"),
            ("itl_p95_ms", "ITL p95", "ms"),
            ("itl_p99_ms", "ITL p99", "ms"),
            ("peak_mib", "Peak VRAM", "MiB"),
            ("avg_watts", "Avg power", "W"),
        ):
            bv, tv = bm[key]["mean"], tm[key]["mean"]
            print(f"  {label:<16} {_fmt(bv, 2):>10} -> {_fmt(tv, 2):>10} {unit}")
        if comparison.get("tradeoffs"):
            print("Tradeoffs:")
            for note in comparison["tradeoffs"]:
                print(f"  - {note}")
    return 0


def report_command(
    experiment_dir: str,
    output_dir: Optional[str] = None,
    compare_dir: Optional[str] = None,
    json_output: bool = False,
) -> int:
    """
    Compiles an immutable ReportArtifact for legacy search_result.json experiments,
    or summarizes/compares capacity/bench run directories.
    """
    exp_path = Path(experiment_dir)
    if not exp_path.exists() or not exp_path.is_dir():
        msg = f"Experiment directory not found: {experiment_dir}"
        if json_output:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"[ERROR] {msg}", file=sys.stderr)
        return 1

    search_res_path = exp_path / "search_result.json"
    if not search_res_path.exists():
        if _has_capacity_runs(exp_path) or compare_dir is not None:
            return _report_capacity(
                exp_path,
                compare_path=Path(compare_dir) if compare_dir else None,
                json_output=json_output,
                output_dir=output_dir,
            )
        msg = f"Required search_result.json not found in {experiment_dir} (no launch.json capacity runs found either)"
        if json_output:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"[ERROR] {msg}", file=sys.stderr)
        return 1

    verif_record_path = exp_path / "verification_record.json"
    spec_candidates = [
        exp_path / "experiment_spec.json",
        exp_path / "spec.json",
        exp_path.parent / "experiment_spec.json",
    ]
    spec_path = next((p for p in spec_candidates if p.exists()), None)

    try:
        search_result = SearchResult.model_validate_json(search_res_path.read_text(encoding="utf-8"))
        verif_record = (
            VerificationRecord.model_validate_json(verif_record_path.read_text(encoding="utf-8"))
            if verif_record_path.exists()
            else None
        )

        if spec_path and spec_path.exists():
            spec = ExperimentSpec.model_validate_json(spec_path.read_text(encoding="utf-8"))
        else:
            from slokern.contracts.enums import ArrivalMode
            from slokern.contracts.spec import (
                ExperimentBudget,
                ExperimentVerificationPolicy,
                SLOSpec,
                WorkloadSpec,
            )

            spec = ExperimentSpec(
                experiment_id=search_result.experiment_id,
                workload=WorkloadSpec(
                    schema_version="1.0.0",
                    workload_name=f"workload-{search_result.experiment_id}",
                    fixture_id="fix-default",
                    arrival_mode=ArrivalMode.CONSTANT,
                    target_offered_rate=10.0,
                    concurrency_limit=4,
                    warmup_duration_s=1,
                    measurement_duration_s=1,
                    max_input_tokens=128,
                    max_output_tokens=32,
                ),
                slo=SLOSpec(slo_id="slo-default", constraints=[], min_sample_count=1),
                search_space={},
                budget=ExperimentBudget(max_candidates=5, max_wallclock_seconds=300),
                verification_policy=ExperimentVerificationPolicy(),
            )
    except Exception as exc:
        print(f"[ERROR] Failed to load experiment artifacts: {exc}", file=sys.stderr)
        return 1

    baseline_cand_id = search_result.baseline_candidate_id
    baseline_summary_entry = search_result.candidate_summaries.get(baseline_cand_id)
    baseline_verdict = (
        baseline_summary_entry.verdict if baseline_summary_entry else FeasibilityVerdict.FEASIBLE
    )

    baseline = BaselineSummary(
        baseline_candidate_id=baseline_cand_id,
        verdict=baseline_verdict,
        metrics={"ranking_metric": baseline_summary_entry.ranking_metric if baseline_summary_entry else "N/A"},
    )

    tested = search_result.tested_candidates
    rejected = [
        cid for cid, s in search_result.candidate_summaries.items()
        if s.verdict != FeasibilityVerdict.FEASIBLE
    ]
    rankings = [
        cid for cid in tested
        if search_result.candidate_summaries.get(cid)
        and search_result.candidate_summaries[cid].verdict == FeasibilityVerdict.FEASIBLE
    ]

    search_sum = SearchSummary(
        tested_candidates=tested,
        rejected_options=rejected,
        rankings=rankings,
    )

    candidate_configs: dict[str, CandidateConfig] = {}
    artifacts_map = {
        "search_result": search_res_path.relative_to(exp_path).as_posix(),
    }
    if verif_record_path.exists():
        artifacts_map["verification_record"] = verif_record_path.relative_to(exp_path).as_posix()

    runs_dir = exp_path / "runs"
    if runs_dir.exists():
        for run_record_path in sorted(runs_dir.glob("*/run_record.json")):
            run_record = RunRecord.model_validate_json(run_record_path.read_text(encoding="utf-8"))
            if run_record.experiment_id != search_result.experiment_id:
                continue
            run_dir = run_record_path.parent
            applied_config_path = run_dir / "applied_config.json"
            if applied_config_path.exists():
                candidate_config = CandidateConfig.model_validate_json(
                    applied_config_path.read_text(encoding="utf-8")
                )
                candidate_configs.setdefault(run_record.candidate_id, candidate_config)
            raw_trace_path = run_dir / "raw_measurements.jsonl"
            if raw_trace_path.exists():
                artifacts_map[f"raw_trace_{run_record.run_id}"] = raw_trace_path.relative_to(exp_path).as_posix()

    selected_cand = candidate_configs.get(search_result.selected_candidate_id or "")
    provenance_config = selected_cand or candidate_configs.get(baseline_cand_id)
    if provenance_config:
        env_fp = dict(provenance_config.environment_fingerprint)
        env_fp["evidence_classification"] = (
            "DEMO DATA" if env_fp.get("is_simulated") is True else "LIVE"
        )
    else:
        env_fp = {
            "runtime_name": "unknown",
            "is_simulated": None,
            "evidence_classification": "UNVERIFIED",
            "provenance_note": "No applied_config.json was available for the selected or baseline run.",
        }

    limits = {
        "search_space": "2x2 bounded grid",
        "capability_gating": "BLK-17 strictly enforced",
    }
    cost_basis = "Mode B: GPU-seconds per request proxy (no authoritative cloud monetary pricing published)"

    report = build_report_artifact(
        experiment_spec=spec,
        baseline_summary=baseline,
        search_summary=search_sum,
        selected_candidate=selected_cand,
        verification_record=verif_record,
        environment_fingerprint=env_fp,
        limitations_disclosed=limits,
        cost_accounting_basis=cost_basis,
        artifact_paths=artifacts_map,
    )

    target_dir = Path(output_dir) if output_dir else exp_path
    json_path, md_path = write_report_artifacts(report, target_dir)

    if json_output:
        print(json.dumps({
            "ok": True,
            "format": "legacy_experiment",
            "json_path": str(json_path),
            "markdown_path": str(md_path),
        }, indent=2))
        return 0

    print("[OK] Report successfully published:")
    print(f"  Report Artifact (JSON): {json_path}")
    print(f"  Markdown Report:        {md_path}")
    return 0
