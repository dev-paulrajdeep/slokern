# Decision order

Use the smallest experiments that isolate one bottleneck. All gains are
hypotheses. No automatic promotion, config rewrite or policy change.

1. **F3, highest direct goodput hypothesis, medium risk.** Add an offline,
   loopback-only launch option for the separate BF16 laptop workload. Compare
   eight running sequences with four, keeping the step budget 1024. Two
   512-token prompts fit only without simultaneous decode demand. Keep native
   chunking. The existing 512/2048 grid confounds a comparison with 4/1024.
2. **F1, host stability hypothesis, lower risk.** On the async path generate
   slots lazily and bound outstanding tasks by declared concurrency. Keep original
   offsets, errors, lag, warm-up and rows. Do not apply to the Windows fallback.
3. **F4, overload-only goodput hypothesis, rejection risk.** Independently cap
   engine in-flight requests at eight (four running plus four waiting at baseline).
   Keep all failures. Do not build a second engine scheduler.
4. **F5–7, evidence before promotion.** Compare timely completions with drain
   outside existing metrics. Keep the hard evaluator, public schemas, baseline,
   results and thresholds unchanged. Skip new objectives, token definitions
   and automatic restart search, which need coordinated contract or policy work.

Defer F2 until profiling separates executor from storage costs. Avoid F8 changes,
CUDA graphs and larger allocations without repeatable headroom. Do not port
the benchmark branch or treat its uncommitted recovery scripts as main.
The [test plan](test-plan.md) separates client and engine experiments.
