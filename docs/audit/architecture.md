# Local goodput audit · 2026-12-28 UTC

Static review against main a245f33. The separate checkout bench/local-vllm at
2fb9855 has additional experiments, contract changes and uncommitted study files.
Nothing from that checkout is a dependency of the main application. No live probes,
tests or experiments were run. All prospective gains are hypotheses.

## A request through main

1. The React dashboard (frontend/src/api/client.ts) can request a campaign or
   display **DEMO DATA**. The API keeps campaign state under a lock and starts a
   background thread (api/routes/campaigns.py:42–46, 582–608). Bounded progress
   queues (api/sse.py:23–42) are separate from inference SSE. The API worker
   orchestrates its own loop. CLI optimize (cli/commands/optimize.py:50–102)
   validates the spec, resolves the adapter, gates capabilities and calls the grid.
2. Grid search builds configurations under a budget. SingleRunExecutor
   (engine/runner/run_executor.py:402–440) applies effective concurrency and
   output limits to a workload copy. CLI optimize and the API set isolation
   false. Linux still uses asyncio. Isolated execution starts a child, while
   nonisolated Windows has a separate thread pool fallback.
3. ArrivalSchedule generates constant or seeded Poisson offsets. For one active
   slot, the loop waits until due, queues a task and acquires a semaphore.
   Its sent timestamp precedes actual network I/O. The vLLM adapter posts chat
   JSON via urllib. The engine in a separate process admits requests, budgets
   running sequences and tokens per iteration, allocates KV blocks and streams
   deltas back. SLOKern does not schedule GPU kernels.
4. The async bridge reads one chunk per executor call. The loop timestamps
   chunks and writes RawRequestMeasurement JSONL including errors and warm-up.
   Metrics filter warm-up, derive TTFT, ITL, E2E and rates and check generator
   validity. The evaluator checks evidence and declared constraints. The ranker
   considers feasible finite scores and breaks ties by candidate ID.
5. With verification requested and budget available, the selected configuration
   gets a new ID and executor call (core/verification/protocol.py:61–90),
   new evidence and a drift comparison. Inspect the actual verification artifact
   before trusting a report. A search result alone cannot establish verification.
   Reporting, artifact storage, optional AI explanations and frontend rendering
   are outside the token loop.

## Evidence boundaries

- FakeServingAdapter, mocked tests, demo scripts and frontend fixtures are **DEMO DATA**.
  Ollama, Nebius and vLLM have network paths. Code presence proves no service
  availability. The CI compile/import stage and offline pytest job cannot establish
  GPU capacity. Static deployment has no inference backend.
- Main's docs/local-benchmark-protocol.md:119–134 Stage 4 declares p95 TTFT
  2500 ms, p95 ITL 30 ms and errors ≤5%, concurrency ≤2. The runnable example
  experiments/configs/local_vllm_qwen3_benchmark.json instead specifies TTFT
  p95 ≤3000 ms, ITL **p50** ≤40 ms, errors ≤5%, minimum 3. Neither certifies
  sustained capacity. Historical release and benchmark integrity reports use
  different software or workloads.
- On 2fb9855 only, docs/local-benchmark-protocol.md and
  experiments/configs/local_vllm_phase3.json freeze 600 requests at 3/s,
  512 input and 64 output tokens, p95 TTFT ≤120 ms, p95 E2E ≤1500 ms,
  errors ≤1%, ≥570 valid and ≥2.85 successful requests/s including drain.
  No ITL limit there. REPORT.md's earlier proposal is superseded for this
  campaign. There is no universal approved per-request goodput threshold.
  Its aiohttp client (scripts/local_vllm_benchmark.py:219–335) bypasses main's
  runner, checks usage and token IDs and records drain separately. The local
  scored archive contains mixed feasible and inconclusive evaluations. The
  separate capacity study uses other workloads and limits. Neither establishes
  a verified winner for these changes.

## Machine and version provenance

Read-only /etc/os-release, uname -r and /proc/driver/nvidia/{version,gpus/*/information}
identify Arch Linux 7.3.11-zen1-2-zen, GeForce RTX 5060 Laptop GPU, driver
620.85.02. Matching saved phase3/scored/round-1-01/server/gpu.csv under
artifacts/local-vllm reports 8151 MiB. This is historical total VRAM, not a
fresh query or available memory. The earlier REPORT.md kernel differs.
Local vllm-0.35.0.dist-info/METADATA:3, serve-help-v0.35.0.txt and installed
Python sources under venv/lib/python3.12/site-packages/vllm were read without
importing the engine. These ignored files are machine-local.
