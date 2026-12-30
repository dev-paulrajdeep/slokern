# SLOKern Capacity Optimization Report — Qwen3-1.7B BF16 on RTX 5060 Laptop

> **Claim Status:** **MEASURED** (primary results recomputed from immutable local `requests.jsonl` traces + NVML telemetry) · **TESTED** (harness/evaluator/contract verification) · **STATIC** (frozen protocol specs & future proposals).
> **Verdict:** **VERIFIED (`3×200 s` alternating confirmations passed)** — `TRITON_ATTN` + `--no-enforce-eager` + `--max-num-seqs 32` + `--long-prefill-token-threshold 172` delivers **2.7875× (+178.75%) SLO-passing goodput** (`4.2886 → 11.9544 req/s`, **765.08 output tok/s**, **6,885.72 total tok/s**) within **+0.48% (+31.0 MiB) peak VRAM** and **0 errors / 0 preemptions / 0 grouped requests** across **9,780 confirmed requests**.

**Artifacts & Reproducible Exports:**
- Charts: [metric_dashboard.svg](metric_dashboard.svg) · [latency_vs_rate.svg](latency_vs_rate.svg) · [optimization_waterfall.svg](optimization_waterfall.svg) · [step_histogram.svg](step_histogram.svg)
- Reproducible CSVs (via `scripts/capacity_summary.py`): [goodput-v3-summary.csv](goodput-v3-summary.csv) (`69` scored windows) · [goodput-v3-confirm-summary.csv](goodput-v3-confirm-summary.csv) (`11` scored windows)
- Chart generator (stdlib only): [`scripts/generate_results_charts.py`](../../scripts/generate_results_charts.py)
- Frozen protocol: [`experiments/protocols/qwen3-capacity-v2.json`](../../experiments/protocols/qwen3-capacity-v2.json)

---

## 1. Executive Visual Scorecard

![SLOKern Verified Performance Scorecard](metric_dashboard.svg)

### Hero Metric Table — **MEASURED** (`3×200 s` Alternating Confirmation Means)

Every value below is recomputed directly from immutable `requests.jsonl` and `host.jsonl` via `scripts/capacity_summary.py` (`rep1_base`, `rep2_base`, `rep3_base` = 2,580 requests vs. `rep1_best_r2`, `rep2_best`, `rep3_best` = 7,200 requests).

| Metric | Baseline (`4.30 req/s`) `[min, max]` | Best (`12.00 req/s`) `[min, max]` | Delta / Ratio | Notes |
|---|---:|---:|---:|---|
| **Achieved Goodput (req/s)** | `4.2886` `[4.2885, 4.2886]` | **`11.9544`** `[11.9540, 11.9550]` | **`2.7875×` (`+178.75%`)** | All SLOs pass; `0` errors |
| **Output Throughput (tok/s)** | `274.47` `[274.46, 274.47]` | **`765.08`** `[765.06, 765.12]` | **`2.7875×` (`+178.75%`)** | 64 forced output tok/req |
| **Input Throughput (tok/s)** | `2,195.74` `[2,195.70, 2,195.78]` | **`6,120.64`** `[6,120.45, 6,120.98]` | **`2.7875×` (`+178.75%`)** | 512 prompt tok/req |
| **Total Throughput (tok/s)** | `2,470.21` `[2,470.16, 2,470.26]` | **`6,885.72`** `[6,885.51, 6,886.11]` | **`2.7875×` (`+178.75%`)** | In + Out combined |
| **Memory Efficiency (out tok/s/GiB)** | `43.23` `[43.21, 43.27]` | **`119.94`** `[119.94, 119.95]` | **`2.7743×` (`+177.43%`)** | Normalized by peak VRAM |
| **Output Tokens / Joule\*** | `2.8589` `[2.8348, 2.8750]` | **`7.7325`** `[7.7219, 7.7466]` | **`2.7047×` (`+170.47%`)** | \*`SW_POWER_CAP` ~100 W |
| **Total Tokens / Joule\*** | `25.73` `[25.51, 25.88]` | **`69.59`** `[69.50, 69.72]` | **`2.7047×` (`+170.47%`)** | \*`SW_POWER_CAP` ~100 W |
| **Energy / Request (J/req)\*** | `22.39` `[22.26, 22.58]` | **`8.28`** `[8.26, 8.29]` | **`0.3697×` (`−63.03%`)** | \*Lower is better |
| **ITL p99 (ms)** | `55.88` `[55.80, 55.98]` | **`25.34`** `[25.05, 25.50]` | **`0.4535×` (`−54.65%`)** | Eliminates prefill stalls |
| **ITL max (ms)** | `59.03` `[58.91, 59.12]` | **`27.77`** `[27.37, 27.98]` | **`0.4704×` (`−52.96%`)** | `0.00%` steps `≥28 ms` |
| **Running Concurrency (p95 reqs)** | `4.0` `[4.0, 4.0]` | **`17.0`** `[17.0, 17.0]` | **`4.2500×` (`+325.00%`)** | `0` waiting, `0` preemptions |
| **KV Cache Usage (p95)** | `10.50%` `[10.50%, 10.50%]` | `45.57%` `[44.95%, 45.87%]` | `4.3414×` | Headroom remains >54% |
| **Peak VRAM (MiB)** | `6,500.7` `[6,495.7, 6,504.7]` | `6,531.7` `[6,531.7, 6,531.7]` | **`+0.48%` (`+31.0 MiB`)** | Virtually unchanged |
| **Avg GPU Power (W)** | `96.01` `[95.47, 96.82]` | `98.94` `[98.77, 99.08]` | `+3.06%` | `SW_POWER_CAP` 21%→99% |
| **Peak Temp (°C)** | `75.7` `[75, 77]` | `74.3` `[72, 76]` | `−1.3 °C` | Slightly cooler at 2.79× |
| **Errors / Grouped / Preemptions** | `0 / 0 / 0` | `0 / 0 / 0` | Clean | All streams 1-tok-per-chunk |
| **Client Dispatch Lag (p95 / max ms)** | `1.55 / 2.26` | `1.82 / 2.45` | Well below `10 ms` gate | `gen1/gen2 GC = 0` (`9f8c5bc`) |

