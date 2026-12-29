"""DEMO DATA — independent capacity accounting examples."""
import json
from pathlib import Path

import pytest

from slokern.core.metrics.capacity import decode, score

POLICY = json.loads(Path("experiments/protocols/qwen3-capacity-v2.json").read_text())


def sample(i=0):
    return dict(index=i, due=i, sent=i+.005, end=i+1.2, error=None, status=200,
                groups=[(i+.111+j*.01, [j]) for j in range(64)],
                usage=dict(prompt_tokens=512, completion_tokens=64))


def test_schedule_and_drain():
    result = score([sample()], 1, 1, POLICY, sweep=True)
    assert result["ttft_p95_ms"] == pytest.approx(111)
    assert result["e2e_p95_ms"] == pytest.approx(1200)
    assert result["itl_p95_ms"] == pytest.approx(10)
    assert result["achieved_rps"] == pytest.approx(1/1.2)
    assert result["reasons"] == ["delivery"]
    assert score([sample()], 1, 1, POLICY, sweep=False)["verdict"] == "FEASIBLE"


def test_rejections_and_missing_slots():
    rows = [sample(i) for i in range(100)]
    rows[0]["status"] = 503
    assert score(rows, 1, 100, POLICY, sweep=True)["verdict"] == "FEASIBLE"
    rows[1]["error"] = "timeout"
    assert score(rows, 1, 100, POLICY, sweep=True)["reasons"] == ["errors"]
    with pytest.raises(ValueError):
        score(rows[:-1], 1, 100, POLICY, sweep=True)


def test_grouped_tokens_terminal_and_usage():
    events = [(0.1, {"choices": [{"index": 0, "token_ids": list(range(64)), "finish_reason": "length"}]}),
              (0.2, {"usage": sample()["usage"]}), (0.3, "[DONE]")]
    row = dict(sample(), groups=decode(events, 512, 64))
    assert score([row], 1, 1, POLICY, sweep=False)["itl_p95_ms"] is None
    with pytest.raises(ValueError):
        decode(events[:-1], 512, 64)
    with pytest.raises(ValueError):
        decode(events, 512, 63)


def test_lag_and_latency():
    late = dict(sample(), sent=.025)
    assert score([late], 1, 1, POLICY, sweep=False)["verdict"] == "INCONCLUSIVE"
    slow = dict(sample(), end=1.6, groups=[(.121, list(range(64)))])
    assert score([slow], 1, 1, POLICY, sweep=False)["reasons"] == ["TTFT", "E2E"]


def test_readback_optional_fields():
    from slokern.engine.serving.readback import engine_settings
    info = {"vllm_config": {
        "model_config": dict(max_model_len=1024, dtype="torch.bfloat16", enforce_eager=False),
        "scheduler_config": dict(
            max_num_seqs=8, max_num_batched_tokens=2048,
            enable_chunked_prefill=True, async_scheduling=True,
            max_num_queued_reqs=None, max_num_active_seqs=None,
            max_num_scheduled_tokens=None,
            scheduling_policy="fcfs", long_prefill_token_threshold=0,
        ),
        "cache_config": dict(gpu_memory_utilization=0.9, enable_prefix_caching=False),
        "compilation_config": dict(mode=3, cudagraph_mode="FULL_DECODE_ONLY"),
        "attention_config": dict(backend="FLASH_ATTN"),
    }}
    cfg = engine_settings(info)
    assert cfg["execution_mode"] == "non_eager"
    assert cfg["compilation_cudagraph_mode"] == "FULL_DECODE_ONLY"
    assert cfg["attention_backend"] == "FLASH_ATTN"
    assert cfg["scheduling_policy"] == "fcfs"
