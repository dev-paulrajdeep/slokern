# How long does a user wait for token one?

## LinkedIn draft

I tried four vLLM scheduler configurations on a laptop GPU. One passed a 42-second test and then took over nine seconds to deliver the first token at p95 in a longer run.

The model was Qwen3-1.7B. I sent 512 input tokens and requested 256 output tokens at 2.1 requests per second. Each server completed 304 requests during the matched comparison.

- vLLM scheduler defaults reached 89 ms p95 time to first token.
- The eight-sequence, 512-token batch setting reached 9,187 ms. My limit was 1,000 ms.

The throughput numbers looked much closer at 2.06 and 1.95 successful requests per second. The user waiting for the first word had a very different experience.

My takeaway is to rerun the configuration you select with fresh prompts and enough time for queueing to show up. On this machine, none of the four settings proved a throughput gain under the latency limits.

The attached study includes all three workloads, the client timing problems I encountered, and the limits of a single laptop run.

## Evidence notes

[Three-page paper](serving-study.pdf) · [40 trial summaries](measurements.csv)

The local raw archive lives under `artifacts/local-vllm/linkedin/`. The progress log, per-engine effective settings, prompt fixtures and request streams are retained there. Search used evenly spaced arrivals. The reported time to first token uses the first streamed token ID. Each request contributes its mean interval between first and last token to the p95 calculation. Two exploratory trials contained grouped token events. All primary verification streams had one token per group.

The measured runtime was 3,536.5 seconds including calibration, resumptions, matched checks and timing diagnostics. The first screen used 50 seconds, followed by 42-second screens after recovery. The default scheduler had 46-second search windows, and finalists had 35-second light and heavy windows. Verification used 145-second windows plus drain. Each workload used one held-out set of 16 repeated prompts. The score uses successes divided by elapsed seconds including drain. An inconclusive row disqualifies that point. A failed verification has no automatic fallback to a lower rate.

For a new run use a fresh evidence directory and isolate the host. The original runner uses hard-coded local output paths and a monotonic timestamp for same-boot recovery. The supplemental checks are archived under `share/` in the raw archive. The short timing diagnostic changed the client and lasted only 88 seconds. A controlled repeat should randomize order, prewarm every engine, collect cyclic garbage before each window, and rerun both arms with identical client settings. The comparison applies to this workload and hardware only.