### Honest Tradeoffs at `2.79×` Load vs. Matched-Load (`4.30 req/s`) — **MEASURED**

Pushing a laptop GPU to `2.79×` higher request rate naturally fills the batch and trades average step time for throughput and tail smoothness. Both views are reported side by side:

| Metric | Baseline `4.30 req/s` (`200 s × 3`) | Best at **Matched `4.30 req/s`** (`best_curve/trial1`, `40 s`) | Best at **`12.00 req/s`** (`200 s × 3`) | SLO Limit |
|---|---:|---:|---:|---:|
| **TTFT p50 (ms)** | `77.22` | `83.08` (`+5.86 ms`) | `97.35` (`+20.14 ms`) | — |
| **TTFT p95 (ms)** | `82.34` | `88.43` (`+6.08 ms`) | `108.14` (`+25.80 ms`, **margin `≥8.0 ms`**) | `≤ 120 ms` |
| **E2E p50 (ms)** | `923.38` | `851.26` (**`−72.12 ms`**) | `1,398.63` (`+475.25 ms`) | — |
| **E2E p95 (ms)** | `928.97` | **`856.66`** (**`−72.31 ms`**) | `1,420.40` (`+491.43 ms`, **margin `≥64.5 ms`**) | `≤ 1,500 ms` |
| **ITL mean (ms)** | `13.42` | **`12.17`** (**`−1.25 ms`**) | `20.61` (`+7.18 ms`) | — |
| **ITL p50 (ms)** | `11.36` | **`10.89`** (**`−0.47 ms`**) | `22.89` (`+11.53 ms`) | — |
| **ITL p95 (ms)** | `14.03` | `20.95` (`+6.91 ms`, chunking overhead) | `24.66` (`+10.63 ms`) | — |
| **ITL p99 (ms)** | `55.88` | **`21.76`** (**`−61.07%`**) | **`25.34`** (**`−54.65%`**) | — |
| **ITL max (ms)** | `59.03` | **`26.02`** (**`−55.92%`**) | **`27.77`** (**`−52.96%`**) | — |

> **Caveat:** `best_curve/trial1` is a `40 s` screen window (`172` requests), not a `200 s` confirmation (`860` requests). It proves lower E2E p95 (`−72.3 ms`), lower ITL mean (`−9.3%`), and much lower ITL p99/max (`−61.1%` / `−55.9%`) at matched load while paying ~`+6.1 ms` TTFT p95 for 3-chunk prefill splitting.

---

## 2. Latency vs. Offered Load

![Latency vs Offered Load](latency_vs_rate.svg)

Baseline (`--enforce-eager --max-num-seqs 4`, auto-selected FlashAttention-2) holds steady through `4.30 req/s` (`TTFT p95 = 82.3 ms`, `E2E p95 = 929 ms`), then **falls off a vertical cliff at `4.35 req/s`**: in the `200 s` check (`base03/confirm87`), queueing explodes `TTFT p95` to `153.1 ms` (`INFEASIBLE`). At `4.40 req/s` (`40 s`), TTFT hits `442.8 ms`; at `4.50 req/s`, TTFT reaches `1,229.5 ms` and E2E reaches `2,060.5 ms`.

