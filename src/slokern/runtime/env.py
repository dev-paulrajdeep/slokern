"""
Purpose: Portable Linux environment, GPU, cache, port, and power-mode probes (no hardcoded home paths).
Owner: Rajdeep
"""

from __future__ import annotations

import importlib.metadata as importlib_metadata
import os
import platform
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any


TESTED_VERSIONS: dict[str, str] = {
    "os": "Linux (x86_64)",
    "python": "3.12.12 (requires >=3.11)",
    "vllm": "0.35.0 (pinned)",
    "pytorch": "2.14.0+cu132",
    "cuda": "13.2",
    "driver": "620.85.02",
    "gpu": "NVIDIA GeForce RTX 5060 Laptop GPU (8,151 MiB)",
}

THROTTLE_BITS: dict[int, str] = {
    0x04: "SW_POWER_CAP",
    0x08: "HW_SLOWDOWN",
    0x20: "SW_THERMAL_SLOWDOWN",
    0x40: "HW_THERMAL_SLOWDOWN",
    0x80: "HW_POWER_BRAKE_SLOWDOWN",
}


def is_linux() -> bool:
    return platform.system().lower() == "linux"


def get_installed_version(package_name: str) -> str | None:
    try:
        return importlib_metadata.version(package_name)
    except importlib_metadata.PackageNotFoundError:
        return None


def resolve_hf_hub_cache(explicit_cache: str | Path | None = None) -> Path:
    """Resolve Hugging Face hub cache using standard env vars and XDG conventions."""
    if explicit_cache:
        return Path(explicit_cache).expanduser()
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"]).expanduser()
    if os.environ.get("HF_HOME"):
        return Path(os.environ["HF_HOME"]).expanduser() / "hub"
    if os.environ.get("XDG_CACHE_HOME"):
        return Path(os.environ["XDG_CACHE_HOME"]).expanduser() / "huggingface" / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def find_model_snapshot(
    model_id: str,
    revision: str | None = None,
    *,
    model_path: str | Path | None = None,
    hub_cache: Path | None = None,
) -> dict[str, Any]:
    """Locate a local model directory or cached Hugging Face snapshot without network calls."""
    if model_path:
        p = Path(model_path).expanduser()
        has_cfg = (p / "config.json").is_file()
        has_weights = any(p.glob("*.safetensors")) or any(p.glob("*.bin"))
        return {
            "found": has_cfg and has_weights,
            "path": str(p),
            "source": "model_path",
            "has_config": has_cfg,
            "has_weights": has_weights,
        }

    hub = resolve_hf_hub_cache(hub_cache)
    repo_dir = hub / f"models--{model_id.replace('/', '--')}"
    snapshots_dir = repo_dir / "snapshots"
    if revision:
        snap = snapshots_dir / revision
        has_cfg = (snap / "config.json").is_file()
        has_weights = any(snap.glob("*.safetensors")) or any(snap.glob("*.bin"))
        return {
            "found": has_cfg and has_weights,
            "path": str(snap),
            "source": "hf_cache_pinned",
            "has_config": has_cfg,
            "has_weights": has_weights,
            "hub_cache": str(hub),
        }

    if snapshots_dir.is_dir():
        for snap in sorted(snapshots_dir.iterdir()):
            if (snap / "config.json").is_file() and (
                any(snap.glob("*.safetensors")) or any(snap.glob("*.bin"))
            ):
                return {
                    "found": True,
                    "path": str(snap),
                    "source": "hf_cache_any",
                    "has_config": True,
                    "has_weights": True,
                    "hub_cache": str(hub),
                }

    return {
        "found": False,
        "path": str(repo_dir),
        "source": "hf_cache_missing",
        "has_config": False,
        "has_weights": False,
        "hub_cache": str(hub),
    }


