"""DEMO DATA — unit tests for capacity harness fixes (budget, streaming GC, thermal gate, summary)."""
import asyncio
import json
from pathlib import Path

import pytest

import capacity_client
import capacity_run
import capacity_summary
from slokern.core.metrics.capacity import score

POLICY = json.loads(Path("experiments/protocols/qwen3-capacity-v2.json").read_text())


def _fake_row(index: int, due: float, *, ttft_s: float = 0.08, itl_s: float = 0.015, grouped: bool = False):
    sent = due + 0.001
    if grouped:
        groups = [(due + ttft_s, list(range(64)))]
        end = due + ttft_s + 0.01
    else:
        groups = [(due + ttft_s + j * itl_s, [j]) for j in range(64)]
        end = groups[-1][0] + 0.002
    return dict(
        index=index,
        due=due,
        sent=sent,
        end=end,
        status=200,
        error=None,
        groups=groups,
        usage=dict(prompt_tokens=512, completion_tokens=64),
    )


def test_global_elapsed_s_sums_across_campaigns_and_handles_unclosed(tmp_path):
    # Directory without origin should be ignored
    ignored = tmp_path / "other" / "arm0"
    ignored.mkdir(parents=True)
    (ignored / "pre.json").write_text(json.dumps({"epoch": 0}))
    (ignored / "post.json").write_text(json.dumps({"epoch": 9999}))

    c1 = tmp_path / "goodput-a"
    c1.mkdir()
    (c1 / "origin").write_text("100")
    arm1 = c1 / "arm1"
    arm1.mkdir()
    (arm1 / "pre.json").write_text(json.dumps({"epoch": 100.0}))
    (arm1 / "post.json").write_text(json.dumps({"epoch": 250.5}))

    # Unclosed arm with host.jsonl
    arm2 = c1 / "arm2"
    arm2.mkdir()
    (arm2 / "pre.json").write_text(json.dumps({"epoch": 300.0}))
    (arm2 / "host.jsonl").write_text(
        json.dumps({"epoch": 310.0}) + "\n" + json.dumps({"epoch": 345.0}) + "\n"
    )

    c2 = tmp_path / "goodput-b"
    c2.mkdir()
    (c2 / "origin").write_text("400")
    arm3 = c2 / "arm3"
    arm3.mkdir()
    (arm3 / "pre.json").write_text(json.dumps({"epoch": 400.0}))
    (arm3 / "post.json").write_text(json.dumps({"epoch": 500.0}))

    total, by_campaign = capacity_run.global_elapsed_s(tmp_path, exclude_arm=arm3)
    assert by_campaign == {"goodput-a": pytest.approx(195.5), "goodput-b": 0.0}
    assert total == pytest.approx(195.5)

    total_all, by_campaign_all = capacity_run.global_elapsed_s(tmp_path)
    assert by_campaign_all == {"goodput-a": pytest.approx(195.5), "goodput-b": pytest.approx(100.0)}
    assert total_all == pytest.approx(295.5)


def test_global_elapsed_s_missing_root_and_corrupt_json(tmp_path):
    assert capacity_run.global_elapsed_s(tmp_path / "missing") == (0.0, {})
    c = tmp_path / "goodput-bad"
    c.mkdir()
    (c / "origin").write_text("1")
    arm = c / "arm1"
    arm.mkdir()
    (arm / "pre.json").write_text("{bad json")
    with pytest.raises(json.JSONDecodeError):
        capacity_run.global_elapsed_s(tmp_path)


def test_window_streams_and_matches_score_without_retaining_groups(tmp_path, monkeypatch):
    count = 120
    rate = 2000.0
    monkeypatch.setattr(capacity_client, "POLICY", POLICY)

    async def fake_request(_session, _prompt, index, due):
        return _fake_row(index, due, ttft_s=0.05, itl_s=0.005)

    monkeypatch.setattr(capacity_client, "request", fake_request)
    out = tmp_path / "arm" / "trial0"
    out.parent.mkdir()
    result = asyncio.run(capacity_client.window(None, ["p"], out, count, rate, sweep=True))

    rows = [json.loads(line) for line in (out / "requests.jsonl").open()]
    assert len(rows) == count
    assert result == score(rows, rate, count, POLICY, sweep=True)
    assert result == json.loads((out / "metrics.json").read_text())
    gc_info = json.loads((out / "gc.json").read_text())
    assert "collections_delta" in gc_info
    assert gc_info["collections_delta"]["gen2"] == 0