The optimized configuration (`TRITON_ATTN` + `--no-enforce-eager` + `--max-num-seqs 32` + `--long-prefill-token-threshold 172`) scales smoothly across the entire `3.0–12.3 req/s` range with **zero queueing (`num_requests_waiting = 0`)**:
- All 3 alternating `200 s` confirmations at `12.00 req/s` pass cleanly (`TTFT p95 = 101.28–111.97 ms`, `E2E p95 = 1,403.93–1,435.49 ms`).
- The `40 s` boundary screen passes up to `12.30 req/s` (`best_boundary/trial2`: `TTFT p95 = 114.81 ms`, `E2E p95 = 1,489.87 ms`) and cleanly fails `E2E` at `12.40 req/s` (`best_boundary/trial3`: `E2E p95 = 1,517.44 ms`, `grouped_requests = 18`).

---

## 3. Complete `3×200 s` Alternating Confirmation Results — **MEASURED**

Alternating order `base → best → base → best → base → best` eliminates monotonic drift and thermal bias. `rep1_best` was aborted before `trial0` during cooldown and replaced cleanly by `rep1_best_r2` (see Section 6).

| Run | Commit | Start °C | Peak °C | Avg SM MHz | SW Cap % | Offered / Achieved (req/s) | TTFT p95 (ms) | TTFT Margin (ms) | E2E p95 (ms) | E2E Margin (ms) | ITL p99 / max (ms) | Out tok/s | J/req\* | Lag p95 / max (ms) | `gen1/gen2` GC | Verdict |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| `rep1_base/trial0` | `aa2b79b` | `59` | `75` | `2,765` | `23.1%` | `4.30 / 4.2885` | `82.43` | `+37.57` | `928.84` | `+571.16` | `55.85 / 59.04` | `274.47` | `22.26` | `1.50 / 2.22` | N/A† | `FEASIBLE` |
| `rep1_best_r2/trial0` | `9f8c5bc` | `42` | `72` | `2,530` | `99.1%` | `12.00 / 11.9550` | `101.28` | `+18.72` | `1,403.93` | `+96.07` | `25.05 / 27.94` | `765.12` | `8.26` | `1.90 / 2.38` | `0 / 0` | `FEASIBLE` |
| `rep2_base/trial0` | `9f8c5bc` | `47` | `75` | `2,764` | `20.1%` | `4.30 / 4.2885` | `82.25` | `+37.75` | `928.68` | `+571.32` | `55.80 / 59.12` | `274.46` | `22.32` | `1.63 / 2.29` | `0 / 0` | `FEASIBLE` |
| `rep2_best/trial0` | `9f8c5bc` | `53` | `75` | `2,513` | `99.6%` | `12.00 / 11.9540` | `111.18` | `+8.82` | `1,421.76` | `+78.24` | `25.47 / 27.98` | `765.06` | `8.29` | `1.71 / 2.54` | `0 / 0` | `FEASIBLE` |
| `rep3_base/trial0` | `9f8c5bc` | `56` | `77` | `2,764` | `21.1%` | `4.30 / 4.2886` | `82.35` | `+37.65` | `929.39` | `+570.61` | `55.98 / 58.91` | `274.47` | `22.58` | `1.53 / 2.28` | `0 / 0` | `FEASIBLE` |
| `rep3_best/trial0` | `9f8c5bc` | `54` | `76` | `2,505` | `99.6%` | `12.00 / 11.9541` | `111.97` | **`+8.03`** | `1,435.49` | **`+64.51`** | `25.50 / 27.37` | `765.06` | `8.28` | `1.85 / 2.42` | `0 / 0` | `FEASIBLE` |

- **Mean ± spread check:** Between-repeat `achieved_rps` spread on Best is `0.0010 req/s` (`11.9540–11.9550`), versus an improvement of `+7.6658 req/s` — a **>7,600× signal-to-spread ratio**.
- **Thermal-soak step explanation:** `rep1_best_r2` started cold (`42 °C` chassis after cooldown), boosting average SM clocks to `2,530.3 MHz` (`[0–50 s]: 2,542.5 MHz`, `[50–150 s]: 2,528.7 MHz`, `[150–200 s]: 2,517.0 MHz`). `rep2_best` (`53 °C` start; `2,526.9 → 2,508.9 → 2,502.1 MHz`) and `rep3_best` (`54 °C` start; `2,507.1 → 2,505.4 → 2,499.3 MHz`) settled right around **`sm ≈ 2,500–2,505 MHz`** in the final `150–200 s` window, bringing `TTFT p95` to `111.18–111.97 ms` (tightest margin **`8.03 ms`**) and `E2E p95` to `1,421.76–1,435.49 ms` (tightest margin **`64.51 ms`**). Even fully heat-soaked, every repeat passes with zero errors.
- **†Commit note:** `rep1_base` ran on `aa2b79b` prior to `gc.json` delta capture in `9f8c5bc`; no serving-path code changed between `aa2b79b` and `9f8c5bc`.

