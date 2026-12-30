"""
Purpose: `slokern serve`: launch and supervise vLLM 0.35.0 with a chosen profile and clean Ctrl+C GPU release.
Owner: Rajdeep
"""

from __future__ import annotations

import json
import os
import shlex
import signal
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from slokern.presets import (
    DEFAULT_PRESET_NAME,
    PINNED_VLLM_VERSION,
    build_vllm_command,
    check_preset_match,
    get_preset,
)
from slokern.runtime.env import (
    find_model_snapshot,
    get_installed_version,
    is_linux,
    is_loopback_host,
    is_port_free,
    probe_gpu,
    resolve_hf_hub_cache,
)
from slokern.runtime.procs import ManagedProcessGroup


def _wait_for_health(base_url: str, proc_group: ManagedProcessGroup, timeout_s: float = 180.0) -> bool:
    health_url = f"{base_url.rstrip('/')}/health"
    deadline = time.monotonic() + timeout_s
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.monotonic() < deadline:
        if proc_group.poll() is not None:
            return False
        try:
            with opener.open(health_url, timeout=2.0) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(1.0)
    return False


def serve_command(
    *,
    preset: str = DEFAULT_PRESET_NAME,
    model: str | None = None,
    model_path: str | None = None,
    served_model_name: str | None = None,
    host: str = "127.0.0.1",
    port: int = 8000,
    max_model_len: int | None = None,
    gpu_memory_utilization: float | None = None,
    max_num_seqs: int | None = None,
    max_num_batched_tokens: int | None = None,
    enforce_eager: bool | None = None,
    attention_backend: str | None = None,
    long_prefill_token_threshold: int | None = None,
    async_scheduling: bool | None = None,
    allow_remote: bool = False,
    offline: bool = True,
    print_command: bool = False,
    dry_run: bool = False,
    startup_timeout_s: float = 180.0,
    json_output: bool = False,
) -> int:
    try:
        chosen = get_preset(preset)
    except KeyError as exc:
        if json_output:
            print(json.dumps({"ok": False, "error": str(exc)}))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if not allow_remote and not is_loopback_host(host):
        msg = (
            f"Refusing to bind vLLM to non-loopback host '{host}'. "
            "Pass --allow-remote to expose it beyond 127.0.0.1."
        )
        if json_output:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"[ERROR] {msg}", file=sys.stderr)
        return 1

    gpu = probe_gpu()
    vllm_ver = get_installed_version("vllm")
    effective_model = model_path or model or chosen.model
    warnings = check_preset_match(
        chosen,
        gpu_name=gpu.get("name") if gpu.get("available") else None,
        model=model or (None if model_path else chosen.model),
        prompt_tokens=chosen.validated_on.get("prompt_tokens"),
        output_tokens=chosen.validated_on.get("output_tokens"),
        vllm_version=vllm_ver,
    )
    if not is_linux():
        warnings.append("SLOKern v0.1.0 is Linux-only; vLLM serving may fail on this OS.")

    command = build_vllm_command(
        chosen,
        python_executable=sys.executable,
        host=host,
        port=port,
        model_override=model_path or model,
        served_model_name=served_model_name,
        max_model_len=max_model_len,
        gpu_memory_utilization=gpu_memory_utilization,
        max_num_seqs=max_num_seqs,
        max_num_batched_tokens=max_num_batched_tokens,
        enforce_eager=enforce_eager,
        attention_backend=attention_backend,
        long_prefill_token_threshold=long_prefill_token_threshold,
        async_scheduling=async_scheduling,
        use_revision=(model is None and model_path is None),
    )

    if print_command or dry_run:
        payload: dict[str, Any] = {
            "ok": True,
            "preset": chosen.name,
            "command": command,
            "command_str": shlex.join(command),
            "host": host,
            "port": port,
            "model": effective_model,
            "vllm_version": vllm_ver,
            "warnings": warnings,
        }
        if json_output:
            print(json.dumps(payload, indent=2))
        else:
            for warn in warnings:
                print(f"[WARN] {warn}", file=sys.stderr)
            print(shlex.join(command))
        return 0

    if vllm_ver != PINNED_VLLM_VERSION:
        msg = (
            f"SLOKern v0.1.0 requires pinned vLLM {PINNED_VLLM_VERSION}, "
            f"but found {vllm_ver or 'none'}. Install `slokern[serve]` in this environment."
        )
        if json_output:
            print(json.dumps({"ok": False, "error": msg, "vllm_version": vllm_ver}))
        else:
            print(f"[ERROR] {msg}", file=sys.stderr)
        return 4

    if not is_port_free(host, port):
        msg = f"Port {host}:{port} is already in use. Stop the existing server or pass --port."
        if json_output:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"[ERROR] {msg}", file=sys.stderr)
        return 4

    if offline and not model_path:
        snap = find_model_snapshot(
            model or chosen.model,
            None if model else chosen.model_revision,
        )
        if not snap["found"]:
            msg = (
                f"Offline model snapshot not found at {snap['path']}. "
                "Weights are not bundled — pass --model-path, set HF_HOME/HF_HUB_CACHE, "
                "or pass --online to allow Hugging Face lookup."
            )
            if json_output:
                print(json.dumps({"ok": False, "error": msg}))
            else:
                print(f"[ERROR] {msg}", file=sys.stderr)
            return 4

    hub_cache = resolve_hf_hub_cache()
    env = dict(os.environ)
    env.setdefault("VLLM_NO_USAGE_STATS", "1")
    env.setdefault("VLLM_USE_FLASHINFER_SAMPLER", "0")
    env.setdefault("DO_NOT_TRACK", "1")
    env.setdefault("NO_PROXY", "127.0.0.1,localhost")
    if offline:
        env.setdefault("HF_HUB_OFFLINE", "1")
        env.setdefault("TRANSFORMERS_OFFLINE", "1")
        if hub_cache.exists():
            env.setdefault("HF_HUB_CACHE", str(hub_cache))
            env.setdefault("HF_HOME", str(hub_cache.parent))

    if not json_output:
        for warn in warnings:
            print(f"[WARN] {warn}", file=sys.stderr)
        print(f"Starting vLLM {PINNED_VLLM_VERSION} preset='{chosen.name}' on http://{host}:{port}", flush=True)
        print("Press Ctrl+C to stop vLLM and all child processes.", flush=True)

    base_url = f"http://{host}:{port}"
    gpu_before = gpu if gpu.get("available") else None
    proc_group = ManagedProcessGroup(command, env=env)
    interrupted = False

    def _on_signal(signum, frame):
        nonlocal interrupted
        interrupted = True
        raise KeyboardInterrupt

    old_int = signal.signal(signal.SIGINT, _on_signal)
    old_term = signal.signal(signal.SIGTERM, _on_signal)
    try:
        proc_group.start()
        ready = _wait_for_health(base_url, proc_group, timeout_s=startup_timeout_s)
        if not ready:
            rc = proc_group.poll()
            msg = (
                f"vLLM exited early with code {rc}."
                if rc is not None
                else f"vLLM did not become healthy within {startup_timeout_s:.0f}s."
            )
            if json_output:
                print(json.dumps({"ok": False, "error": msg, "warnings": warnings}))
            else:
                print(f"[ERROR] {msg}", file=sys.stderr)
            return 4

        if json_output:
            print(json.dumps({
                "ok": True,
                "status": "READY",
                "preset": chosen.name,
                "url": base_url,
                "pid": proc_group.process.pid if proc_group.process else None,
                "warnings": warnings,
            }), flush=True)
        else:
            print(f"[READY] Serving at {base_url} (served model: {served_model_name or chosen.served_model_name})", flush=True)

        while proc_group.poll() is None:
            time.sleep(0.5)
        rc = proc_group.poll() or 0
        if not json_output:
            print(f"vLLM exited with code {rc}.", flush=True)
        return 0 if rc == 0 else 4
    except KeyboardInterrupt:
        interrupted = True
        if not json_output:
            print("\nStopping vLLM process group...", flush=True)
        return 130
    finally:
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGTERM, old_term)
        cleanup = proc_group.terminate(grace_seconds=10.0)
        if not json_output and cleanup.get("started"):
            gpu_after = probe_gpu() if gpu_before else None
            mem_msg = ""
            if gpu_after and gpu_after.get("available"):
                mem_msg = f" GPU VRAM used: {gpu_after.get('vram_used_mib')} MiB."
            state = "cleanly stopped" if not cleanup.get("alive") else "WARNING: process still alive"
            print(f"[CLEANUP] {state} (signal={cleanup.get('signal')}, escalated={cleanup.get('escalated')}).{mem_msg}", flush=True)
        if interrupted and not json_output:
            Path(".")  # no-op keep explicit readability
