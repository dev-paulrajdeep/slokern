"""
Purpose: Test comprehensive API discovery, runtime profiles, candidate extraction, and reports.
Owner: Rajdeep
Authority: Aligned with AGENTS.md Section 1, 3, 4, 10 and DEC-0014
"""

import json

import pytest

from slokern.api.app import handle_api_request


@pytest.fixture
def artifacts_root(tmp_path):
    """DEMO DATA: deterministic persisted evidence, independent of local artifacts."""
    def write(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    write(tmp_path / "smoke_test_result.json", {
        "status": "PASSED", "adapter": "vllm-fake", "evidence_classification": "DEMO DATA",
        "probe_request": {"ttft_ms": 20.0},
    })
    campaign = tmp_path / "experiments" / "exp-audit-offline-campaign"
    winner = "15594344d2bf"
    write(campaign / "search_result.json", {"selected_candidate_id": winner})
    write(campaign / "report.json", {"environment_fingerprint": {"is_simulated": True}})
    for index, candidate in enumerate([winner, "candidate-b", "candidate-c", "candidate-d", "candidate-e"]):
        run = campaign / "runs" / f"run-{index}"
        write(run / "run_record.json", {
            "run_id": run.name, "experiment_id": campaign.name, "candidate_id": candidate,
            "execution_status": "COMPLETED", "is_verification_run": False,
        })
        write(run / "metrics.json", {"token_throughput_tps": 160.0})
        write(run / "feasibility.json", {"overall_verdict": "FEASIBLE", "validity_status": "VALID"})
    return str(tmp_path)


def test_api_runtime_endpoint(artifacts_root):
    status, headers, body = handle_api_request("GET", "/api/runtime", artifacts_root=artifacts_root)
    assert status == 200
    assert headers["Content-Type"] == "application/json"
    data = json.loads(body.decode("utf-8"))
    assert data["status"] == "ok"
    assert data["provider"] in ("vllm", "nebius", "ollama", "fake", "N/A")
    assert data["adapter"] in ("vllm", "vllm-nebius", "ollama", "fake", "vllm-fake")


def test_api_smoke_test_latest(artifacts_root):
    status, headers, body = handle_api_request("GET", "/api/smoke-test/latest", artifacts_root=artifacts_root)
    assert status == 200
    data = json.loads(body.decode("utf-8"))
    assert data["status"] == "PASSED"
    assert data["adapter"] in ("vllm", "vllm-nebius", "ollama", "fake", "vllm-fake")
    assert data["probe_request"]["ttft_ms"] > 0


def test_api_experiments_discovery(artifacts_root):
    status, headers, body = handle_api_request("GET", "/api/experiments", artifacts_root=artifacts_root)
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


def test_api_candidates_extraction(artifacts_root):
    status, headers, body = handle_api_request(
        "GET", "/api/experiments/exp-audit-offline-campaign/candidates", artifacts_root=artifacts_root
    )
    assert status == 200
    candidates = json.loads(body.decode("utf-8"))
    assert len(candidates) == 5
    winner = next(c for c in candidates if c["tag"] == "WINNER")
    assert winner["id"] == "15594344d2bf"
    assert winner["throughput"] == 160.0
    assert winner["feasible"] is True


def test_api_reports_discovery(artifacts_root):
    status, headers, body = handle_api_request("GET", "/api/reports", artifacts_root=artifacts_root)
    assert status == 200
    reports = json.loads(body.decode("utf-8"))
    assert isinstance(reports, list)
    assert len(reports) > 0