---

## 4. Single-Factor Optimization Progression & Ablations — **MEASURED**

![Optimization Waterfall and Ablations](optimization_waterfall.svg)

Every arm below kept the exact same model, revision, `max_model_len=1024`, `gpu_memory_utilization=0.80`, `dtype=bfloat16`, `--disable-prefix-caching`, and workload (`qwen3-capacity-v2`). Only the stated flag(s) changed. All screen windows are `40 s` unless marked `200 s`.

| Arm (`goodput-v3/`) | Change vs. Prior / Parent | Max Passing Rate (req/s) | Next Tested Fail (req/s) & Reason | TTFT p95 / E2E p95 @ Max Pass (ms) | ITL p99 / max @ Max Pass (ms) | Peak MiB | Outcome |
|---|---|---:|---|---:|---:|---:|---|
| `base03` (`confirm86`) | Baseline (`eager`, `seqs=4`, `batch=1024`, FA2) | **`4.30`** (`200 s`) | `4.35` (`200 s`): TTFT `153.1` | `83.8 / 936.9` | `57.2 / 59.2` | `6,496.4` | Baseline |
| `opt_seqs8_hi` | `max_num_seqs=8` | `6.50` | `7.00`: TTFT `651.6`, E2E `1,725.2` | `86.6 / 1,165.3` | `59.3 / 70.6` | `6,496.4` | **KEEP** (`+51%`) |
| `opt_noeager` | `seqs=4`, `--no-enforce-eager` | `<4.50` | `4.50`: TTFT `597.0` | — | — | `6,268.4` | Concurrency-bound |
| `opt_seqs16` | `max_num_seqs=16` (`eager`) | `8.00` | `9.00`: E2E `1,524.0` | `89.8 / 1,348.2` | `61.1 / 62.7` | `6,524.4` | **KEEP** (`+86%`) |
| `opt_seqs16_noeager` | `seqs=16` + `--no-enforce-eager` (CUDA graphs) | `9.00` | `10.00`: TTFT `950.9`, E2E `2,478.4` | `90.7 / 1,456.8` | `61.6 / 62.8` | `6,256.4` | **KEEP** (`+109%`) |
| `opt_seqs32` | `seqs=32`, `--no-enforce-eager` (FA2) | `9.00` | `10.00`: E2E `1,809.8` | `90.6 / 1,455.5` | `61.7 / 63.0` | `6,248.4` | **KEEP** (lifts cap) |
| `opt_batch2048` | `seqs=32`, `max_num_batched_tokens=2048` | `9.00` | `10.00`: E2E `1,808.0` | `90.4 / 1,454.4` | `61.4 / 63.0` | `6,252.4` | **NEUTRAL** (reject) |
| `opt_qknorm` | `seqs=32`, `enable_qk_norm_rope_fusion=true` | `9.00` | `10.00`: E2E `1,809.7` | `90.2 / 1,456.3` | `61.6 / 63.0` | `6,250.4` | **NEUTRAL** (reject) |
| `opt_triton` | `seqs=32`, `--attention-backend TRITON_ATTN` | `9.00` | `10.00`: E2E `1,530.0` (vs FA2 `1,810`) | `85.7 / 1,357.4` | `57.4 / 58.7` | `6,246.4` | **KEEP** (`−98 ms` E2E) |
| `opt_triton_nochunk` | `TRITON_ATTN` + `--disable-chunked-prefill` | `9.50` | `10.00`: E2E `1,530.0` | `88.0 / 1,463.9` | `58.8 / 60.1` | `6,526.4` | Reference (no chunk) |
| `opt_b12x` | `seqs=32`, `--attention-backend B12X` | `<9.50` | `9.50`: E2E `1,580.0` | — | — | `6,256.4` | **REJECT** (2 chunks¹) |
| `opt_flex` | `seqs=32`, `--attention-backend FLEX_ATTENTION` | `<9.50` | `9.50`: TTFT `126.6`, E2E `2,984.3` | — | — | `6,248.4` | **REJECT** (slow) |
| `opt_triton_lptt256` | `TRITON_ATTN` + `lptt=256` (2 chunks) | `10.00` | — | `98.1 / 1,498.9` | `36.0 / 58.8` | `6,526.4` | **KEEP** (`+133%`) |
| `opt_triton_lptt192` | `TRITON_ATTN` + `lptt=192` | `10.20` | `10.50`: E2E `1,534.5` | `109.8 / 1,480.2` | `29.4 / 48.1` | `6,532.4` | Near cliff |
| `opt_triton_lptt128` | `TRITON_ATTN` + `lptt=128` (4 chunks) | `9.50` | `10.00`: TTFT `131.3` | `118.6 / 1,372.1` | `24.1 / 35.5` | `6,530.4` | **REJECT** (TTFT hurt) |
| **`opt_best_lptt172` + `hi`** | **`TRITON_ATTN` + `lptt=172` (3 chunks)** | **`12.00`** (`12.30` 40 s) | `12.40`: E2E `1,517.4` | `113.7 / 1,443.8` | `26.0 / 55.7`² | `6,532.4` | **WINNER (`2.79×`)** |
| `opt_best_cg512` | Winner + `--max-cudagraph-capture-size 512` | `12.00` | `12.50`: E2E `1,524.9` | `113.2 / 1,445.1` | `25.6 / 39.7` | `6,254.4`³ | **NEUTRAL** (reject) |
| `opt_best_noasync` | Winner + `--no-async-scheduling` | `<12.00` | `12.00`: E2E `1,642.9` | — | — | `6,252.4` | **REJECT** (async req.) |