def test_window_warm_failure_raises(tmp_path, monkeypatch):
    async def bad_request(_session, _prompt, index, due):
        row = _fake_row(index, due)
        row["status"] = 500
        row["error"] = "ValueError"
        return row

    monkeypatch.setattr(capacity_client, "request", bad_request)
    out = tmp_path / "arm" / "warm"
    out.parent.mkdir()
    with pytest.raises(RuntimeError, match="warmup failed"):
        asyncio.run(capacity_client.window(None, ["p"], out, 2, 100.0, warm=True))


def test_thermal_gate_cool_chassis_starts_immediately(tmp_path):
    class FakeGuard:
        def __init__(self):
            self.calls = 0

        def sample(self):
            self.calls += 1
            return {"temp_c": 49, "watts": 9.8, "sm_mhz": 1425, "gpu_pct": 0, "reasons": 1024, "throttle_flags": []}

    guard = FakeGuard()
    out = tmp_path / "arm"
    out.mkdir()
    warm_calls = []

    async def fake_warm(*args, **kwargs):
        warm_calls.append((args, kwargs))

    async def fake_sleep(_s):
        pass

    snap = asyncio.run(
        capacity_run.thermal_gate(
            None, guard, ["p"] * 16, out, "trial0", POLICY,
            sleep_fn=fake_sleep, warm_fn=fake_warm,
        )
    )
    assert guard.calls == 1
    assert warm_calls == []
    assert snap["temp_c"] == 49
    assert json.loads((out / "trial0-before.json").read_text())["temp_c"] == 49


def test_thermal_gate_waits_for_idle_and_cool_and_bounds_prewarms(tmp_path):
    # First sample: cold (36C, idle) -> prewarm 1
    # Second sample: mid-burst (61C, gpu=100%) -> sleep
    # Third sample: hot idle (62C, gpu=0%) -> sleep
    # Fourth sample: cool idle (51C, gpu=0%) -> pass
    samples = [
        {"temp_c": 36, "watts": 3.5, "sm_mhz": 180, "gpu_pct": 0},
        {"temp_c": 61, "watts": 95.0, "sm_mhz": 2800, "gpu_pct": 100},
        {"temp_c": 62, "watts": 10.0, "sm_mhz": 1425, "gpu_pct": 0},
        {"temp_c": 51, "watts": 9.9, "sm_mhz": 1425, "gpu_pct": 0},
    ]

    class FakeGuard:
        def __init__(self):
            self.idx = 0

        def sample(self):
            s = samples[self.idx]
            self.idx += 1
            return dict(s)

    warms = 0
    sleeps = []

    async def fake_warm(*_args, **_kwargs):
        nonlocal warms
        warms += 1

    async def fake_sleep(s):
        sleeps.append(s)

    out = tmp_path / "arm"
    out.mkdir()
    snap = asyncio.run(
        capacity_run.thermal_gate(
            None, FakeGuard(), ["p"] * 16, out, "trial0", POLICY,
            sleep_fn=fake_sleep, warm_fn=fake_warm,
        )
    )
    assert warms == 1
    assert sleeps == [1.0, 1.0, 2.0]
    assert snap["temp_c"] == 51


