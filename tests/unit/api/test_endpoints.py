"""
Purpose: Test comprehensive API discovery, runtime profiles, candidate extraction, and reports.
Owner: Rajdeep
Authority: Aligned with AGENTS.md Section 1, 3, 4, 10 and DEC-0014

Uses an isolated tmp_path DEMO DATA fixture so CI validates real on-disk
endpoint parsing without depending on gitignored local artifacts/.
"""

import json
from pathlib import Path

import pytest

from slokern.api.app import handle_api_request


@pytest.fixture()
def demo_artifacts(tmp_path: Path) -> str:
    """Create a minimal, deterministic DEMO DATA artifact tree for API tests."""
    # 1. Latest smoke test artifact
    smoke = {
        "status": "PASSED",
        "adapter": "fake",
        "provider": "fake",
        "is_simulated": True,
        "evidence_classification": "DEMO DATA",
        "probe_request": {"ttft_ms": 18.5, "total_latency_ms": 95.0},
    }
    (tmp_path / "smoke_test_result.json").write_text(json.dumps(smoke), encoding="utf-8")

    # 2. Offline demo campaign with 5 candidate runs
    exp_dir = tmp_path / "experiments" / "exp-audit-offline-campaign"
    runs_dir = exp_dir / "runs"
    runs_dir.mkdir(parents=True)

    winner_id = "15594344d2bf"
    candidates = [
        ("run-00-base", "base00000001", 120.0, True),
        ("run-01-cand", winner_id, 160.0, True),
        ("run-02-cand", "cand00000002", 140.0, True),
        ("run-03-cand", "cand00000003", 130.0, False),
        ("run-04-cand", "cand00000004", 110.0, True),
    ]
    for run_id, cid, tps, feasible in candidates:
        rdir = runs_dir / run_id
        rdir.mkdir()
        (rdir / "run_record.json").write_text(
            json.dumps({
                "run_id": run_id,
                "experiment_id": "exp-audit-offline-campaign",
                "candidate_id": cid,
                "is_verification_run": False,
                "execution_status": "COMPLETED",
            }),
            encoding="utf-8",
        )
        (rdir / "applied_config.json").write_text(
            json.dumps({
                "candidate_id": cid,
                "model_name": "demo-model",
                "runtime_name": "fake",
                "effective_settings": {"max_num_seqs": 4},
                "environment_fingerprint": {"provider": "fake", "is_simulated": True},
            }),
            encoding="utf-8",
        )
        (rdir / "metrics.json").write_text(
            json.dumps({
                "run_id": run_id,
                "sample_count": 10,
                "achieved_load_rps": 2.0,
                "error_rate": 0.0 if feasible else 0.05,
                "token_throughput_tps": tps,
                "ttft_ms": {"p50": 40.0, "p95": 80.0, "p99": 90.0},
                "itl_ms": {"p95": 15.0},
                "e2e_latency_ms": {"p95": 500.0},
                "generator_saturated": False,
            }),
            encoding="utf-8",
        )
        (rdir / "feasibility.json").write_text(
            json.dumps({
                "overall_verdict": "FEASIBLE" if feasible else "INFEASIBLE",
                "validity_status": "VALID",
            }),
            encoding="utf-8",
        )

    (exp_dir / "search_result.json").write_text(
        json.dumps({
            "experiment_id": "exp-audit-offline-campaign",
            "baseline_candidate_id": "base00000001",
            "selected_candidate_id": winner_id,
            "candidate_summaries": {winner_id: {"verdict": "FEASIBLE"}},
        }),
        encoding="utf-8",
    )
    (exp_dir / "verification_record.json").write_text(
        json.dumps({
            "candidate_id": winner_id,
            "original_run_id": "run-01-cand",
            "verification_verdict": "VERIFIED",
        }),
        encoding="utf-8",
    )
    (exp_dir / "report.md").write_text("# DEMO DATA Report\n", encoding="utf-8")
    (exp_dir / "report.json").write_text(
        json.dumps({
            "experiment_id": "exp-audit-offline-campaign",
            "is_simulated": True,
            "environment_fingerprint": {"provider": "fake", "is_simulated": True},
        }),
        encoding="utf-8",
    )
    return str(tmp_path)


def test_api_runtime_endpoint(demo_artifacts: str):
    status, headers, body = handle_api_request("GET", "/api/runtime", artifacts_root=demo_artifacts)
    assert status == 200
    assert headers["Content-Type"] == "application/json"
    data = json.loads(body.decode("utf-8"))
    assert data["status"] == "ok"
    assert data["provider"] in ("vllm", "nebius", "ollama", "fake", "N/A")
    assert data["adapter"] in ("vllm", "vllm-nebius", "ollama", "fake", "vllm-fake")


def test_api_smoke_test_latest(demo_artifacts: str):
    status, headers, body = handle_api_request("GET", "/api/smoke-test/latest", artifacts_root=demo_artifacts)
    assert status == 200
    data = json.loads(body.decode("utf-8"))
    assert data["status"] == "PASSED"
    assert data["adapter"] in ("vllm", "vllm-nebius", "ollama", "fake", "vllm-fake")
    assert data["probe_request"]["ttft_ms"] > 0


def test_api_experiments_discovery(demo_artifacts: str):
    status, headers, body = handle_api_request("GET", "/api/experiments", artifacts_root=demo_artifacts)
    assert status == 200
    data = json.loads(body.decode("utf-8"))
    assert isinstance(data, list)
    assert len(data) > 0
    exp_ids = [e["id"] for e in data]
    assert "exp-audit-offline-campaign" in exp_ids

    campaign = next(e for e in data if e["id"] == "exp-audit-offline-campaign")
    assert campaign["evidenceClassification"] == "DEMO DATA"
    assert campaign["runsCount"] == 5
    assert campaign["candidateId"] == "15594344d2bf"


def test_api_candidates_extraction(demo_artifacts: str):
    status, headers, body = handle_api_request(
        "GET", "/api/experiments/exp-audit-offline-campaign/candidates", artifacts_root=demo_artifacts
    )
    assert status == 200
    candidates = json.loads(body.decode("utf-8"))
    assert len(candidates) == 5
    winner = next(c for c in candidates if c["tag"] == "WINNER")
    assert winner["id"] == "15594344d2bf"
    assert winner["throughput"] == 160.0
    assert winner["feasible"] is True


def test_api_reports_discovery(demo_artifacts: str):
    status, headers, body = handle_api_request("GET", "/api/reports", artifacts_root=demo_artifacts)
    assert status == 200
    reports = json.loads(body.decode("utf-8"))
    assert isinstance(reports, list)
    assert len(reports) > 0