**Technical Corrections Grounded in Raw Logs:**
1. **`opt_b12x` 2-chunk-per-arrival verification:** Recomputing engine-step intervals from `requests.jsonl` (clustering timestamps within `4 ms`) shows `opt_b12x` emitted **`757` steps `≥28 ms` across `380` arrivals at `9.5 req/s` (`1.99×`)** and **`796` steps `≥28 ms` across `400` arrivals at `10.0 req/s` (`1.99×`)** — matching `opt_triton_lptt256` (`758` steps `≥28 ms` / `380` arrivals = `1.99×`), not unchunked `opt_triton_nochunk` (`379` / `380` = `1.00×`). B12X still lost on step duration (`34–40 ms` chunk cluster vs. `30–36 ms` on Triton) and KV cache (`17,920` vs. `18,432–20,992` tokens).
2. **`opt_best_cg512` cold-compile activation difference:** `server.log` proves `opt_best_cg512` incurred a **cold `torch.compile` (`6.64 s`)** and kept `0.57 GiB` transient activations (`16,896` KV tokens, `0.27 GiB` CUDA graphs, `peak_mib = 6,254.4`), whereas `opt_best_lptt172` hit the compile cache (`0.22 s`) and kept `0.31 GiB` transient activations (`20,992` KV tokens, `0.10 GiB` graphs, `peak_mib = 6,532.4`). (`opt_triton` also cold-compiled in `6.32 s` with `0.57 GiB` transient activations and `18,432` KV tokens, confirming that the extra `0.26 GiB` transient footprint accompanies cold compilation.) Its `12.0 req/s` latency matched the winner (`1,445.1` vs. `1,443.8 ms`), so raising capture size gave zero throughput benefit while reducing KV headroom.
3. **`opt_best_lptt172_hi/trial2` (`²`)**: `itl_max = 55.67 ms` coincided with a client lag spike (`lag_max = 33.45 ms`) prior to the `9f8c5bc` GC-free streaming fix. With `9f8c5bc`, `rep1_best_r2..rep3_best` achieved `lag_max = 2.38–2.54 ms` and `itl_max = 27.37–27.98 ms`.

---

## 5. Bottleneck Diagnosis: The `M≈192` Step-Time Cliff — **MEASURED**

![2 ms Engine-Step Interval Distributions](step_histogram.svg)

Recomputing 2 ms inter-token interval histograms directly from raw `requests.jsonl` exposes why `lptt=172` delivered the single largest jump in the entire campaign (`10.20 → 12.00 req/s`, **`+1.80 req/s` verified**):