def test_thermal_gate_cold_stays_bounded_and_timeout_and_throttle_propagate(tmp_path):
    class ColdGuard:
        def sample(self):
            return {"temp_c": 35, "watts": 3.5, "sm_mhz": 180, "gpu_pct": 0}

    warms = 0

    async def fake_warm(*_args, **_kwargs):
        nonlocal warms
        warms += 1

    async def fake_sleep(_s):
        pass

    out = tmp_path / "arm"
    out.mkdir()
    snap = asyncio.run(
        capacity_run.thermal_gate(
            None, ColdGuard(), ["p"] * 16, out, "trial0", POLICY,
            max_prewarms=2, sleep_fn=fake_sleep, warm_fn=fake_warm,
        )
    )
    assert warms == 2
    assert snap["temp_c"] == 35

    class HotGuard:
        def sample(self):
            return {"temp_c": 70, "watts": 20.0, "sm_mhz": 1425, "gpu_pct": 0}

    with pytest.raises(RuntimeError, match="thermal gate timeout"):
        asyncio.run(
            capacity_run.thermal_gate(
                None, HotGuard(), ["p"] * 16, out, "trial1", POLICY,
                max_attempts=3, sleep_fn=fake_sleep, warm_fn=fake_warm,
            )
        )

    class ThrottleGuard:
        def sample(self):
            raise RuntimeError("GPU throttle event 0x40 (HW_THERMAL_SLOWDOWN)")

    with pytest.raises(RuntimeError, match="HW_THERMAL_SLOWDOWN"):
        asyncio.run(
            capacity_run.thermal_gate(
                None, ThrottleGuard(), ["p"] * 16, out, "trial2", POLICY,
                sleep_fn=fake_sleep, warm_fn=fake_warm,
            )
        )


