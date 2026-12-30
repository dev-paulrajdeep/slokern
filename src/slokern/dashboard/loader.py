"""
Purpose: Read-only run loader for SLOKern capacity/bench artifacts and explicit DEMO fixture.
Owner: Rajdeep
"""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from statistics import mean
from typing import Any

from slokern.core.metrics.capacity import score
from slokern.core.metrics.percentiles import calculate_percentiles


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.is_file():
        return rows
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                obj = json.loads(s)
                if isinstance(obj, dict):
                    rows.append(obj)
    except Exception:
        return []
    return rows


def _infer_profile(name: str, launch: dict[str, Any] | None = None) -> str:
    if launch and isinstance(launch.get("preset"), str):
        p = launch["preset"].lower()
        if "base" in p:
            return "baseline"
        if any(k in p for k in ("best", "tuned", "rtx5060", "opt")):
            return "tuned"
    low = name.lower()
    if "base" in low:
        return "baseline"
    if any(k in low for k in ("best", "tuned", "rtx5060", "lptt172")):
        return "tuned"
    return "candidate"


def _compute_run_record(arm_dir: Path, trial_dir: Path, root: Path) -> dict[str, Any] | None:
    launch = _read_json(arm_dir / "launch.json") or {}
    plan = _read_json(trial_dir / "schedule.json")
    if plan is None or plan.get("warm") is True:
        return None

    metrics_file = _read_json(trial_dir / "metrics.json")
    rows = _read_jsonl(trial_dir / "requests.jsonl")
    policy = launch.get("policy") or {}
    slo = policy.get("slo") or {}

    summary: dict[str, Any] | None = None
    if rows and policy and "count" in plan and "rate" in plan:
        try:
            summary = score(rows, float(plan["rate"]), int(plan["count"]), policy, sweep=bool(plan.get("sweep", True)))
        except Exception:
            summary = metrics_file
    else:
        summary = metrics_file

    if summary is None:
        return None

    ok_rows = [r for r in rows if not r.get("error") and r.get("status") == 200]
    duration = summary.get("seconds") or None
    input_tok_s = output_tok_s = total_tok_s = None
    ttft_p50 = ttft_p99 = e2e_p50 = e2e_p99 = None
    itl_mean = itl_p50 = itl_p99 = itl_max = None
    if ok_rows and duration and duration > 0:
        in_tok = sum((r.get("usage") or {}).get("prompt_tokens", 0) for r in ok_rows)
        out_tok = sum((r.get("usage") or {}).get("completion_tokens", 0) for r in ok_rows)
        if in_tok > 0:
            input_tok_s = in_tok / duration
        if out_tok > 0:
            output_tok_s = out_tok / duration
        if in_tok > 0 or out_tok > 0:
            total_tok_s = (in_tok + out_tok) / duration
        ttft_vals = [(r["groups"][0][0] - r["due"]) * 1000 for r in ok_rows if r.get("groups")]
        e2e_vals = [(r["end"] - r["due"]) * 1000 for r in ok_rows if "end" in r and "due" in r]
        if ttft_vals:
            ts = calculate_percentiles(ttft_vals)
            ttft_p50, ttft_p99 = ts.p50, ts.p99
        if e2e_vals:
            es = calculate_percentiles(e2e_vals)
            e2e_p50, e2e_p99 = es.p50, es.p99
        if not summary.get("grouped_requests"):
            itl_vals: list[float] = []
            for r in ok_rows:
                groups = r.get("groups") or []
                times = [stamp for stamp, _ in groups]
                itl_vals.extend((b - a) * 1000 for a, b in zip(times, times[1:]))
            if itl_vals:
                itls = calculate_percentiles(itl_vals)
                itl_mean, itl_p50, itl_p99, itl_max = itls.mean, itls.p50, itls.p99, itls.max

    host_samples = _read_jsonl(arm_dir / "host.jsonl")
    t_start = plan.get("start")
    t_end = max((r["end"] for r in rows if "end" in r), default=None)
    if t_start is not None and t_end is not None and host_samples:
        active = [s for s in host_samples if "t" in s and t_start <= s["t"] <= t_end]
    else:
        active = host_samples

    peak_mib = avg_watts = peak_c = sw_cap_frac = avg_sm_mhz = None
    telemetry_status = "MISSING"
    if active:
        telemetry_status = "MEASURED"
        mibs = [s["used_mib"] for s in active if s.get("used_mib") is not None]
        watts = [s["watts"] for s in active if s.get("watts") is not None]
        temps = [s["temp_c"] for s in active if s.get("temp_c") is not None]
        sms = [s["sm_mhz"] for s in active if s.get("sm_mhz") is not None]
        reasons_list = [s["reasons"] for s in active if s.get("reasons") is not None]
        peak_mib = max(mibs) if mibs else None
        avg_watts = mean(watts) if watts else None
        peak_c = max(temps) if temps else None
        avg_sm_mhz = mean(sms) if sms else None
        if reasons_list:
            sw_cap_frac = sum(1 for r in reasons_list if int(r) & 0x04) / len(reasons_list)

    rel_id = f"{arm_dir.name}__{trial_dir.name}"
    if arm_dir.parent != root:
        rel_id = f"{arm_dir.parent.name}__{rel_id}"

    provenance = str(launch.get("provenance") or "MEASURED").upper()
    if provenance not in ("MEASURED", "DEMO", "MISSING"):
        provenance = "MEASURED"

    return {
        "run_id": rel_id,
        "display_name": f"{arm_dir.name}/{trial_dir.name}",
        "profile": _infer_profile(arm_dir.name, launch),
        "provenance": provenance,
        "telemetry_status": telemetry_status,
        "model": launch.get("model") or policy.get("model"),
        "commit": launch.get("commit"),
        "timestamp": launch.get("created_at"),
        "offered_rps": summary.get("offered_rps"),
        "achieved_rps": summary.get("achieved_rps"),
        "output_tok_s": output_tok_s,
        "input_tok_s": input_tok_s,
        "total_tok_s": total_tok_s,
        "ttft_p50_ms": ttft_p50,
        "ttft_p95_ms": summary.get("ttft_p95_ms"),
        "ttft_p99_ms": ttft_p99,
        "e2e_p50_ms": e2e_p50,
        "e2e_p95_ms": summary.get("e2e_p95_ms"),
        "e2e_p99_ms": e2e_p99,
        "itl_mean_ms": itl_mean,
        "itl_p50_ms": itl_p50,
        "itl_p95_ms": summary.get("itl_p95_ms"),
        "itl_p99_ms": itl_p99,
        "itl_max_ms": itl_max,
        "grouped_requests": summary.get("grouped_requests"),
        "errors": summary.get("errors"),
        "error_fraction": summary.get("error_fraction"),
        "count": summary.get("count"),
        "seconds": duration,
        "lag_p95_ms": summary.get("lag_p95_ms"),
        "lag_max_ms": summary.get("lag_max_ms"),
        "peak_mib": peak_mib,
        "avg_watts": avg_watts,
        "peak_c": peak_c,
        "avg_sm_mhz": avg_sm_mhz,
        "sw_power_cap_frac": sw_cap_frac,
        "verdict": summary.get("verdict") or "MISSING",
        "reasons": list(summary.get("reasons") or []),
        "sweep": bool(summary.get("sweep", False)),
        "slo": {
            "ttft_p95_ms": slo.get("ttft_p95_ms"),
            "e2e_p95_ms": slo.get("e2e_p95_ms"),
            "error_fraction": slo.get("error_fraction"),
            "sweep_delivery_fraction": slo.get("sweep_delivery_fraction"),
        },
        "_host_path": str(arm_dir / "host.jsonl"),
        "_start_t": t_start,
        "_end_t": t_end,
    }