| Config (Raw `requests.jsonl`) | ITL Samples (`n`) | Engine Steps `≥28 ms` / Total | ITL `≥28 ms` Share | Dominant Clusters | E2E p95 (ms) | TTFT p95 (ms) |
|---|---:|---:|---:|---|---:|---:|
| `lptt=0` · nochunk @ `9.5 rps` | `23,940` | `379 / 1,895` (`20.0%`) | `20.18%` | `10–14 ms` (`78.7%`) + **`54–62 ms` (`20.2%`)** | `1,463.9` | `88.0` |
| `lptt=256` @ `9.5 rps` | `23,940` | `758 / 1,986` (`38.2%`) | `37.39%` | `10–14 ms` (`60.6%`) + **`30–36 ms` (`37.1%`)** | `1,391.7` | `97.0` |
| `lptt=192` @ `10.2 rps` | `25,704` | **`333 / 1,914` (`17.4%`)** | **`17.95%`** | `10–14 ms` (`34.8%`) + **`26–30 ms` (`42.8%`)** | `1,480.2` | `109.8` |
| **`lptt=172` @ `10.2 rps` (WINNER)** | `25,704` | **`0 / 2,296` (`0.0%`)** | **`0.00%`** | `10–14 ms` (`47.1%`) + **`20–24 ms` (`50.4%`)** | **`1,223.9` (`−256.4 ms`)** | **`96.9` (`−13.0 ms`)** |
| **`lptt=172` @ `12.0 rps` (`rep2_best`, `200 s`)** | `151,200` | **`0 / 9,699` (`0.0%`)** | **`0.00%`** | `10–14 ms` (`25.2%`) + **`20–26 ms` (`73.7%`)** | `1,421.8` | `111.2` |
| `lptt=128` @ `10.0 rps` (4 chunks) | `25,200` | `0 / 1,977` (`0.0%`) | `0.02%` | `10–14 ms` (`17.9%`) + `20–24 ms` (`78.8%`) | `1,457.8` | **`131.3` (FAIL)** |

**Empirical Interpretation:** Each `512`-token prompt split with `lptt=172` yields `ceil(512 / 172) = 3` prefill chunks (`≤172` tokens each). At confirmed `12.0 req/s` (`rep1..3_best`, `p95 = max = 17` concurrent running requests), total scheduled tokens stay at **`≤189` tokens per step**, empirically sitting just below a sharp Triton step-time jump around **`M ≈ 192` tokens** (`lptt=192 + ~15 decode ≈ 207 > 192`). *(Note: `40 s` boundary screens at `12.2–12.4 req/s` briefly reached `18` concurrent requests.)* Reducing `lptt` further to `128` forces a 4th chunk (`ceil(512 / 128) = 4`), eliminating prefill stalls but inflating TTFT p95 to `131.3 ms` (`INFEASIBLE`). `lptt=172` sits at the exact sweet spot for `512`-token prompts on this GPU/backend combination. *(Internal Triton tile dispatch is inferred from step clustering; no GPU kernel profiler trace was captured.)*

---

## 6. Failed, Aborted & Inconclusive Run Log + Root-Cause Fixes

| Artifact Path | Commit | Observation | Root Cause & Verified Fix |
|---|---|---|---|
| `goodput-v2/base01` | — | Empty directory, no `launch.json` | Aborted pre-launch prior to harness hardening (`f6365c2`). |
| `goodput-v2/base02` | `22a9a30` | Server started & shut down cleanly (`35→38 °C`), no trials | Early harness bring-up before `base03` readback/monitoring fixes. |
| `goodput-v2/base03` | `22a9a30` | `KeyboardInterrupt("terminated")` during server init | Interrupted startup; no scored trials. |
| `goodput-v3/base01` | `f6365c2` | `KeyboardInterrupt("terminated")` during server init | Interrupted startup; `1da1009` refined `SW_POWER_CAP` vs. `0xe8` throttle abort mask. |
| `goodput-v3/base02` | `1da1009` | Completed `warm` + `warm-s60-0` (`52 °C`), shut down (`45 °C`) | `pmon` cooling gap disrupted start gate; fixed in `aa2b79b` by direct NVML boundary snapshots. |
| `goodput-v3-confirm/rep1_best` | `aa2b79b` | `46` warmup dirs (`warm` + `45` `warm-trial0-0..88`; peak `66 °C`), zero scored trials | Warmup probe kept chassis above `58.25 + 2.0 °C` gate; fixed in `9f8c5bc` (cool-chassis thermal gate) and rerun cleanly as `rep1_best_r2`. |
| `goodput-v3/best_boundary/trial4` | `aa2b79b` | `FEASIBLE` @ `12.0 rps` (`200 s`), **but `lag_max = 24.46 ms`, `itl_max = 102.18 ms`** | Client Gen-2 GC pauses under retained task list; fixed in `9f8c5bc` via eager task reaping + streaming GC-free window (`gen1/gen2 GC = 0`, `lag_max ≤ 2.54 ms`). |
| `goodput-v3/opt_best_lptt172_hi/trial2` | `aa2b79b` | `FEASIBLE` @ `12.0 rps` (`40 s`), `lag_max = 33.45 ms`, `itl_max = 55.67 ms` | Same pre-`9f8c5bc` client GC pause window; excluded from confirmation metrics. |
| Harness audit (`f258dcd`) | `f258dcd` | Post-run guard tightening (**TESTED**, no new GPU runs) | Pre-`mkdir` global budget check, `attention_backend`/`lptt` readback verification, idle-watts settle, strict JSON (`allow_nan=False`), persistent EngineCore CPU PID filter. |