def test_capacity_summary_enriches_metrics_and_respects_grouped(tmp_path):
    arm = tmp_path / "arm0"
    trial = arm / "trial0"
    trial.mkdir(parents=True)
    start = 100.0
    rate = 2.0
    rows = [_fake_row(0, start, ttft_s=0.05, itl_s=0.01), _fake_row(1, start + 0.5, ttft_s=0.09, itl_s=0.02)]
    m = score(rows, rate, 2, POLICY, sweep=True)
    (arm / "launch.json").write_text(json.dumps({"commit": "abc123", "policy": POLICY}))
    (arm / "trial0-before.json").write_text(json.dumps({"temp_c": 50}))
    (trial / "schedule.json").write_text(json.dumps({"rate": rate, "count": 2, "start": start, "sweep": True, "warm": False}))
    (trial / "requests.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    (trial / "metrics.json").write_text(json.dumps(m))
    host_samples = [
        {
            "t": start + 0.1,
            "used_mib": 2048.0,
            "temp_c": 60,
            "sm_mhz": 2000,
            "gpu_pct": 80,
            "mem_pct": 70,
            "watts": 80.0,
            "reasons": 0x04,
            "cpu_pct": {"100": 5.0, "200": 90.0},
        },
        {
            "t": start + 0.6,
            "used_mib": 4096.0,
            "temp_c": 64,
            "sm_mhz": 2400,
            "gpu_pct": 100,
            "mem_pct": 90,
            "watts": 100.0,
            "reasons": 0,
            "cpu_pct": {"100": 7.0, "200": 100.0},
        },
    ]
    (arm / "host.jsonl").write_text("\n".join(json.dumps(s) for s in host_samples) + "\n")

    results = list(capacity_summary.summarize(tmp_path))
    assert len(results) == 1
    s = results[0]
    dur = m["seconds"]
    assert s["input_tok_s"] == pytest.approx(1024 / dur)
    assert s["output_tok_s"] == pytest.approx(128 / dur)
    assert s["total_tok_s"] == pytest.approx(1152 / dur)
    assert s["output_tok_s_per_gib"] == pytest.approx((128 / dur) / 4.0)
    assert s["avg_watts"] == pytest.approx(90.0)
    assert s["p95_watts"] == pytest.approx(99.0)
    assert s["output_tok_per_j"] == pytest.approx(128 / (90.0 * dur))
    assert s["total_tok_per_j"] == pytest.approx(1152 / (90.0 * dur))
    assert s["j_per_req"] == pytest.approx((90.0 * dur) / 2)
    assert s["ttft_p50_ms"] == pytest.approx(70.0)
    assert s["ttft_p99_ms"] == pytest.approx(89.6)
    assert s["e2e_p50_ms"] is not None
    assert s["e2e_p99_ms"] is not None
    assert s["itl_mean_ms"] == pytest.approx(15.0)
    assert s["itl_p50_ms"] == pytest.approx(15.0)
    assert s["itl_p99_ms"] == pytest.approx(20.0)
    assert s["itl_max_ms"] == pytest.approx(20.0)
    assert s["avg_sm_mhz"] == pytest.approx(2200.0)
    assert s["gpu_pct_p95"] == pytest.approx(99.0)
    assert s["mem_pct_p95"] == pytest.approx(89.0)
    assert s["sw_power_cap_frac"] == pytest.approx(0.5)
    assert s["enginecore_cpu_avg"] == pytest.approx(95.0)

    # Grouped tokens must yield None for all ITL fields
    trial_g = arm / "trial1"
    trial_g.mkdir()
    rows_g = [_fake_row(0, start, ttft_s=0.15, grouped=True)]
    mg = score(rows_g, 1.0, 1, POLICY, sweep=False)
    (arm / "trial1-before.json").write_text(json.dumps({"temp_c": 50}))
    (trial_g / "schedule.json").write_text(json.dumps({"rate": 1.0, "count": 1, "start": start, "sweep": False, "warm": False}))
    (trial_g / "requests.jsonl").write_text(json.dumps(rows_g[0]) + "\n")
    (trial_g / "metrics.json").write_text(json.dumps(mg))
    results2 = list(capacity_summary.summarize(tmp_path))
    sg = [r for r in results2 if r["run"] == "arm0/trial1"][0]
    assert sg["itl_mean_ms"] is None
    assert sg["itl_p50_ms"] is None
    assert sg["itl_p99_ms"] is None
    assert sg["itl_max_ms"] is None


def test_cli_checks_budget_before_creating_campaign_root(tmp_path, monkeypatch):
    exhausted = tmp_path / "goodput-old"
    arm = exhausted / "arm0"
    arm.mkdir(parents=True)
    (exhausted / "origin").write_text("1")
    (arm / "pre.json").write_text(json.dumps({"epoch": 0.0}))
    (arm / "post.json").write_text(json.dumps({"epoch": float(POLICY["budget_s"])}))

    new_root = tmp_path / "goodput-new"
    monkeypatch.setenv("SLOKERN_CAMPAIGN_ROOT", str(new_root))
    monkeypatch.setattr(capacity_run, "p", POLICY)
    with pytest.raises(TimeoutError, match="global budget exhausted"):
        capacity_run.cli(["arm1", "4.3/40"])
    assert not new_root.exists()


def test_apply_overrides_and_readback_matches_attention_and_lptt():
    cmd = ["vllm", "serve", "m", "--port", "8000", "--enforce-eager", "--disable-prefix-caching"]
    new_cmd, expected = capacity_run.apply_overrides(
        cmd,
        [
            "--max-num-seqs=32",
            "--no-enforce-eager",
            "--attention-backend=TRITON_ATTN",
            "--long-prefill-token-threshold=172",
        ],
    )
    assert "--no-enforce-eager" in new_cmd
    assert expected["enforce_eager"] is False
    assert expected["long_prefill_token_threshold"] == 172
    assert expected["attention_backend"] == "TRITON_ATTN"
    assert capacity_run._readback_matches(
        "attention_backend",
        "vllm.v1.attention.backends.triton_attn.TritonAttentionBackend",
        "TRITON_ATTN",
    )
    assert not capacity_run._readback_matches(
        "attention_backend",
        "vllm.v1.attention.backends.flex_attention.FlexAttentionBackend",
        "TRITON_ATTN",
    )
    assert capacity_run._readback_matches("long_prefill_token_threshold", 172, 172)
    assert not capacity_run._readback_matches("long_prefill_token_threshold", 0, 172)


def test_thermal_gate_waits_for_decaying_watts_and_logs_below_min_warm(tmp_path, capsys):
    samples = [
        {"temp_c": 53, "watts": 63.4, "sm_mhz": 2302, "gpu_pct": 0},
        {"temp_c": 51, "watts": 10.2, "sm_mhz": 1425, "gpu_pct": 0},
    ]

    class DecayGuard:
        def __init__(self):
            self.idx = 0

        def sample(self):
            s = samples[self.idx]
            self.idx += 1
            return dict(s)

    sleeps = []

    async def fake_sleep(s):
        sleeps.append(s)

    async def fake_warm(*_args, **_kwargs):
        pass

    out = tmp_path / "arm"
    out.mkdir()
    snap = asyncio.run(
        capacity_run.thermal_gate(
            None, DecayGuard(), ["p"] * 16, out, "trial0", POLICY,
            sleep_fn=fake_sleep, warm_fn=fake_warm,
        )
    )
    assert sleeps == [1.0]
    assert snap["watts"] == 10.2

    class ColdGuard:
        def sample(self):
            return {"temp_c": 42, "watts": 8.9, "sm_mhz": 1417, "gpu_pct": 0}

    asyncio.run(
        capacity_run.thermal_gate(
            None, ColdGuard(), ["p"] * 16, out, "trial1", POLICY,
            max_prewarms=1, sleep_fn=fake_sleep, warm_fn=fake_warm,
        )
    )
    assert "below_min_warm=True" in capsys.readouterr().out


def test_window_rejects_nan_json(tmp_path, monkeypatch):
    async def nan_request(_session, _prompt, index, due):
        row = _fake_row(index, due)
        row["end"] = float("nan")
        return row

    monkeypatch.setattr(capacity_client, "request", nan_request)
    out = tmp_path / "arm" / "nan"
    out.parent.mkdir()
    with pytest.raises(ValueError, match="Out of range float values"):
        asyncio.run(capacity_client.window(None, ["p"], out, 1, 100.0, sweep=True))


def test_capacity_summary_ignores_transient_high_cpu_pid(tmp_path):
    arm = tmp_path / "arm0"
    trial = arm / "trial0"
    trial.mkdir(parents=True)
    start = 100.0
    rows = [_fake_row(0, start, ttft_s=0.05, itl_s=0.01)]
    m = score(rows, 1.0, 1, POLICY, sweep=False)
    (arm / "launch.json").write_text(json.dumps({"commit": "abc123", "policy": POLICY}))
    (arm / "trial0-before.json").write_text(json.dumps({"temp_c": 50}))
    (trial / "schedule.json").write_text(json.dumps({"rate": 1.0, "count": 1, "start": start, "sweep": False, "warm": False}))
    (trial / "requests.jsonl").write_text(json.dumps(rows[0]) + "\n")
    (trial / "metrics.json").write_text(json.dumps(m))
    host_samples = [
        {"t": start + 0.1, "used_mib": 2048.0, "temp_c": 60, "sm_mhz": 2000, "gpu_pct": 80, "mem_pct": 70, "watts": 80.0, "cpu_pct": {"1": 10.0, "2": 99.0}},
        {"t": start + 0.2, "used_mib": 2048.0, "temp_c": 60, "sm_mhz": 2000, "gpu_pct": 80, "mem_pct": 70, "watts": 80.0, "cpu_pct": {"1": 10.0, "2": 101.0}},
        {"t": start + 0.3, "used_mib": 2048.0, "temp_c": 60, "sm_mhz": 2000, "gpu_pct": 80, "mem_pct": 70, "watts": 80.0, "cpu_pct": {"1": 10.0, "2": 100.0}},
        {"t": start + 0.4, "used_mib": 2048.0, "temp_c": 60, "sm_mhz": 2000, "gpu_pct": 80, "mem_pct": 70, "watts": 80.0, "cpu_pct": {"1": 10.0, "2": 100.0, "999": 250.0}},
    ]
    (arm / "host.jsonl").write_text("\n".join(json.dumps(s) for s in host_samples) + "\n")
    s = list(capacity_summary.summarize(tmp_path))[0]
    assert s["enginecore_cpu_avg"] == pytest.approx(100.0)
