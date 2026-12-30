"""
Purpose: `slokern doctor`: read-only Linux host, GPU, driver, VRAM, Python, vLLM, model cache, port, and power diagnostics.
Owner: Rajdeep
"""

from __future__ import annotations

import json
import platform
import sys
from typing import Any

from slokern import __version__
from slokern.presets import DEFAULT_PRESET_NAME, PINNED_VLLM_VERSION, check_preset_match, get_preset
from slokern.runtime.env import (
    TESTED_VERSIONS,
    find_model_snapshot,
    get_installed_version,
    is_linux,
    is_port_free,
    probe_gpu,
    probe_power_mode,
)


def run_doctor_checks(
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    preset_name: str = DEFAULT_PRESET_NAME,
    model: str | None = None,
    model_path: str | None = None,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []

    try:
        preset = get_preset(preset_name)
    except KeyError as exc:
        return {
            "version": __version__,
            "ok": False,
            "exit_code": 1,
            "error": str(exc),
            "checks": [],
            "warnings": [],
            "tested_versions": TESTED_VERSIONS,
        }

    target_model = model or preset.model
    target_rev = None if model else preset.model_revision

    # 1. OS / Linux
    linux_ok = is_linux()
    os_val = f"{platform.system()} {platform.release()} ({platform.machine()})"
    checks.append({
        "name": "os",
        "status": "PASS" if linux_ok else "FAIL",
        "value": os_val,
        "detail": "Linux supported." if linux_ok else "SLOKern v0.1.0 is Linux-only.",
        "remediation": None if linux_ok else "Run SLOKern on Linux (x86_64).",
    })

    # 2. Python
    py_ver = platform.python_version()
    py_ok = sys.version_info >= (3, 11)
    py_status = "PASS" if py_ok else "FAIL"
    py_detail = f"Tested on {TESTED_VERSIONS['python']}."
    if py_ok and not py_ver.startswith("3.12"):
        py_status = "WARN"
        py_detail = f"Compatible (>=3.11), though vLLM 0.35.0 was tested on {TESTED_VERSIONS['python']}."
    checks.append({
        "name": "python",
        "status": py_status,
        "value": py_ver,
        "detail": py_detail,
        "remediation": None if py_ok else "Use Python 3.11 or 3.12.",
    })

    # 3. GPU & driver + 4. VRAM
    gpu = probe_gpu()
    if gpu.get("available"):
        checks.append({
            "name": "gpu",
            "status": "PASS",
            "value": f"{gpu.get('name')} (driver {gpu.get('driver')})",
            "detail": f"Probed via {gpu.get('source')}.",
            "remediation": None,
        })
        total = gpu.get("vram_total_mib")
        free = gpu.get("vram_free_mib")
        used = gpu.get("vram_used_mib")
        vram_status = "PASS"
        vram_detail = f"{used} MiB used, {free} MiB free."
        remediation = None
        if free is not None and free < 6500:
            vram_status = "WARN"
            vram_detail += " Less than 6.5 GiB free — Qwen3-1.7B BF16 at 0.80 util needs ~6.5 GiB."
            remediation = "Stop other GPU processes before running `slokern serve`."
        checks.append({
            "name": "vram",
            "status": vram_status,
            "value": f"{total} MiB total" if total is not None else "unknown",
            "detail": vram_detail,
            "remediation": remediation,
        })
    else:
        checks.append({
            "name": "gpu",
            "status": "MISSING",
            "value": "unavailable",
            "detail": gpu.get("error", "No NVIDIA GPU detected."),
            "remediation": "Install NVIDIA drivers and `nvidia-ml-py` for GPU serving/telemetry.",
        })
        checks.append({
            "name": "vram",
            "status": "MISSING",
            "value": "unavailable",
            "detail": "Skipped because GPU probe returned no device.",
            "remediation": None,
        })

    # 5. vLLM pinned version
    vllm_ver = get_installed_version("vllm")
    if vllm_ver == PINNED_VLLM_VERSION:
        checks.append({
            "name": "vllm",
            "status": "PASS",
            "value": vllm_ver,
            "detail": f"Matches pinned version {PINNED_VLLM_VERSION}.",
            "remediation": None,
        })
    elif vllm_ver is not None:
        checks.append({
            "name": "vllm",
            "status": "FAIL",
            "value": vllm_ver,
            "detail": f"Expected pinned vLLM {PINNED_VLLM_VERSION}, found {vllm_ver}.",
            "remediation": f"Install `slokern[serve]` (vllm=={PINNED_VLLM_VERSION}) in your serving venv.",
        })
    else:
        checks.append({
            "name": "vllm",
            "status": "WARN",
            "value": "not installed",
            "detail": f"`slokern report`/`dashboard` work offline; `slokern serve` requires vLLM {PINNED_VLLM_VERSION}.",
            "remediation": f"Install optional extra: `pip install 'slokern[serve]'` (vllm=={PINNED_VLLM_VERSION}).",
        })

    # 6. Model cache
    snap = find_model_snapshot(target_model, target_rev, model_path=model_path)
    if snap["found"]:
        checks.append({
            "name": "model_cache",
            "status": "PASS",
            "value": snap["path"],
            "detail": f"Found via {snap['source']} (config.json + weights present).",
            "remediation": None,
        })
    else:
        checks.append({
            "name": "model_cache",
            "status": "WARN",
            "value": snap["path"],
            "detail": f"Local snapshot for {target_model} not found offline (weights are never bundled).",
            "remediation": "Pass `--model-path /path/to/model` or set `HF_HOME` / `HF_HUB_CACHE`.",
        })

    # 7. Port
    port_free = is_port_free(host, port)
    checks.append({
        "name": "port",
        "status": "PASS" if port_free else "FAIL",
        "value": f"{host}:{port}",
        "detail": "Port is free." if port_free else "Port is already in use.",
        "remediation": None if port_free else f"Choose another `--port` or stop the process using {host}:{port}.",
    })

    # 8. Power mode
    pwr = probe_power_mode()
    if pwr["ac_online"] is None and pwr["effective_profile"] is None:
        checks.append({
            "name": "power_mode",
            "status": "MISSING",
            "value": "unavailable",
            "detail": "Could not read AC power or ACPI/powerprofilesctl profile.",
            "remediation": "Verify AC power and performance mode manually before benchmarking.",
        })
    else:
        ac_str = "AC online" if pwr["ac_online"] else ("battery" if pwr["ac_online"] is False else "AC unknown")
        prof_str = pwr["effective_profile"] or "profile unknown"
        pwr_ok = (pwr["ac_online"] is not False) and (pwr["performance_mode"] is not False)
        checks.append({
            "name": "power_mode",
            "status": "PASS" if pwr_ok else "WARN",
            "value": f"{ac_str}, {prof_str}",
            "detail": "Suitable for repeatable benchmarks." if pwr_ok else "Connect AC power and set performance mode for repeatable latency.",
            "remediation": None if pwr_ok else "Run `powerprofilesctl set performance` and plug in AC power.",
        })

    # Preset mismatch warnings
    warnings.extend(
        check_preset_match(
            preset,
            gpu_name=gpu.get("name") if gpu.get("available") else None,
            model=target_model,
            prompt_tokens=preset.validated_on.get("prompt_tokens"),
            output_tokens=preset.validated_on.get("output_tokens"),
            vllm_version=vllm_ver,
        )
    )

    blocking = [c for c in checks if c["status"] == "FAIL"]
    return {
        "version": __version__,
        "ok": len(blocking) == 0,
        "exit_code": 0 if len(blocking) == 0 else 2,
        "preset": preset.name,
        "checks": checks,
        "warnings": warnings,
        "tested_versions": TESTED_VERSIONS,
    }


def _symbol(status: str) -> str:
    return {
        "PASS": "[PASS]",
        "WARN": "[WARN]",
        "FAIL": "[FAIL]",
        "MISSING": "[MISS]",
    }.get(status, f"[{status}]")


def doctor_command(
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    preset: str = DEFAULT_PRESET_NAME,
    model: str | None = None,
    model_path: str | None = None,
    json_output: bool = False,
) -> int:
    report = run_doctor_checks(
        host=host,
        port=port,
        preset_name=preset,
        model=model,
        model_path=model_path,
    )
    if json_output:
        print(json.dumps(report, indent=2))
        return int(report["exit_code"])

    if "error" in report:
        print(f"[ERROR] {report['error']}", file=sys.stderr)
        return int(report["exit_code"])

    print(f"SLOKern v{report['version']} doctor (preset: {report['preset']})")
    print("-" * 68)
    for chk in report["checks"]:
        print(f"{_symbol(chk['status']):<7} {chk['name']:<12} {chk['value']}")
        print(f"        {chk['detail']}")
        if chk.get("remediation"):
            print(f"        -> {chk['remediation']}")
    if report["warnings"]:
        print("-" * 68)
        for warn in report["warnings"]:
            print(f"[WARN]  {warn}")
    print("-" * 68)
    verdict = "READY (no blocking failures)" if report["ok"] else "BLOCKED (resolve [FAIL] items above)"
    print(f"Status: {verdict}")
    return int(report["exit_code"])
