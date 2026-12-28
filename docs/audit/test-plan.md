# Deferred A/B protocol

**Not run.** Only after testing and local GPU use are authorized. These commands
assume Bash in the merged main worktree at artifacts/slo-overhaul on this laptop,
with the sibling local-vllm cache, Python 3.12 environment and local Git object
2fb9855 retained. No setup or download step. Stop on missing prerequisites.
Use a trusted isolated host, no other clients, no port forwarding. Keep logs
private. The developer endpoint exposes configuration. Shut the server down
after every arm. All proposed gains are hypotheses.

## First checks

In a project dev environment with pytest and Pydantic v2 installed, run

```bash
PYTHONPATH=src python -m pytest -q tests/unit/engine/{loadgen/test_bounded_dispatch,serving/test_local_profile}.py
PYTHONPATH=src python -m pytest -q -m 'not live'
```

Require zero failures, investigate skips. Fake adapter fixtures are **DEMO DATA**.
Use a fresh shell for the following procedure. Keep the same shell throughout.
Run one arm at a time. Start with client controls, then engine controls.

```bash
set -eu -o pipefail
umask 077
L="$(cd ../local-vllm && pwd)"
P="$L/venv/bin/python"
D="$(mktemp -d "$L/ab.XXXXXXXX")"
export PYTHONPATH="$PWD/src:$D"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 VLLM_SERVER_DEV_MODE=1
export CUDA_HOME="$L/venv/lib/python3.12/site-packages/nvidia/cu13"
export PATH="$L/venv/bin:$CUDA_HOME/bin:$PATH" VLLM_RPC_BASE_PATH="$L/ipc"
export TMPDIR="$L/tmp" XDG_CACHE_HOME="$L/cache" VLLM_CACHE_ROOT="$L/cache/vllm"
export FLASHINFER_WORKSPACE_BASE="$L/cache" TORCHINDUCTOR_CACHE_DIR="$L/cache/torchinductor"
export TRITON_CACHE_DIR="$L/cache/triton" CUDA_CACHE_PATH="$L/cache/cuda"
export SNAP="$L/cache/huggingface/hub/models--Qwen--Qwen3-1.7B/snapshots/70d244cc86ccca08cf5af4e1e306ecf908b1ad5e"
unset SLOKERN_BOUNDED_DISPATCH
git show 2fb9855:scripts/local_vllm_benchmark.py > "$D/client.py"
git show 2fb9855:experiments/configs/local_vllm_phase3.json > "$D/policy.json"
git rev-parse HEAD > "$D/commit.txt"
sha256sum "$D/client.py" "$D/policy.json" "$L/requirements-resolved.txt" > "$D/inputs.sha256"
date -u > "$D/start"
echo "$D"
```

Define the arm runner. The outer timeout bounds each server. Check idle port
8000 first. Abort on unexpected processes, thermal throttling, OOM, missing
readback, malformed evidence or any environment change.