def probe_gpu() -> dict[str, Any]:
    """Read-only GPU probe via NVML (preferred) with nvidia-smi fallback."""
    try:
        import pynvml as nv  # type: ignore[import-not-found]

        nv.nvmlInit()
        try:
            handle = nv.nvmlDeviceGetHandleByIndex(0)
            mem = nv.nvmlDeviceGetMemoryInfo(handle)
            name = nv.nvmlDeviceGetName(handle)
            if isinstance(name, bytes):
                name = name.decode("utf-8", errors="replace")
            driver = nv.nvmlSystemGetDriverVersion()
            if isinstance(driver, bytes):
                driver = driver.decode("utf-8", errors="replace")
            temp_c = nv.nvmlDeviceGetTemperature(handle, 0)
            try:
                watts = nv.nvmlDeviceGetPowerUsage(handle) / 1000.0
            except Exception:
                watts = None
            try:
                sm_mhz = nv.nvmlDeviceGetClockInfo(handle, nv.NVML_CLOCK_SM)
            except Exception:
                sm_mhz = None
            try:
                reasons = nv.nvmlDeviceGetCurrentClocksEventReasons(handle)
                throttle_flags = [label for bit, label in THROTTLE_BITS.items() if reasons & bit]
            except Exception:
                reasons = None
                throttle_flags = []
            try:
                compute_procs = [p.pid for p in nv.nvmlDeviceGetComputeRunningProcesses(handle)]
            except Exception:
                compute_procs = []
            return {
                "available": True,
                "source": "nvml",
                "name": name,
                "driver": driver,
                "vram_total_mib": round(mem.total / (1024 * 1024), 1),
                "vram_used_mib": round(mem.used / (1024 * 1024), 1),
                "vram_free_mib": round(mem.free / (1024 * 1024), 1),
                "temp_c": temp_c,
                "watts": round(watts, 2) if watts is not None else None,
                "sm_mhz": sm_mhz,
                "throttle_flags": throttle_flags,
                "reasons": reasons,
                "compute_pids": compute_procs,
            }
        finally:
            try:
                nv.nvmlShutdown()
            except Exception:
                pass
    except Exception as nvml_exc:
        smi = shutil.which("nvidia-smi")
        if not smi:
            return {
                "available": False,
                "source": "missing",
                "error": f"NVML unavailable ({type(nvml_exc).__name__}) and nvidia-smi not found on PATH",
            }
        try:
            out = subprocess.check_output(
                [
                    smi,
                    "--query-gpu=name,driver_version,memory.total,memory.used,memory.free,temperature.gpu,power.draw,clocks.sm",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
                timeout=5,
                stderr=subprocess.DEVNULL,
            ).strip()
            line = out.splitlines()[0]
            parts = [p.strip() for p in line.split(",")]
            def _opt_float(val: str) -> float | None:
                try:
                    return float(val)
                except ValueError:
                    return None
            return {
                "available": True,
                "source": "nvidia-smi",
                "name": parts[0],
                "driver": parts[1],
                "vram_total_mib": _opt_float(parts[2]),
                "vram_used_mib": _opt_float(parts[3]),
                "vram_free_mib": _opt_float(parts[4]),
                "temp_c": _opt_float(parts[5]),
                "watts": _opt_float(parts[6]),
                "sm_mhz": _opt_float(parts[7]),
                "throttle_flags": [],
                "reasons": None,
                "compute_pids": [],
            }
        except Exception as smi_exc:
            return {
                "available": False,
                "source": "error",
                "error": f"nvidia-smi failed: {smi_exc}",
            }


def probe_power_mode() -> dict[str, Any]:
    """Inspect Linux AC power status and platform/powerprofilesctl performance mode."""
    ac_online: bool | None = None
    ac_paths = sorted(Path("/sys/class/power_supply").glob("*/online")) if Path("/sys/class/power_supply").is_dir() else []
    for p in ac_paths:
        if any(tok in p.parent.name.upper() for tok in ("AC", "ACAD", "ADP", "MAINS")):
            try:
                ac_online = p.read_text(encoding="utf-8").strip() == "1"
                break
            except OSError:
                continue

    platform_profile: str | None = None
    pp = Path("/sys/firmware/acpi/platform_profile")
    if pp.is_file():
        try:
            platform_profile = pp.read_text(encoding="utf-8").strip()
        except OSError:
            pass

    ppd_profile: str | None = None
    ppc = shutil.which("powerprofilesctl")
    if ppc:
        try:
            ppd_profile = subprocess.check_output(
                [ppc, "get"], text=True, timeout=3, stderr=subprocess.DEVNULL
            ).strip()
        except Exception:
            pass

    effective_profile = ppd_profile or platform_profile
    return {
        "ac_online": ac_online,
        "platform_profile": platform_profile,
        "powerprofilesctl": ppd_profile,
        "effective_profile": effective_profile,
        "performance_mode": (effective_profile == "performance") if effective_profile else None,
    }


def is_port_free(host: str, port: int) -> bool:
    """Check whether TCP host:port is currently free to bind."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def is_loopback_host(host: str) -> bool:
    normalized = host.strip().lower().strip("[]")
    return normalized in {"127.0.0.1", "localhost", "::1"}
