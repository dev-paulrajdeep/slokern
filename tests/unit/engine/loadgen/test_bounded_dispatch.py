"""DEMO DATA. A backlog without network activity."""

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from slokern.contracts.enums import ArrivalMode
from slokern.contracts.evidence import RawRequestMeasurement
from slokern.contracts.spec import WorkloadSpec
from slokern.engine.loadgen.arrival import ArrivalSchedule, ArrivalSlot
from slokern.engine.loadgen.recorder import JSONLRecorder
from slokern.engine.loadgen.runner import _async_dispatch_loop
from slokern.engine.serving.fake import FakeServingAdapter


@pytest.mark.parametrize("flag", [None, "0", "true", "1"])
def test_dispatch_backlog(flag: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SLOKERN_BOUNDED_DISPATCH", raising=False)
    if flag is not None:
        monkeypatch.setenv("SLOKERN_BOUNDED_DISPATCH", flag)
    observed: list[int] = []

    def overdue(schedule: ArrivalSchedule) -> Iterator[ArrivalSlot]:
        for index in range(10):
            observed.append(len(asyncio.all_tasks()) - 1)
            yield ArrivalSlot(index, schedule.start_time - 1, index == 0, 0)

    monkeypatch.setattr(ArrivalSchedule, "__iter__", overdue)
    path = tmp_path / "demo.jsonl"
    result = asyncio.run(_async_dispatch_loop(
        _workload(), FakeServingAdapter(), str(path), "demo", 42, True, None, 0,
    ))
    assert max(observed) == (2 if flag == "1" else 0)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(rows) == len({row["request_id"] for row in rows}) == 10
    assert result.warmup_requests == 1
    assert result.active_requests == 9
    assert result.generator_saturated
    assert result.mean_dispatch_lag_ms >= 900


def _workload() -> WorkloadSpec:
    return WorkloadSpec(
        schema_version="1.0.0", workload_name="demo", fixture_id="demo",
        arrival_mode=ArrivalMode.CONSTANT, target_offered_rate=10.0, concurrency_limit=2,
        warmup_duration_s=0, measurement_duration_s=1, max_input_tokens=128, max_output_tokens=2,
    )


def test_reaped_error_survives_drain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SLOKERN_BOUNDED_DISPATCH", "1")
    original = JSONLRecorder.record

    def fail_first(self: JSONLRecorder, row: RawRequestMeasurement) -> None:
        if row.request_id.endswith("000000"):
            raise OSError("write failed")
        original(self, row)

    monkeypatch.setattr(JSONLRecorder, "record", fail_first)
    result = asyncio.run(_async_dispatch_loop(
        _workload(), FakeServingAdapter(), str(tmp_path / "demo.jsonl"), "demo", 42, True, None, 0,
    ))
    assert result.error == "OSError: write failed"
    assert result.total_requests == 9


def test_cancel_after_reaping_stops_admission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SLOKERN_BOUNDED_DISPATCH", "1")
    path = tmp_path / "demo.jsonl"

    def cancelled() -> bool:
        return path.stat().st_size > 0

    result = asyncio.run(_async_dispatch_loop(
        _workload(), FakeServingAdapter(), str(path), "demo", 42, True, None, 0, cancelled,
    ))
    assert 1 <= result.total_requests <= 2