```bash
arm() (
  set -eu
  id="$1"; kind="$2"; shift 2
  export OUT="$D/$id"
  mkdir "$OUT"
  if curl --noproxy '*' -sS --max-time 2 http://127.0.0.1:8000/health >/dev/null; then exit 1; fi
  nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv > "$OUT/gpu.csv"
  timeout -k 20s 900s "$P" -m slokern.engine.serving.local_profile --serve "$@" > "$OUT/server.log" 2>&1 &
  pid=$!
  trap 'kill "$pid" 2>/dev/null || true; wait "$pid" || true' EXIT
  for i in {1..180}; do
    kill -0 "$pid"
    if curl --noproxy '*' -fs --max-time 2 http://127.0.0.1:8000/health >/dev/null; then break; fi
    sleep 1
  done
  kill -0 "$pid"
  grep -q 'Using FlashAttention version 2' "$OUT/server.log"
  grep -q '1024 tokens\|max_num_batched_tokens=1024' "$OUT/server.log"
  "$P" - "$kind" "$@" <<'PY'
import asyncio, json, os, sys
from pathlib import Path
import aiohttp
import client as b
from slokern.contracts.metrics import MetricSet
from slokern.contracts.spec import SLOSpec
from slokern.core.evaluator.evaluate import evaluate_slo

out = Path(os.environ["OUT"])
async def run():
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=128)) as session:
        async with session.get(b.URL + "/server_info?config_format=json") as response:
            response.raise_for_status()
            info = await response.json()
        limits = (8 if "--eight-seqs" in sys.argv else 4, 1024)
        fp = b.scheduler_readback(info, limits)
        cfg = info["vllm_config"]
        sc, mc, cc = cfg["scheduler_config"], cfg["model_config"], cfg["cache_config"]
        cap = 8 if "--cap-inflight" in sys.argv else None
        if (sc["max_num_queued_reqs"] != cap or not sc["enable_chunked_prefill"]
            or mc["max_model_len"] != 1024 or "bfloat16" not in str(mc["dtype"])
            or cc["enable_prefix_caching"] or cc["gpu_memory_utilization"] != 0.8):
            raise RuntimeError("effective profile mismatch")
        fp.update(cap=cap, context=1024, chunked=True, revision=Path(os.environ["SNAP"]).name)
        b.dump(out / "observed.json", fp)
        if sys.argv[1] == "client":
            return
        policy = json.loads((out.parent / "policy.json").read_text())
        prompts = b.fixture(os.environ["SNAP"])
        b.dump(out / "prompts.json", prompts)
        warm = await b.bench(session, prompts[-16:], b.Run(out/"warm", 1, 8, True, out.parent.name+"-"+out.name+"-warm"),
                             fp, await b.thermal_gate(None))
        if warm["successful"] != 8:
            raise RuntimeError("warm-up failed")
        gpu = await b.scored_temperature(session, prompts[-16:], out, fp, out.name,
                                         policy["reference_gpu_temp_c"], await b.thermal_gate(None))
        trial = b.Run(out/"score", 3, 600, False, out.parent.name+"-"+out.name)
        result = await b.bench(session, prompts, trial, fp, gpu)
        rate = result["achieved_with_drain_rps"]
        metrics = MetricSet.model_validate(result["metrics"]).model_copy(
            update={"request_throughput_rps": rate, "achieved_load_rps": rate})
        slo = SLOSpec.model_validate(policy["slo"])
        verdict = evaluate_slo(metrics, slo)
        b.dump(out/"evaluation.json", verdict.model_dump(mode="json"))
        rows = [json.loads(s) for s in (trial.path/"requests.jsonl").read_text().splitlines()]
        if len(rows) != 600 or len({r["request_id"] for r in rows}) != 600:
            raise RuntimeError("incomplete trial")
        timely = sum(r["is_valid"] and r["http_status"] == 200 and not r["error_type"]
                     and r["first_token_at"] is not None
                     and r["first_token_at"] - r["scheduled_at"] <= .120
                     and r["completed_at"] - r["scheduled_at"] <= 1.500 for r in rows)
        b.dump(out/"diagnostic.json", {"timely_rps": timely / result["elapsed_with_drain_s"]})
        print(out.name, verdict.overall_verdict, "diagnostic timely req/s",
              timely / result["elapsed_with_drain_s"])
asyncio.run(run())
PY
  if [[ "$kind" == client ]]; then
    SLOKERN_BOUNDED_DISPATCH="$id" VLLM_BASE_URL=http://127.0.0.1:8000 \
      /usr/bin/time -v "$P" -m slokern.cli optimize experiments/configs/local_vllm_qwen3_benchmark.json \
      --adapter vllm --verify --output-dir "$OUT/client" > "$OUT/cli.log" 2>&1
  fi
)
```

## Matched comparisons

```bash
arm 0 client
arm 1 client
arm control engine
arm wide engine --eight-seqs
arm capped engine --cap-inflight
cmp "$D/control/prompts.json" "$D/wide/prompts.json"
cmp "$D/control/prompts.json" "$D/capped/prompts.json"
```

- Client pair uses identical example JSON, schedule and candidate sequence.
  Compare matching candidate IDs only, excluding verification from search.
  Check all scheduled IDs, warm-ups, lag, errors, peak RSS, TTFT and ITL.
  Require the example's actual constraints, no generator saturation, no row
  loss, no regression in timely completion rate or tails. Verify cancellation
  and trace failures in unit tests. A short smoke cannot prove capacity.
- Engine arms use **the same** seeded constant workload, no retry, fixed
  512/64, warm-up and AC/temperature gate. Compare each against control.
  Count all 503s. Require FEASIBLE in each round, 570 valid minimum, p95
  TTFT ≤120 ms, p95 E2E ≤1500 ms, errors ≤1%, drain rate ≥2.85/s. Inspect
  SSE usage and grouped events before interpreting ITL. No ITL gate here.
  Timely req/s applies those two latency values per scheduled request as a
  conservative diagnostic only. It does not replace the aggregate SLO.
- For confirmation, rerun the setup and function in fresh shells with fresh
  directories and rotate engine order wide/capped/control then capped/control/wide.
  Bound all search work to 10,800 s total. Stop at budget exhaustion.
  Reject missing evidence, mismatched inputs, preemption or growing queues.
  Require positive paired timely-rate differences in all three rounds exceeding
  the full control range and no tail regression outside control variability.
  Otherwise record no supported gain. At fixed offer a tie is plausible.
  Repeat control and a qualifying arm after restart with fresh IDs and traces,
  same gates and no reuse of search metrics. No change to defaults on success.
