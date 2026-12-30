"""DEMO DATA tests for Phase 2 readback and knee decisions."""

from pathlib import Path
from runpy import run_path

import pytest


@pytest.fixture
def benchmark():
    pytest.importorskip("aiohttp")
    pytest.importorskip("transformers")
    script = Path(__file__).resolve().parents[3] / "scripts/local_vllm_benchmark.py"
    return run_path(str(script))


def test_scheduler_readback_rejects_other_limits(benchmark):
    scheduler = {"max_num_seqs": 4, "max_num_batched_tokens": 1024}
    info = {"vllm_config": {"scheduler_config": scheduler},
            "vllm_env": {"VLLM_USE_FLASHINFER_SAMPLER": False}}
    assert benchmark["scheduler_readback"](info) == scheduler
    scheduler["max_num_seqs"] = 5
    with pytest.raises(RuntimeError, match="Effective scheduler mismatch"):
        benchmark["scheduler_readback"](info)


@pytest.mark.parametrize(("achieved", "growing", "ttft", "expected"), [
    (9.5, False, 20, []),
    (9.49, False, 20, ["achieved_below_95_percent"]),
    (10, True, 20, ["growing_queue"]),
    (10, False, 20.1, ["ttft_above_twice_lowest"]),
])
def test_knee_boundaries(benchmark, achieved, growing, ttft, expected):
    observed = {"target_rate_rps": 10, "achieved_with_drain_rps": achieved,
                "growing_queue": growing, "metrics": {"ttft_ms": {"p95": ttft}}}
    assert benchmark["knee_reasons"](observed, 10) == expected


def test_phase3_schedule_has_three_complete_rounds_and_repeat(benchmark, monkeypatch):
    script_dir = Path(__file__).resolve().parents[3] / "scripts"
    monkeypatch.syspath_prepend(str(script_dir))
    from local_vllm_campaign import Protocol, attempts_for

    protocol_path = script_dir.parent / "experiments/configs/local_vllm_phase3.json"
    protocol = Protocol.model_validate_json(protocol_path.read_text())
    attempts = attempts_for(protocol, False)
    expected = {protocol.baseline, *protocol.candidates}
    assert len(attempts) == 16
    assert len({attempt.name for attempt in attempts}) == len(attempts)
    for number in range(1, 4):
        round_attempts = [attempt for attempt in attempts if attempt.round == number]
        assert len(round_attempts) == 5
        assert {attempt.limits for attempt in round_attempts} == expected
    assert attempts[-1].limits == protocol.baseline
    assert attempts[-1].round is None
    assert len(attempts_for(protocol, True)) == 5
    assert attempts_for(protocol, False) == attempts
