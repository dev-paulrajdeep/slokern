"""
Purpose: Tests for process-group Ctrl+C cleanup, presets, mismatch warnings, and portable cache discovery.
Owner: Rajdeep
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from slokern.presets import (
    DEFAULT_PRESET_NAME,
    PINNED_VLLM_VERSION,
    build_vllm_command,
    check_preset_match,
    get_preset,
    load_presets,
)
from slokern.runtime.env import (
    find_model_snapshot,
    is_loopback_host,
    is_port_free,
    resolve_hf_hub_cache,
)
from slokern.runtime.procs import ManagedProcessGroup, _pid_alive


def test_presets_load_and_aliases():
    presets = load_presets()
    assert "baseline" in presets
    assert DEFAULT_PRESET_NAME in presets
    assert get_preset("base").name == "baseline"
    assert get_preset("tuned").name == DEFAULT_PRESET_NAME
    assert get_preset("best").name == DEFAULT_PRESET_NAME
    tuned = get_preset("tuned")
    assert tuned.max_num_seqs == 32
    assert tuned.enforce_eager is False
    assert tuned.attention_backend == "TRITON_ATTN"
    assert tuned.long_prefill_token_threshold == 172
    assert tuned.gpu_memory_utilization == 0.8
    with pytest.raises(KeyError):
        get_preset("does-not-exist")


def test_check_preset_match_exact_and_mismatches():
    tuned = get_preset("tuned")
    ok_warnings = check_preset_match(
        tuned,
        gpu_name="NVIDIA GeForce RTX 5060 Laptop GPU",
        model="Qwen/Qwen3-1.7B",
        prompt_tokens=512,
        output_tokens=64,
        vllm_version=PINNED_VLLM_VERSION,
    )
    assert ok_warnings == []

    mismatch_warnings = check_preset_match(
        tuned,
        gpu_name="NVIDIA A100-SXM4-80GB",
        model="meta-llama/Llama-3-8B",
        prompt_tokens=1024,
        output_tokens=128,
        vllm_version="0.99.0",
    )
    assert len(mismatch_warnings) == 4
    joined = " ".join(mismatch_warnings).lower()
    assert "a100" in joined and "benchmark" in joined
    assert "llama-3-8b" in joined
    assert "1024/128" in joined
    assert "0.99.0" in joined

    missing_gpu_warnings = check_preset_match(tuned, gpu_name=None)
    assert any("not detected" in w.lower() for w in missing_gpu_warnings)


def test_build_vllm_command_flags():
    tuned = get_preset("tuned")
    cmd = build_vllm_command(tuned, python_executable="/usr/bin/python3", host="127.0.0.1", port=18021)
    assert "--no-enforce-eager" in cmd
    assert "--attention-backend" in cmd and "TRITON_ATTN" in cmd
    assert "--long-prefill-token-threshold" in cmd and "172" in cmd
    assert "--max-num-seqs" in cmd and "32" in cmd
    assert "--gpu-memory-utilization" in cmd and "0.80" in cmd
    assert "--disable-prefix-caching" in cmd
    assert "--async-scheduling" in cmd

    base = get_preset("baseline")
    cmd_base = build_vllm_command(base, python_executable="/usr/bin/python3", host="127.0.0.1", port=8000)
    assert "--enforce-eager" in cmd_base
    assert "--max-num-seqs" in cmd_base and "4" in cmd_base
    assert "--attention-backend" not in cmd_base


def test_portable_cache_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    assert resolve_hf_hub_cache() == tmp_path / "hf" / "hub"

    rev = "abc123"
    snap = tmp_path / "hf" / "hub" / "models--Qwen--Qwen3-1.7B" / "snapshots" / rev
    snap.mkdir(parents=True)
    (snap / "config.json").write_text("{}", encoding="utf-8")
    (snap / "model.safetensors").write_bytes(b"weights")

    res = find_model_snapshot("Qwen/Qwen3-1.7B", rev)
    assert res["found"] is True
    assert res["source"] == "hf_cache_pinned"

    missing = find_model_snapshot("Qwen/Qwen3-99B", "deadbeef")
    assert missing["found"] is False

    custom = tmp_path / "local-model"
    custom.mkdir()
    (custom / "config.json").write_text("{}", encoding="utf-8")
    (custom / "model.safetensors").write_bytes(b"x")
    res_local = find_model_snapshot("ignored", model_path=custom)
    assert res_local["found"] is True
    assert res_local["source"] == "model_path"


def test_loopback_and_port_check():
    assert is_loopback_host("127.0.0.1") is True
    assert is_loopback_host("localhost") is True
    assert is_loopback_host("::1") is True
    assert is_loopback_host("0.0.0.0") is False
    assert is_loopback_host("192.168.1.5") is False
    assert isinstance(is_port_free("127.0.0.1", 0), bool)


@pytest.mark.skipif(os.name != "posix", reason="POSIX process-group test")
def test_managed_process_group_stops_parent_and_child(tmp_path: Path):
    pid_file = tmp_path / "child.pid"
    script = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    pg = ManagedProcessGroup([sys.executable, "-c", script])
    proc = pg.start()
    deadline = time.monotonic() + 5.0
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pid_file.exists(), "Child PID file was not written"
    child_pid = int(pid_file.read_text(encoding="utf-8").strip())
    assert _pid_alive(proc.pid)
    assert _pid_alive(child_pid)

    info = pg.terminate(grace_seconds=2.0)
    assert info["started"] is True
    assert info["alive"] is False
    time.sleep(0.1)
    assert not _pid_alive(proc.pid)
    assert not _pid_alive(child_pid)


@pytest.mark.skipif(os.name != "posix", reason="POSIX process-group test")
def test_managed_process_group_escalates_sigkill_on_sigterm_ignore():
    script = (
        "import signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "time.sleep(60)\n"
    )
    pg = ManagedProcessGroup([sys.executable, "-c", script])
    proc = pg.start()
    time.sleep(0.15)
    info = pg.terminate(grace_seconds=0.3)
    assert info["escalated"] is True
    assert info["signal"] == "SIGKILL"
    assert info["alive"] is False
    assert not _pid_alive(proc.pid)
