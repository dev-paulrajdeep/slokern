# SLOKern
### Optimize inference. Verify performance.

> **SLOKern is an independent, SLO-aware LLM inference optimization toolkit that benchmarks bounded serving configurations, identifies the highest-goodput or lowest-cost configuration that meets declared latency and error-rate objectives, and independently verifies the result.**

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Platform: Linux x86_64](https://img.shields.io/badge/Platform-Linux_x86__64-2ea44f.svg)](docs/quickstart.md)
[![Version: 0.1.0](https://img.shields.io/badge/Version-0.1.0-76B900.svg)](CHANGELOG.md)
[![Status: Individual Project](https://img.shields.io/badge/Project-Individual_Engineering-1f6feb.svg)](docs/ownership.md)

**Core Principle:** *Do not guess the optimal configuration. Find it experimentally, then verify it.*

SLOKern is an individual engineering project designed, built, and maintained by **Rajdeep Paul**. It is an independent open-source project and is not affiliated with or endorsed by NVIDIA.

---

## Linux Release v0.1.0 Quickstart

Install SLOKern (`slokern` CLI + offline, read-only local web dashboard):

```bash
pip install dist/slokern-0.1.0-py3-none-any.whl            # CLI, doctor, report, dashboard
pip install "dist/slokern-0.1.0-py3-none-any.whl[bench]"   # + aiohttp, NVML telemetry, psutil
pip install "dist/slokern-0.1.0-py3-none-any.whl[serve]"   # + pinned vLLM 0.35.0 serving

slokern doctor --json
slokern serve --preset rtx5060-qwen3-1.7b-512-64 --port 8000
slokern bench --url http://127.0.0.1:8000 --rate 4.3 --duration 40
slokern report runs/base --compare runs/tuned
slokern dashboard --runs-dir runs --port 8080              # or --demo
```

Model weights are **not** bundled. Pass `--model-path /path/to/model` or set `HF_HOME` / `HF_HUB_CACHE` for offline serving.

See [docs/quickstart.md](docs/quickstart.md) and [CHANGELOG.md](CHANGELOG.md) for tested versions, exit codes, preset warnings, uninstall steps, and dependency licenses.

---

## Measured Benchmark Highlight (RTX 5060 Laptop · Qwen3-1.7B BF16)

Recomputed directly from immutable `requests.jsonl` traces and NVML telemetry across **3×200 s alternating confirmations** (`9,780` requests total, `0` errors, `0` preemptions, `gpu_memory_utilization = 0.80` fixed, `vLLM 0.35.0`):

| Metric | Baseline (`4.30 req/s`) | Tuned Preset (`12.00 req/s`) | Delta / Ratio |
|---|---:|---:|---:|
| Achieved Goodput (req/s) | `4.29` | **`11.95`** | **`2.79×` (`+178.8%`)** |
| Output Throughput (tok/s) | `274.47` | **`765.08`** | **`2.79×`** |
| Total Throughput (tok/s) | `2,470.21` | **`6,885.72`** | **`2.79×`** |
| TTFT p95 (ms, SLO ≤ 120) | `82.34` `[82.25–82.43]` | `108.14` `[101.28–111.97]` | `+25.80 ms` (tradeoff) |
| E2E p95 (ms, SLO ≤ 1500) | `928.97` `[928.68–929.39]` | `1,420.40` `[1,403.93–1,435.49]` | `+491.43 ms` (tradeoff) |
| ITL p95 (ms) | `14.03` `[13.78–14.42]` | `24.66` `[24.44–24.82]` | `+10.63 ms` (tradeoff) |
| ITL p99 / max (ms) | `55.88` / `59.03` | **`25.34`** / **`27.77`** | **`−54.7%`** / **`−53.0%`** |
| Peak VRAM (MiB) | `6,500.7` | `6,531.7` | `+31.0 MiB` (`+0.48%`) |
| Avg Board Power (W) | `96.01` (`SW_POWER_CAP 21%`) | `98.94` (`SW_POWER_CAP 99%`) | `+2.94 W` (tradeoff) |

**Tuned preset (`rtx5060-qwen3-1.7b-512-64`):** `--max-num-seqs=32 --no-enforce-eager --attention-backend=TRITON_ATTN --long-prefill-token-threshold=172 --async-scheduling --gpu-memory-utilization=0.80`.

> Results apply strictly to `Qwen/Qwen3-1.7B` BF16, `512 in / 64 out` prompts, `RTX 5060 Laptop 8 GB`, and `vLLM 0.35.0`. On any other GPU, model, or token shape, SLOKern emits a mismatch warning and recommends benchmarking on your target hardware. Full methodology and raw CSVs live in [docs/results/report.md](docs/results/report.md).

---

## Contents

- [Why SLOKern?](#why-slokern)
- [Core Invariants](#core-invariants)
- [Architecture](#architecture)
- [CLI Reference](#cli-reference)
- [Offline Read-Only Web Dashboard](#offline-read-only-web-dashboard)
- [Four-Domain State Separation](#four-domain-state-separation)
- [Execution Backends](#execution-backends)
- [Cost Accounting Policy](#cost-accounting-policy)
- [Testing & Verification](#testing--verification)
- [Known Limitations](#known-limitations)
- [Related Documentation](#related-documentation)

---

## Why SLOKern?

High aggregate token throughput often hides severe tail-latency regressions: pushing a serving engine harder can make average tokens/s look great while pushing p95 Time to First Token (`TTFT`) or End-to-End (`E2E`) latency past interactive SLO limits. Conversely, conservative defaults leave substantial GPU capacity unused.

SLOKern replaces manual trial-and-error tuning with a reproducible workflow:
1. Declare the workload shape, arrival rate, and hard SLO thresholds.
2. Measure a baseline and bounded serving-engine configurations with raw request-level JSONL traces.
3. Evaluate every hard constraint with deterministic Python code — never heuristics or LLMs.
4. Select the winning feasible candidate, rerun it independently under a fresh run ID, and inspect the evidence via CLI or local dashboard.

---

## Core Invariants

1. **Deterministic Evaluation:** Feasibility verdicts are computed strictly by deterministic Python code (`src/slokern/core/evaluator/` and `src/slokern/core/metrics/`).
2. **Missing ≠ Passing:** Missing or incomplete metrics return `INCONCLUSIVE` or `MISSING`, never a pass.
3. **Bounded Experiment Budgets:** Search campaigns enforce explicit candidate limits via preflight `validate_budget` and runtime `BudgetLimiter`.
4. **Independent Verification:** Winning configurations must be rerun under a fresh `verification_run_id` rather than copying search metrics.
5. **Traceable Raw Evidence:** Derived percentiles and throughput numbers recompute directly from unaggregated request traces (`requests.jsonl` / `raw_measurements.jsonl`).
6. **Honest Provenance:** Every CLI report and dashboard view explicitly tags data as `MEASURED`, `DEMO`, or `MISSING`.

---

## Architecture

SLOKern is structured as a modular monolith with isolated worker processes so UI rendering, telemetry polling, and logging overhead stay out of the request-generation loop.

```mermaid
flowchart LR
    CLI["slokern CLI\n(src/slokern/cli/)"]
    CLI --> Doctor["doctor\nHost & GPU checks"]
    CLI --> Serve["serve\nvLLM 0.35.0 supervisor"]
    CLI --> Bench["bench\nOpen-loop loadgen + SLO"]
    CLI --> Report["report\nSummary & compare"]
    CLI --> Dash["dashboard\n127.0.0.1 read-only UI"]
    CLI --> API["api\nControl-plane HTTP API"]

    Serve -->|POSIX process group| VLLM["vLLM 0.35.0\n(local GPU)"]
    Bench -->|HTTP streaming| VLLM
    Bench -->|JSONL traces + NVML| Store["Runs Directory"]
    Report --> Store
    Dash -->|GET / HEAD only| Store
```

| Subsystem | Path | Responsibility |
|---|---|---|
| **Contracts** | `src/slokern/contracts/` | Pydantic v2 schemas (`extra='forbid'`), versioned JSON schemas |
| **Core Metrics & Evaluator** | `src/slokern/core/` | Percentiles, TTFT/ITL/E2E scoring, SLO verdicts, 2×2 search, verification |
| **Presets & Runtime** | `src/slokern/presets/`, `src/slokern/runtime/` | Hardware-validated presets, mismatch warnings, portable probes, POSIX process-group cleanup |
| **Engine & Adapters** | `src/slokern/engine/` | Serving adapters (`vllm`, `local` Ollama, `fake`), loadgen, reporting, secret redaction |
| **CLI** | `src/slokern/cli/` | Unified `slokern` command (`python -m slokern` also supported) |
| **Local Dashboard** | `src/slokern/dashboard/` | Zero-build offline read-only web UI (HTML/CSS/JS/inline SVG) |
| **Legacy Control Plane API** | `src/slokern/api/` | Relocated to `slokern api` in v0.1.0 |

---

## CLI Reference

| Command | Purpose |
|---|---|
| `slokern doctor` | Read-only checks for OS, Python, GPU, driver, VRAM, pinned `vllm==0.35.0`, model cache, port, and power mode |
| `slokern serve` | Launch and supervise `vllm==0.35.0` with a named preset; `Ctrl+C` cleanly stops the full process group and frees GPU VRAM |
| `slokern bench` | Run a bounded open-loop capacity test against an SLO and persist `launch.json`, `schedule.json`, `requests.jsonl`, `metrics.json`, `host.jsonl`, `gc.json` |
| `slokern report <dir>` | Summarize and compare saved capacity runs (`--compare`, `--json`) or legacy `search_result.json` experiments |
| `slokern dashboard` | Start the minimal offline read-only web UI strictly on `127.0.0.1` (`--runs-dir`, `--demo`, `--port`) |
| `slokern api` | Run the legacy control-plane HTTP API server (previously `slokern serve`) |
| `slokern smoke-test` | Execute a single-request preflight health and streaming probe |
| `slokern optimize` | Run a bounded 2×2 grid optimization campaign from an `ExperimentSpec` |
| `slokern verify` | Independently rerun and audit a winning candidate under a fresh run ID |
| `slokern validate` | Validate an `ExperimentSpec` JSON file and budget limits |
| `slokern credentials` | Inspect, configure, or validate optional runtime credentials without exposing secret values |

All v0.1.0 commands support `--help`, `--json` (where applicable), and deterministic exit codes (`0` success/feasible, `1` usage error, `2` infeasible/blocked, `3` inconclusive, `4` execution error, `130` interrupted).

---

## Offline Read-Only Web Dashboard

- **Bound strictly to `127.0.0.1`:** refuses non-loopback binds.
- **Hardened offline defaults:** `Host` header allowlist (HTTP `421` on unexpected hosts), read-only enforcement (`GET`/`HEAD` only; HTTP `405` on writes), strict `Content-Security-Policy: default-src 'self'`, zero CDN/external requests.
- **Five focused screens:** Live Run, Run History, Baseline vs Tuned (with repeat `[min–max]` ranges and tradeoffs), Latency vs Offered Rate (inline SVG plots with dashed SLO lines), and GPU Telemetry (VRAM, board power, temperature, SM clock, `SW_POWER_CAP`).
- **Visual design:** obsidian background (`#0B0D0C`), green accent (`#76B900`), off-white text, pass/fail conveyed with text + symbol (`PASS ✓`, `FAIL ✗`, `INCONCLUSIVE ?`, `MISSING —`), never color alone.

---

## Four-Domain State Separation

```text
1. Execution Status:   PENDING → RUNNING → [ COMPLETED | FAILED | CANCELLED ]
2. Evidence Validity:  VALID | INVALID | CONTAMINATED
3. SLO Feasibility:    FEASIBLE | INFEASIBLE | INCONCLUSIVE
4. Verification State: NOT_RUN → VERIFYING → [ VERIFIED | VERIFICATION_FAILED | VERIFICATION_INCONCLUSIVE ]
```

- **Execution failure ≠ SLO failure:** OOMs, crashes, or HTTP transport failures are tracked separately from valid SLO breaches.
- **Client saturation → `INCONCLUSIVE`:** If client dispatch lag exceeds `10 ms` p95 or mean, the window is flagged contaminated and cannot win selection.

---

## Execution Backends

For the `smoke-test` / `optimize` / `verify` pipeline, SLOKern resolves backends in order: `--adapter` CLI flag → `SLOKERN_ADAPTER` env var → default (`vllm`). There is **zero silent fallback** if a chosen backend cannot initialize.

- **`vllm`:** OpenAI-compatible local vLLM serving endpoint (primary v0.1.0 workflow).
- **`local`:** Local Ollama loopback endpoint (`http://127.0.0.1:11434`) for offline streaming tests.
- **`fake`:** Deterministic offline simulator; all outputs are persistently labeled **`DEMO DATA`**.

---

## Cost Accounting Policy

- **Mode A (Monetary):** Used only when verified pricing rates are explicitly supplied with currency and time basis.
- **Mode B (Systems Proxy — default):** Monetary cost is reported as **`unavailable`** (never fabricated). Optimization ranks feasible candidates by resource-time (GPU-seconds/request) or throughput under SLO.

---

## Testing & Verification

```bash
# Full offline unit, contract, CLI, dashboard, and process-cleanup suite
pytest -m "not live"

# Schema drift & secret scans
python scripts/gen_contracts.py --check
python scripts/scan_secrets.py
```

For clean-venv wheel installation and short GPU smoke verification, see [docs/quickstart.md](docs/quickstart.md).

---

## Known Limitations

- **Linux only (`x86_64`)** for v0.1.0 packaging and serving.
- **Hardware-specific preset:** `rtx5060-qwen3-1.7b-512-64` applies only to that GPU/model/token shape; SLOKern warns on mismatch.
- **Bounded search space:** No claims of global optimality across arbitrary engine flags or unseen workloads.
- **Power-cap context:** Laptop benchmark results ran under a ~100 W `SW_POWER_CAP`; energy ratios reflect batch efficiency under that cap, not uncapped datacenter scaling.
- **Read-only dashboard:** v0.1.0 dashboard inspects saved runs and does not trigger live runs or modify server state.
- **No automatic cluster mutations:** SLOKern measures and recommends configurations; it never deploys to production automatically.

---

## Related Documentation

- [Linux v0.1.0 Quickstart & Uninstall](docs/quickstart.md)
- [Changelog](CHANGELOG.md)
- [Measured Benchmark Report (Qwen3-1.7B BF16)](docs/results/report.md)
- [Architecture & Contract Specification](docs/architecture.md)
- [Decision Policy & Feasibility Semantics](docs/decision-policy.md)
- [Metrics Definitions & Aggregation Rules](docs/metrics.md)
- [Experiment & Measurement Methodology](docs/experiment-methodology.md)
- [Installation Guide](docs/installation.md)
- [Ownership & Project Governance](docs/ownership.md)
- [License (Apache-2.0)](LICENSE)

---

**Author:** Rajdeep Paul · **License:** Apache-2.0

*Optimize inference. Verify performance.*
