# Changelog

All notable changes to SLOKern are documented in this file.

## [0.1.0] — 2026-12-30

### Added
- **Unified `slokern` Linux CLI:**
  - `slokern doctor` — read-only checks for OS, Python, GPU, driver, VRAM, pinned `vllm==0.35.0`, offline model cache, TCP port availability, and Linux power mode (`--json`, exit codes `0`/`2`).
  - `slokern serve` — launches and supervises `vllm==0.35.0` using named presets (`baseline`, `rtx5060-qwen3-1.7b-512-64` / aliases `base`, `tuned`, `best`), warns on GPU/model/workload mismatches, refuses non-loopback binds unless `--allow-remote`, and cleans up the full child process group on `Ctrl+C` (`SIGTERM` → `SIGKILL` escalation).
  - `slokern bench` — bounded open-loop capacity test against declared SLOs (`TTFT p95`, `E2E p95`, error fraction, sweep delivery), streaming JSONL traces, optional NVML telemetry (`MISSING` when unavailable), deterministic exit codes (`0` `FEASIBLE`, `2` `INFEASIBLE`, `3` `INCONCLUSIVE`, `4` execution error, `130` interrupted).
  - `slokern report` — summarizes and compares saved capacity/bench runs (`--compare`, `--json`) while preserving legacy `search_result.json` experiment reports.
  - `slokern dashboard` — starts a minimal, offline, read-only local web UI strictly on `127.0.0.1`.
- **Minimal Offline Read-Only Web Dashboard (`src/slokern/dashboard/`):**
  - Bundled zero-build static assets (HTML/CSS/vanilla JS/inline SVG, no CDN, strict CSP, no NVIDIA logo or endorsement implication).
  - Host header allowlist (`127.0.0.1`, `localhost`, `[::1]`; returns HTTP `421` otherwise) and read-only enforcement (`GET`/`HEAD` only; HTTP `405` on writes).
  - Five single-question screens: Live Run, Run History, Baseline vs Tuned (with repeat ranges and tradeoffs), Latency vs Offered Rate (with SLO lines), and GPU Telemetry (VRAM, power, temperature, SM clock, `SW_POWER_CAP`).
  - Explicit `MEASURED`, `DEMO`, and `MISSING` provenance labeling. Ships only a compact synthetic `DEMO` fixture loaded exclusively with `--demo`.
- **Portable Packaging & Presets:**
  - `slokern.__version__ = "0.1.0"`, Linux classifiers, `include-package-data = false`, explicit `package-data`, zero hardcoded `/home/` or `../local-vllm` paths in `src/slokern/`.
  - Optional extras: `slokern[bench]` (`aiohttp`, `nvidia-ml-py`, `psutil`) and `slokern[serve]` (`vllm==0.35.0` plus bench dependencies).
  - Bundled tuned preset `rtx5060-qwen3-1.7b-512-64` with automatic mismatch warnings.
- **Documentation & Tests:**
  - `docs/quickstart.md` with tested versions, install/quickstart/uninstall steps, and dependency license table.
  - Unit tests covering CLI commands, presets/cache discovery, POSIX process-group cleanup, Host-header validation, read-only enforcement, and provenance labeling.

### Changed
- Relocated the legacy HTTP control-plane API server from `slokern serve` to **`slokern api`**.

### Tested Versions (Linux x86_64)
- Python `3.12.12` (package supports `>=3.11`)
- `vllm==0.35.0` (pinned for `serve`)
- PyTorch `2.14.0+cu132`, CUDA `13.2`, Triton `3.8.0`, driver `620.85.02`
- Hardware preset validated on: `NVIDIA GeForce RTX 5060 Laptop GPU` (`8,151 MiB`), `Qwen/Qwen3-1.7B` BF16, `512` in / `64` out
- License: Apache-2.0 (`LICENSE`)
