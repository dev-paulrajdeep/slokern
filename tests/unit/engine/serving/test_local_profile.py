"""Static launch policy fixtures. No model or engine required."""

import os
import sys

import pytest

from slokern.engine.serving import local_profile as profile


def test_no_launch_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["local_profile"])
    monkeypatch.setattr(os, "execve", lambda *_: pytest.fail("unexpected launch"))
    assert not any(vars(profile._parser().parse_args([])).values())
    profile.main()


def test_scheduler_flags_are_independent() -> None:
    baseline = profile._command(eight_seqs=False, cap_inflight=False)
    index = baseline.index("--max-num-seqs") + 1
    assert baseline[index] == "4"
    assert "--max-num-queued-reqs" not in baseline
    assert baseline[baseline.index("--max-num-batched-tokens") + 1] == "1024"
    for wider in (False, True):
        expected = baseline.copy()
        expected[index] = "8" if wider else "4"
        assert profile._command(eight_seqs=wider, cap_inflight=False) == expected
        assert profile._command(eight_seqs=wider, cap_inflight=True) == [
            *expected, "--max-num-queued-reqs", "8"
        ]


def test_missing_cache_fails_closed(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> None:
    monkeypatch.setattr(sys, "prefix", f"{tmp_path}/venv")
    monkeypatch.setattr(sys, "argv", ["local_profile", "--serve"])
    monkeypatch.setattr(os, "execve", lambda *_: pytest.fail("unexpected launch"))
    with pytest.raises(SystemExit, match="2"):
        profile.main()
