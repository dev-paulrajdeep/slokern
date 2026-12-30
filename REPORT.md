# Local vLLM benchmark report

## Question

At what offered rate does the fixed local Qwen3 BF16 baseline begin to queue or lose delivery, and how repeatable is its latency below that point?

## Setup and method

GPU readback reported NVIDIA GeForce RTX 5060 Laptop GPU, 8151 MiB, 620.85.02, 12.0 (name, total MiB, driver, compute capability). The host ran Arch Linux with kernel 7.3.9-zen1-1-zen and CPython 3.12.12. vLLM 0.35.0, PyTorch 2.14.0+cu132, CUDA 13.2. The model and tokenizer revision was 70d244cc86ccca08cf5af4e1e306ecf908b1ad5e. The engine reported 4 sequences and 1024 batched tokens, FlashAttention 2, and disabled FlashInfer sampling.

The client used seeded chat prompts, constant open-loop arrivals, and server usage to validate 512 prompt and 64 generated tokens per successful request. Warm-up traces are separate. Errors, timeouts, and usage mismatches count as failures. Achieved rate divides successful completions by the larger of the offered window and the elapsed time through the last completion. The knee required a repeated delivery, queue-growth, or p95 TTFT signal at that rate. Five scored runs used AC power and a 2 °C tolerance from the first run’s starting temperature.

## Results

The first confirmed knee was **4 requests/s**. The scored offer was **3 requests/s**.

| Run | Requests | Offered req/s | Achieved req/s | p95 TTFT ms | p95 E2E ms | Errors | Server tokens in/out | First GPU sample °C | Knee signals |
|---|---:|---:|---:|---:|---:|---:|---|---:|---|
| sweep-1 | 45 | 1.00 | 1.00 | 76.75 | 1000.48 | 0 | 512/64 | 44.50 | — |
| sweep-2 | 90 | 2.00 | 1.98 | 96.00 | 1207.51 | 0 | 512/64 | 53.50 | — |
| sweep-4 | 180 | 4.00 | 3.35 | 7749.77 | 8862.72 | 0 | 512/64 | 57.84 | achieved_below_95_percent, growing_queue, ttft_above_twice_lowest |
| sweep-4-confirm | 180 | 4.00 | 3.46 | 6183.14 | 7241.57 | 0 | 512/64 | 58.69 | achieved_below_95_percent, growing_queue, ttft_above_twice_lowest |
| sweep-8 | 360 | 8.00 | 2.41 | 28159.99 | 29252.30 | 178 | 512/64 | 54.50 | achieved_below_95_percent, growing_queue, ttft_above_twice_lowest |
| sweep-16 | 720 | 16.00 | 1.68 | 28422.03 | 29576.56 | 593 | 512/64 | 62.69 | achieved_below_95_percent, ttft_above_twice_lowest |

Any nominal sweep points above the confirmed knee were collected after scoring and did not determine the scored rate.
The higher-rate points show overload for this client/server pair. They include deadline failures and may include waiting for one of the client's 128 HTTP connections.

| Run | Requests | Offered req/s | Achieved req/s | p95 TTFT ms | p95 E2E ms | Errors | Server tokens in/out | First GPU sample °C |
|---|---:|---:|---:|---:|---:|---:|---|---:|
| baseline-1 | 600 | 3.00 | 2.99 | 95.84 | 1289.98 | 0 | 512/64 | 58.25 |
| baseline-2 | 600 | 3.00 | 2.99 | 96.58 | 1238.52 | 0 | 512/64 | 56.44 |
| baseline-3 | 600 | 3.00 | 2.99 | 97.57 | 1275.24 | 0 | 512/64 | 59.84 |
| baseline-4 | 600 | 3.00 | 2.99 | 97.14 | 1249.69 | 0 | 512/64 | 59.66 |
| baseline-5 | 600 | 3.00 | 2.99 | 96.03 | 1245.09 | 0 | 512/64 | 58.03 |

p95 TTFT had median 96.58 ms and range 95.84–97.57 ms across the five runs. The max–min spread was 1.73 ms.

The separate vLLM CLI cross-check completed 60 requests. It reported p95 TTFT 95.98 ms and achieved 2.85 requests/s. Its gamma-distributed intervals differ from the SLOKern client’s constant arrivals.

## Proposed SLOs

Each p95 latency limit is the worst baseline p95 plus its max–min spread, rounded up to a whole millisecond. The error ceiling is 1% or the worst observed baseline rate, whichever is higher. Require at least 95% of the offered rate and 95% valid requests. The throughput floor uses SLOKern's declared offer window; the achieved rates in the tables include drain. Approval is pending.

- p95 TTFT ≤ 100 ms
- p95 end-to-end latency ≤ 1342 ms
- Error rate ≤ 1.00%
- Achieved request rate ≥ 2.85 requests/s
- Valid request count ≥ 570

## Limitations

The load generator, telemetry sampler, desktop, and server share the laptop. Results apply to the fixed local workload and runtime. The campaign retained its first scored run after an inter-run cooldown overshot the target band. Separate warm-ups restored the band before scoring resumed. There is no ITL SLO. In the SSE traces, 3000/3000 successful requests had token-ID counts matching server usage, and 0 requests had events containing multiple token IDs. SSE timestamps are client arrivals. Phase 2 produced no candidate comparison or verified winner.

## Reproduce

From a clone containing the Phase 2 scripts, run bash scripts/local_vllm.sh phase2 from an AC-powered Linux host with NVIDIA GPU access. It installs the pinned environment and downloads the pinned model on first run. Generate this report with the workspace Python, PYTHONPATH=src, and arguments scripts/local_vllm_report.py RUN_DIR --output REPORT.md. The generator reads request JSONL, SSE logs, and telemetry. Check artifacts and logs for tokens, usernames, and private paths before publication.