def _strip_internal(run: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in run.items() if not k.startswith("_")}


def _mean_range(vals: list[float | None]) -> dict[str, float | None]:
    clean = [float(v) for v in vals if v is not None]
    if not clean:
        return {"mean": None, "min": None, "max": None, "n": 0}
    return {"mean": mean(clean), "min": min(clean), "max": max(clean), "n": len(clean)}


def _aggregate_group(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not runs:
        return None
    fields = [
        "offered_rps",
        "achieved_rps",
        "output_tok_s",
        "total_tok_s",
        "ttft_p95_ms",
        "e2e_p95_ms",
        "itl_mean_ms",
        "itl_p95_ms",
        "itl_p99_ms",
        "itl_max_ms",
        "peak_mib",
        "avg_watts",
        "peak_c",
        "sw_power_cap_frac",
        "error_fraction",
    ]
    agg: dict[str, Any] = {
        "count_runs": len(runs),
        "run_ids": [r["run_id"] for r in runs],
        "verdicts": [r["verdict"] for r in runs],
        "provenance": runs[0]["provenance"],
        "metrics": {f: _mean_range([r.get(f) for r in runs]) for f in fields},
    }
    return agg


def load_dataset(runs_dir: Path, *, demo: bool = False) -> dict[str, Any]:
    """Load either explicit DEMO fixture or read-only MEASURED runs from runs_dir."""
    if demo:
        raw_text = resources.files("slokern.dashboard").joinpath("fixtures/demo_runs.json").read_text(encoding="utf-8")
        data = json.loads(raw_text)
        runs = list(data.get("runs") or [])
        telemetry = list(data.get("telemetry") or [])
        return {
            "provenance": "DEMO",
            "notice": data.get("notice") or "DEMO DATA — Synthetic fixture.",
            "slo": data.get("slo") or {},
            "environment": data.get("environment") or {},
            "runs": runs,
            "telemetry": telemetry,
            "telemetry_status": "DEMO" if telemetry else "MISSING",
        }

    if not runs_dir.exists() or not runs_dir.is_dir():
        return {
            "provenance": "MISSING",
            "notice": f"No runs directory found at '{runs_dir}'. Run `slokern bench` or pass `--runs-dir` (or `--demo`).",
            "slo": {},
            "environment": {},
            "runs": [],
            "telemetry": [],
            "telemetry_status": "MISSING",
        }

    # Discover all arm directories containing launch.json (direct or 1-level nested)
    found_arms: list[Path] = []
    seen: set[Path] = set()
    for pat in ("*/launch.json", "*/*/launch.json"):
        for lp in sorted(runs_dir.glob(pat)):
            arm = lp.parent.resolve()
            if arm not in seen and arm.is_relative_to(runs_dir.resolve()):
                seen.add(arm)
                found_arms.append(arm)

    records: list[dict[str, Any]] = []
    for arm in found_arms:
        for mp in sorted(arm.glob("*/metrics.json")):
            rec = _compute_run_record(arm, mp.parent, runs_dir.resolve())
            if rec is not None:
                records.append(rec)

    if not records:
        return {
            "provenance": "MISSING",
            "notice": f"No completed benchmark windows found under '{runs_dir}'.",
            "slo": {},
            "environment": {},
            "runs": [],
            "telemetry": [],
            "telemetry_status": "MISSING",
        }

    # Choose SLO from first record with thresholds
    slo: dict[str, Any] = {}
    for r in records:
        if any(v is not None for v in (r.get("slo") or {}).values()):
            slo = dict(r["slo"])
            break

    # Extract telemetry for the latest run with host.jsonl samples
    telemetry: list[dict[str, Any]] = []
    telemetry_status = "MISSING"
    for r in reversed(records):
        hp = Path(r["_host_path"])
        if hp.is_file():
            samples = _read_jsonl(hp)
            t0, t1 = r.get("_start_t"), r.get("_end_t")
            if t0 is not None and t1 is not None:
                active = [s for s in samples if "t" in s and t0 <= s["t"] <= t1]
            else:
                active = samples
            if active:
                base_t = active[0].get("t", 0.0)
                telemetry = [
                    {
                        "t": round(float(s.get("t", base_t)) - float(base_t), 2),
                        "used_mib": s.get("used_mib"),
                        "watts": s.get("watts"),
                        "temp_c": s.get("temp_c"),
                        "sm_mhz": s.get("sm_mhz"),
                        "sw_power_cap": bool(int(s["reasons"]) & 0x04) if s.get("reasons") is not None else None,
                    }
                    for s in active
                ]
                telemetry_status = r["provenance"]
                break

    provs = {r["provenance"] for r in records}
    overall_prov = "MEASURED" if provs == {"MEASURED"} else ("DEMO" if provs == {"DEMO"} else "MEASURED")
    return {
        "provenance": overall_prov,
        "notice": f"Loaded {len(records)} saved run window(s) from {runs_dir.name}.",
        "slo": slo,
        "environment": {
            "runs_dir": str(runs_dir),
            "model": records[-1].get("model") or "unknown",
        },
        "runs": records,
        "telemetry": telemetry,
        "telemetry_status": telemetry_status,
    }


def build_comparison(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare baseline vs tuned FEASIBLE runs, preferring highest passing offered rate for tuned."""
    base_runs = [r for r in runs if r.get("profile") == "baseline" and r.get("verdict") == "FEASIBLE"]
    tuned_runs = [r for r in runs if r.get("profile") == "tuned" and r.get("verdict") == "FEASIBLE"]

    # Prefer highest offered rate bucket when multiple sweep rates exist
    def _pick_peak(group: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not group:
            return []
        max_rate = max(float(r.get("offered_rps") or 0.0) for r in group)
        return [r for r in group if abs(float(r.get("offered_rps") or 0.0) - max_rate) <= 0.01]

    base_sel = _pick_peak(base_runs)
    tuned_sel = _pick_peak(tuned_runs)
    base_agg = _aggregate_group(base_sel)
    tuned_agg = _aggregate_group(tuned_sel)

    tradeoffs: list[str] = []
    if base_agg and tuned_agg:
        bm, tm = base_agg["metrics"], tuned_agg["metrics"]
        for key, label, unit in (
            ("ttft_p95_ms", "TTFT p95", "ms"),
            ("e2e_p95_ms", "E2E p95", "ms"),
            ("itl_p95_ms", "ITL p95", "ms"),
            ("avg_watts", "Avg board power", "W"),
            ("peak_mib", "Peak VRAM", "MiB"),
        ):
            bv, tv = bm[key]["mean"], tm[key]["mean"]
            if bv is not None and tv is not None and tv > bv:
                tradeoffs.append(f"{label} increased: {bv:.2f} -> {tv:.2f} {unit} (+{tv - bv:.2f} {unit})")

    return {
        "baseline": base_agg,
        "tuned": tuned_agg,
        "tradeoffs": tradeoffs,
        "status": "OK" if (base_agg and tuned_agg) else "MISSING",
    }


def load_run_detail(runs_dir: Path, run_id: str, *, demo: bool = False) -> dict[str, Any] | None:
    ds = load_dataset(runs_dir, demo=demo)
    for r in ds["runs"]:
        if r["run_id"] == run_id:
            detail = _strip_internal(r)
            if not demo and "_host_path" in r:
                hp = Path(r["_host_path"])
                samples = _read_jsonl(hp)
                t0, t1 = r.get("_start_t"), r.get("_end_t")
                if t0 is not None and t1 is not None:
                    active = [s for s in samples if "t" in s and t0 <= s["t"] <= t1]
                else:
                    active = samples
                if active:
                    base_t = active[0].get("t", 0.0)
                    detail["telemetry"] = [
                        {
                            "t": round(float(s.get("t", base_t)) - float(base_t), 2),
                            "used_mib": s.get("used_mib"),
                            "watts": s.get("watts"),
                            "temp_c": s.get("temp_c"),
                            "sm_mhz": s.get("sm_mhz"),
                            "sw_power_cap": bool(int(s["reasons"]) & 0x04) if s.get("reasons") is not None else None,
                        }
                        for s in active
                    ]
                else:
                    detail["telemetry"] = []
            else:
                detail["telemetry"] = ds["telemetry"] if demo else []
            return detail
    return None
