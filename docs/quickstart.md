# SLOKern v0.1.0 — Linux Quickstart

**Platform:** Linux only (`x86_64`).  
**License:** Apache-2.0 ([`LICENSE`](../LICENSE)).  
**Independence:** SLOKern is an independent open-source project and is not affiliated with or endorsed by NVIDIA.

## Tested Versions

| Component | Tested Version |
|---|---|
| OS | Linux (`x86_64`) |
| Python | `3.12.12` (requires `>=3.11`) |
| vLLM | `0.35.0` (pinned in `slokern[serve]`) |
| PyTorch | `2.14.0+cu132` |
| CUDA | `13.2` |
| Triton | `3.8.0` |
| NVIDIA Driver | `620.85.02` |
| Validated GPU Preset | `NVIDIA GeForce RTX 5060 Laptop GPU` (`8,151 MiB`), `Qwen/Qwen3-1.7B` BF16, `512 in / 64 out` |

> **Preset Warning:** The bundled tuned preset `rtx5060-qwen3-1.7b-512-64` (aliases: `tuned`, `best`) was measured **only** for RTX 5060 Laptop 8 GB, `Qwen/Qwen3-1.7B` BF16, and `512/64` prompts. On any other GPU, model, or prompt/output shape, SLOKern emits a warning — run your own `slokern bench` sweep before relying on it.

## Install from Wheel

Base install (CLI, `doctor`, `report`, offline `dashboard` — lightweight, only requires `pydantic`):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install dist/slokern-0.1.0-py3-none-any.whl
```

With benchmarking & NVML telemetry:

```bash
pip install "dist/slokern-0.1.0-py3-none-any.whl[bench]"
```

With GPU serving (pinned `vllm==0.35.0`, Linux CUDA environment):

```bash
pip install "dist/slokern-0.1.0-py3-none-any.whl[serve]"
```

Model weights are **not** bundled. Pass `--model-path /path/to/Qwen3-1.7B` or point `HF_HOME` / `HF_HUB_CACHE` at an existing Hugging Face cache.

## Quickstart Workflow

```bash
# 1. Check host readiness (GPU, driver, VRAM, Python, vLLM 0.35.0, cache, port, power mode)
slokern doctor
slokern doctor --json

# 2. Preview or start vLLM (Ctrl+C stops the entire process group and frees the GPU)
slokern serve --preset rtx5060-qwen3-1.7b-512-64 --print-command
slokern serve --preset rtx5060-qwen3-1.7b-512-64 --port 8000 --model-path /path/to/model

# 3. Run a bounded open-loop capacity test against an SLO
slokern bench --url http://127.0.0.1:8000 --model slokern-qwen3-1.7b \
  --rate 4.3 --duration 40 --preset baseline --output-dir runs/base

# 4. Summarize and compare saved runs
slokern report runs/base --compare runs/tuned
slokern report runs/base --compare runs/tuned --json

# 5. Open the offline read-only local dashboard (127.0.0.1 only)
slokern dashboard --runs-dir runs --port 8080
slokern dashboard --demo --port 8080   # synthetic DEMO fixture preview
```

Legacy control-plane HTTP API server (previously `slokern serve`):

```bash
slokern api --host 127.0.0.1 --port 8001 --artifacts-dir artifacts
```

## Exit Codes

| Code | Meaning |
|---:|---|
| `0` | Success / `FEASIBLE` (SLO passed) |
| `1` | Usage / invalid input / missing file error |
| `2` | `INFEASIBLE` (SLO violated) or `doctor` blocking failure |
| `3` | `INCONCLUSIVE` / contaminated / invalid evidence |
| `4` | Execution error (unreachable endpoint, vLLM version mismatch, server crash) |
| `130` | Interrupted by `Ctrl+C` (`SIGINT`) or `SIGTERM` after cleanup |

## Dashboard Security & Provenance

- Strictly binds to `127.0.0.1` (refuses `0.0.0.0` or external hosts).
- Validates the `Host` header against loopback values (`127.0.0.1`, `localhost`, `[::1]`) and returns HTTP `421` otherwise.
- Read-only in v0.1.0 (`GET` / `HEAD` only; returns HTTP `405` on writes).
- Offline-only with strict `Content-Security-Policy: default-src 'self'`; no CDN or external assets.
- Labels every dataset **`MEASURED`**, **`DEMO`**, or **`MISSING`** — missing metrics are shown as `—`, never filled with fake values.

## Uninstall

```bash
pip uninstall -y slokern
# Optional: remove saved run artifacts or virtual environment
rm -rf runs .venv
```

## Dependency Licenses

Checked from installed package metadata (`artifacts/local-vllm/venv`):

| Package | Scope | Version Tested | License |
|---|---|---|---|
| `pydantic` | Base | `2.14.4` | `MIT` |
| `pydantic-core` | Transitive (base) | `2.50.5` | `MIT` |
| `annotated-types` | Transitive (base) | `0.8.0` | `MIT` |
| `typing-extensions` | Transitive (base) | `4.16.0` | `PSF-2.0` |
| `typing-inspection` | Transitive (base) | `0.4.5` | `MIT` |
| `aiohttp` | Optional (`bench`, `serve`) | `3.14.5` | `Apache-2.0 AND MIT` |
| `nvidia-ml-py` | Optional (`bench`, `serve`) | `13.620.70` | `BSD` |
| `psutil` | Optional (`bench`, `serve`) | `7.2.2` | `BSD-3-Clause` |
| `vllm` | Optional (`serve`, pinned) | `0.35.0` | `Apache-2.0` |
| `torch` | Transitive (`serve`) | `2.14.0+cu132` | `Apache-2.0 / BSD-2-Clause` |
| `triton` | Transitive (`serve`) | `3.8.0` | `MIT` |
| `setuptools` | Build | `80.10.2` | `MIT` |