---

## 7. Methodology, Integrity & Caveats

- **Global GPU Time Accounting (Budget: `180.0 min`):**
  - Sum of active trial durations (`max(end) − start`, incl. warmups): **`98.68 min`** (`goodput-v2`: `0.00 min`, `goodput-v3`: `70.47 min`, `goodput-v3-confirm`: `28.21 min`).
  - Sum of per-arm `post.t − pre.t`: **`138.86 min`** (`v2`: `2.44 min`, `v3`: `101.97 min`, `confirm`: `34.45 min`).
  - Sum of suite wall-clock spans (`min(pre.t)..max(post.t)`): **`167.17 min`** (`v2`: `2.93 min`, `v3`: `112.89 min`, `confirm`: `51.35 min`; harness global budget tracking reported `167.36 / 180 min`, leaving `12.64 min` wall margin). **No additional GPU workloads were run in Round 2.**
- **Power-Cap Caveat (`SW_POWER_CAP`):** The laptop GPU spent **`99.4%`** of Best confirmation samples in `SW_POWER_CAP` (`~98.9 W` mean, `~99.5 W` p95) versus **`21.4%`** for Baseline (`~96.0 W` mean). Therefore `2.70×` tok/J and `−63.0%` J/req measure **batch-efficiency gains under a ~100 W power cap** using NVML board-power sampling, *not* uncapped desktop/datacenter GPU energy scaling.
- **Thermal-Soak Caveat:** `rep1_best_r2` started at `42 °C` (`sm ≈ 2,530 MHz`), while `rep2_best` (`53 °C`) and `rep3_best` (`54 °C`) converged to `sm ≈ 2,505 MHz`. Real sustained steady-state TTFT p95 margin on `rep3_best` is **`8.03 ms`** (not `18.72 ms`).
- **Drain Dilution (40 s vs. 200 s):** Achieved rate is `good_requests / max(offer_window, drain_end)`. A `~0.77 s` drain dilutes `40 s` screens more (`11.78 req/s` at `12.0` offered) than `200 s` confirmations (`11.95 req/s` at `12.0` offered). Always compare like-for-like window lengths.
- **Client Commit Mix:** `rep1_base` ran on `aa2b79b` (`gc.json` not yet written), whereas `rep1_best_r2`, `rep2_base`, `rep2_best`, `rep3_base`, `rep3_best`, and `best_curve` ran on `9f8c5bc`. No vLLM serving flags or scoring logic differed.
- **Unique Prompts (No Prefix Caching):** All runs used `--disable-prefix-caching` and unique prompts (`first 600 in order, cycle after 600, last 16 reserved for warmup`). Workloads with shared system prompts would behave differently and require a separate study.
- **No Global Optimality Claim:** Results hold strictly for **`Qwen3-1.7B BF16`**, **`512 in / 64 out`**, **`RTX 5060 Laptop 8 GB`**, **`vLLM 0.35.0`**, and the declared legal search space.
- **Future Separate Experiment (Track B — NOT mixed into BF16):** FP8 / INT4 / AWQ / GPTQ quantization could increase throughput further, but must be evaluated as a **separate track with output-quality checks** (never compared directly as equivalent to lossless BF16).

---

## 8. Environment, Versions & Exact Reproducibility

### Hardware & Software Stack — **MEASURED**
- **GPU:** NVIDIA GeForce RTX 5060 Laptop GPU (`8,151 MiB` total, driver `620.85.02`, AC connected, `performance` profile; `Xorg` holding `~4.5 MiB`).
- **Model:** `Qwen/Qwen3-1.7B`, revision `70d244cc86ccca08cf5af4e1e306ecf908b1ad5e`, `torch.bfloat16`, `--served-model-name slokern-qwen3-1.7b`.
- **Runtime:** `vLLM 0.35.0` (V1 engine), `PyTorch 2.14.0+cu132`, `CUDA 13.2`, `Triton 3.8.0`, `Transformers 5.25.1`, `Python 3.12.12`.
- **Workload (`qwen3-capacity-v2`):** `512` prompt tokens, `64` forced output tokens (`ignore_eos=true`, `min_tokens=64`, `temperature=0`, `enable_thinking=false`), constant open loop, `seed=42`, `prompt_sha256=8fa976d8b418ae4e7c8af8a2abcd768b2f21e6c1a556a5a44ea453612e42b98d`, `deadline_s=10`, `max_dispatch_p95_ms=10`.
- **SLOs:** `p95 TTFT ≤ 120 ms`, `p95 E2E ≤ 1,500 ms`, `error_fraction ≤ 0.01`, `sweep_delivery_fraction ≥ 0.95`.

### Key Commit History (`perf/max-goodput`)
- `22a9a30` — Freeze `qwen3-capacity-v2` protocol, guarded client, effective settings readback.
- `f6365c2` — Harden Phase 1 harness, readback, thermal/budget guards.
- `1da1009` — Log `SW_POWER_CAP` while aborting on thermal/HW throttling (`0xe8`).
- `aa2b79b` — Direct NVML trial-boundary snapshots (eliminated `pmon` cooling gap).
- `9f8c5bc` — Global 3h budget, streaming GC-free window, cool-chassis thermal gate, enriched summary.
- `f258dcd` — Pre-`mkdir` budget check, backend/`lptt` readback, idle watts settle, strict JSON, persistent CPU PID filter.

### Exact Reproducible Commands (No GPU Needed)

```bash
# Recompute immutable CSV summaries directly from raw JSONL + host telemetry
# (Python csv.DictWriter emits RFC-4180 CRLF line endings; git diff --check flags \r on CSVs)
PYTHONPATH=src ../local-vllm/venv/bin/python scripts/capacity_summary.py ../goodput-v3 \
  > docs/results/goodput-v3-summary.csv
PYTHONPATH=src ../local-vllm/venv/bin/python scripts/capacity_summary.py ../goodput-v3-confirm \
  > docs/results/goodput-v3-confirm-summary.csv

# Regenerate all 4 SVG charts (stdlib only)
python3 scripts/generate_results_charts.py

# Validate XML well-formedness & scan for secrets
python3 scripts/scan_secrets.py
```

Raw artifact roots (kept outside git):
- `../goodput-v2/` (aborted pre-harness baseline bring-up)
- `../goodput-v3/` (baseline sweep + all single-factor optimizations + boundary sweep)
- `../goodput-v3-confirm/` (`rep1_base`, `rep1_best`, `rep1_best_r2`, `rep2_base`, `rep2_best`, `rep3_base`, `rep3_best`, `best_curve`)

---

## 9. Shareable Summary (LinkedIn-Ready · Measured Numbers Only)

> **2.79× LLM goodput on a single 8 GB laptop GPU — no quantization, zero errors, verified 3×200 s.**
>
> Using **SLOKern** on **Qwen3-1.7B (BF16)** served by **vLLM 0.35.0** on an **RTX 5060 Laptop (8 GB)** (`512 in / 64 out`, constant open loop, thinking off, unique prompts, seed `42`), under strict SLOs (**p95 TTFT ≤ 120 ms, p95 E2E ≤ 1,500 ms, errors ≤ 1%**):
>
> - **SLO-passing goodput:** `4.29 → 11.95 req/s` (**2.79× / +178.8%**)
> - **Output / total throughput:** **`765 tok/s`** out · **`6,886 tok/s`** total
> - **Memory efficiency:** `43.2 → 119.9 out tok/s/GiB` (**2.77×**) at only **`+31 MiB (+0.48%)`** peak VRAM
> - **Tail smoothness:** ITL p99 **`−54.7%`** (`55.9 → 25.3 ms`), ITL max **`−53.0%`** (`59.0 → 27.8 ms`)
> - **Power-cap efficiency (~100 W cap):** `2.86 → 7.73 out tok/J` (**2.70×**), **`−63.0%`** J/req
> - **Matched load (`4.30 req/s`, 40 s screen):** E2E p95 **`−72.3 ms`**, ITL p99 **`−61.1%`**, ITL max **`−55.9%`**
>
> The biggest breakthrough came from reading raw 2 ms token-interval histograms: splitting 512-token prompts with `--long-prefill-token-threshold 172` (plus `TRITON_ATTN`, CUDA graphs, `max_num_seqs=32`) kept every step under an empirical `M≈192` cliff, driving `≥28 ms` prefill stalls from `18.0%` down to **`0.00%`** (`151,200` intervals at `12.0 req/s × 200 s`).
>
> Confirmed with `3×` alternating `200 s` runs (`9,780` requests, `0` errors, `0` preemptions, `0` grouped chunks, `gen1/gen2 GC = 0`). At `2.79×` load, TTFT p95 rises `82.3 → 108.1 ms` and E2E p95 rises `929 → 1,420 ms` — both cleanly inside SLO (`8.0 ms` and `64.5 ms` tightest heat-soaked margins).
>
> *Do not guess the optimal configuration. Measure it, then verify it.*
