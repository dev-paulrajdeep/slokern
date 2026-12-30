"""Run the bounded local-vLLM Phase 2 protocol and preserve request evidence."""

import argparse
import asyncio
from dataclasses import dataclass
import hashlib
import json
import math
import platform
from pathlib import Path
import random
import re
import shlex
import statistics
import sys
import time

import aiohttp
from transformers import AutoTokenizer

from slokern.contracts.evidence import RawRequestMeasurement
from slokern.core.metrics.aggregate import calculate_metrics

URL = "http://127.0.0.1:8000"
MODEL = "slokern-qwen3-1.7b"
INPUT_TOKENS = 512
OUTPUT_TOKENS = 64
REQUESTS = 600
SURVEY_SECONDS = 45
MAX_WAIT_SECONDS = 30
SCHEDULE_RATES = (1, 2, 4, 8, 16, 32, 64)
CHAT_KWARGS = {"enable_thinking": False}


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def scheduler_readback(info, limits=(4, 1024)):
    config = info["vllm_config"]
    scheduler = config["scheduler_config"]
    observed = {key: scheduler[key] for key in ("max_num_seqs", "max_num_batched_tokens")}
    expected = dict(zip(("max_num_seqs", "max_num_batched_tokens"), limits, strict=True))
    if observed != expected:
        raise RuntimeError(f"Effective scheduler mismatch: expected {expected}, got {observed}")
    overrides = {
        "max_num_active_seqs": observed["max_num_seqs"],
        "max_num_scheduled_tokens": observed["max_num_batched_tokens"],
    }
    for key, limit in overrides.items():
        if scheduler.get(key) not in (None, limit):
            raise RuntimeError(f"Effective scheduler override {key} differs from {limit}")
    if info["vllm_env"]["VLLM_USE_FLASHINFER_SAMPLER"] is not False:
        raise RuntimeError("FlashInfer sampling is enabled")
    return observed


async def fingerprint(session, origin, limits=(4, 1024)):
    async with session.get(f"{URL}/server_info?config_format=json") as response:
        response.raise_for_status()
        info = await response.json()
    observed = scheduler_readback(info, limits)
    config = info["vllm_config"]
    launch = shlex.split((origin / "launch.txt").read_text())
    serve_index = launch.index("serve")
    log = (origin / "server.log").read_text()
    if "Using FlashAttention version 2" not in log or "attention |    28 | FLASH_ATTN" not in log:
        raise RuntimeError("The running model did not confirm FlashAttention 2")
    corroboration = (
        f"Chunked prefill is enabled with max_num_batched_tokens={limits[1]}.",
        f"Running FlashInfer autotune with {limits[1]} tokens and token buckets",
    )
    matching = [message for message in corroboration if message in log]
    if not matching:
        raise RuntimeError("The scheduler and warm-up logs did not corroborate the batch token limit")
    if "[w=bfloat16]" not in log or "device_config=cuda" not in log:
        raise RuntimeError("The running model did not confirm CUDA BF16")
    root = Path((origin / "model-snapshot.txt").read_text().strip())
    return {
        "source": "/server_info?config_format=json and server startup log",
        "commit": (origin / "commit.txt").read_text().strip(),
        "gpu": (origin / "gpu.csv").read_text().splitlines(),
        "system": {"kernel": platform.release(), "architecture": platform.machine(),
                   "python": platform.python_version(), "os_release": platform.freedesktop_os_release()["PRETTY_NAME"]},
        "runtime_preflight": (origin / "cuda-preflight.txt").read_text().splitlines(),
        "dependency_lock_sha256": hashlib.sha256((origin / "requirements-resolved.txt").read_bytes()).hexdigest(),
        "benchmark_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "model_revision": root.name,
        "effective_scheduler": observed,
        "scheduler_log_corroboration": matching,
        "effective_chunked_prefill": config["scheduler_config"]["enable_chunked_prefill"],
        "scheduler_overrides": {key: config["scheduler_config"].get(key) for key in
                                ("max_num_active_seqs", "max_num_scheduled_tokens")},
        "effective_flashinfer_sampler": False,
        "effective_attention": "FlashAttention 2",
        "effective_dtype": str(config["model_config"]["dtype"]),
        "launch_environment": launch[1:serve_index - 1],
        "model": launch[serve_index + 1],
        "launch_flags": launch[serve_index + 2:],
    }


def fixture(model_snapshot):
    tokenizer = AutoTokenizer.from_pretrained(model_snapshot, local_files_only=True)
    rng = random.Random(42)
    words = ("apple", "water", "green", "stone", "sun", "forest", "chair", "map")
    messages = []
    for index in range(REQUESTS + 16):
        prefix = f"Record {index} of this synthetic prompt workload. Continue with a list of simple words. Context:"
        phrase = prefix + " " + " ".join(rng.choices(words, k=INPUT_TOKENS))
        def encode(text):
            return tokenizer.apply_chat_template(
                [{"role": "user", "content": text}], tokenize=True,
                add_generation_prompt=True, return_dict=False, **CHAT_KWARGS,
            )
        fields = phrase.split()
        # Re-encode after trimming because token counts depend on the chat template.
        count = len(encode(phrase))
        while count > INPUT_TOKENS:
            fields = fields[:max(1, len(fields) - max(1, (count - INPUT_TOKENS) // 2))]
            count = len(encode(" ".join(fields)))
        text = " ".join(fields)
        while count < INPUT_TOKENS:
            text += " apple"
            next_count = len(encode(text))
            if not count < next_count <= INPUT_TOKENS:
                raise RuntimeError("Could not achieve exact rendered input length")
            count = next_count
        messages.append(text)
    return messages


def monotonic_clock():
    return time.perf_counter()


def ac_online():
    supplies = Path("/sys/class/power_supply")
    return any(
        path.read_text().strip() == "Mains" and path.with_name("online").read_text().strip() == "1"
        for path in supplies.glob("*/type") if path.with_name("online").exists()
    )


async def gpu():
    command = ("nvidia-smi", "--query-gpu=temperature.gpu,clocks.sm,clocks.mem,memory.used,power.draw",
               "--format=csv,noheader,nounits")
    process = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.PIPE,
                                                   stderr=asyncio.subprocess.PIPE)
    result, error = await asyncio.wait_for(process.communicate(), timeout=10)
    if process.returncode:
        raise RuntimeError(error.decode().strip())
    temp, sm, memory, vram, power = result.decode().strip().split(", ")
    return {"gpu_temp_c": float(temp), "sm_clock_mhz": float(sm), "memory_clock_mhz": float(memory),
            "vram_used_mib": float(vram), "power_w": float(power), "ac_online": ac_online()}


async def thermal_gate(reference):
    deadline = monotonic_clock() + 300
    while monotonic_clock() < deadline:
        sample = await gpu()
        if not sample["ac_online"]:
            raise RuntimeError("AC disconnected")
        if reference is None or abs(sample["gpu_temp_c"] - reference) <= 2:
            return sample
        await asyncio.sleep(5)
    raise RuntimeError(f"GPU temperature did not return within 2 C of {reference} C")


async def scored_temperature(session, prompts, root, fp, index, reference, start_gpu):
    if reference is None:
        return start_gpu
    deadline = monotonic_clock() + 300
    extra = 0
    while monotonic_clock() < deadline:
        sample = await gpu()
        if not sample["ac_online"]:
            raise RuntimeError("AC disconnected")
        difference = sample["gpu_temp_c"] - reference
        if abs(difference) <= 2:
            return sample
        if difference < -2:
            extra += 1
            path = root / f"warmup-{index}-reheat-{extra}"
            await bench(session, prompts, Run(path, 2, 8, True, f"{root.name}-{path.name}"), fp, sample)
        else:
            await asyncio.sleep(0.35)
    raise RuntimeError(f"GPU temperature did not return within 2 C of {reference} C")


async def telemetry(session, trace, start, stop):
    with trace.open("w") as output:
        while not stop.is_set():
            sample = await gpu()
            async with session.get(f"{URL}/metrics") as response:
                response.raise_for_status()
                metrics = await response.text()
            match = re.findall(r"^vllm:num_requests_waiting(?:\{[^\n]*\})?\s+([\d.eE+-]+)\s*$", metrics, re.M)
            sample.update(elapsed_s=monotonic_clock() - start, server_waiting=sum(map(float, match)))
            if not match or not sample["ac_online"]:
                raise RuntimeError("Missing server queue metric or AC power")
            output.write(json.dumps(sample) + "\n")
            output.flush()
            try:
                await asyncio.wait_for(stop.wait(), timeout=2)
            except TimeoutError:
                pass


@dataclass
class Run:
    path: Path
    rate: float
    count: int
    warmup: bool = False
    run_id: str | None = None


async def send_request(session, run_id, prompt, schedule, idx, warmup):
    sent = monotonic_clock()
    first = None
    status = None
    fail = None
    detail = None
    usage = {}
    events = []
    done = False
    finish = None
    parameters = {"model": MODEL, "messages": [{"role": "user", "content": prompt}],
                  "max_tokens": OUTPUT_TOKENS, "min_tokens": OUTPUT_TOKENS, "ignore_eos": True,
                  "temperature": 0, "stream": True, "stream_options": {"include_usage": True},
                  "return_token_ids": True, "chat_template_kwargs": CHAT_KWARGS}
    try:
        timeout = aiohttp.ClientTimeout(total=90 if warmup else MAX_WAIT_SECONDS)
        async with session.post(f"{URL}/v1/chat/completions", json=parameters, timeout=timeout) as response:
            status = response.status
            if status != 200:
                raise ValueError(await response.text())
            async for line in response.content:
                stamp = monotonic_clock()
                if not line.startswith(b"data:"):
                    continue
                data = line[len(b"data:"):].strip()
                if data == b"[DONE]":
                    done = True
                    events.append([stamp, "[DONE]"])
                    break
                event = json.loads(data)
                events.append([stamp, event])
                if event.get("error"):
                    raise ValueError(event["error"])
                usage = event.get("usage") or usage
                for choice in event.get("choices", []):
                    delta = choice.get("delta", {})
                    if delta.get("reasoning") or delta.get("reasoning_content"):
                        raise ValueError("Unexpected reasoning output")
                    if first is None and delta.get("content"):
                        first = stamp
                    finish = choice.get("finish_reason") or finish
            if not done or first is None or finish not in ("stop", "length"):
                raise ValueError("Incomplete or empty SSE response")
            if (usage.get("prompt_tokens"), usage.get("completion_tokens")) != (INPUT_TOKENS, OUTPUT_TOKENS):
                raise ValueError(f"Unexpected token counts: {usage}")
    except Exception as error:
        fail = "timeout" if isinstance(error, TimeoutError) else type(error).__name__
        detail = str(error) or repr(error)
    completed = monotonic_clock()
    record = RawRequestMeasurement(
        request_id=f"{run_id}-{idx}", run_id=run_id, scheduled_at=schedule, sent_at=sent,
        first_token_at=first, completed_at=completed, http_status=status, input_tokens=usage.get("prompt_tokens", 0),
        output_tokens=usage.get("completion_tokens", 0), itl_observations_ms=None, error_type=fail,
        is_warmup=warmup, is_valid=True,
    )
    return record, {"request_id": record.request_id, "fixture_index": idx,
                    "error_detail": detail, "usage": usage, "events": events}


async def bench(session, prompts, run, fp, start_gpu):
    run.path.mkdir()
    dump(run.path / "fingerprint.json", fp)
    start = monotonic_clock() + 0.2
    wall = time.time()
    stop = asyncio.Event()
    monitor = asyncio.create_task(telemetry(session, run.path / "telemetry.jsonl", start, stop))
    duration = run.count / run.rate
    pending = set()
    records = []
    with (run.path / "requests.jsonl").open("w") as raw, (run.path / "sse.jsonl").open("w") as sse:
        async def one(idx):
            schedule = start + idx / run.rate
            await asyncio.sleep(max(0, schedule - monotonic_clock()))
            record, evidence = await send_request(session, run.run_id or run.path.name, prompts[idx % len(prompts)],
                                                  schedule, idx, run.warmup)
            records.append(record)
            raw.write(record.model_dump_json() + "\n")
            sse.write(json.dumps(evidence, separators=(",", ":")) + "\n")
            raw.flush()
            sse.flush()
        try:
            # Use fixed offered arrivals. Pool capacity is above the bounded
            # maximum in flight at expected service times, and timeouts count.
            pending = {asyncio.create_task(one(i)) for i in range(run.count)}
            await asyncio.gather(*pending)
            await asyncio.sleep(max(0, start + duration - monotonic_clock()))
        finally:
            stop.set()
            for task in pending:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            await monitor
    elapsed = max(duration, max(record.completed_at for record in records) - start)
    metrics = calculate_metrics(records, run_id=run.run_id, measurement_duration_s=duration,
                                target_offered_rate=run.rate).model_dump(mode="json")
    samples = [json.loads(line) for line in (run.path / "telemetry.jsonl").read_text().splitlines()]
    waits = []
    for i in range(3):
        band = [sample["server_waiting"] for sample in samples
                if duration * i / 3 <= sample["elapsed_s"] < duration * (i + 1) / 3]
        waits.append(statistics.median(band) if band else None)
    good = sum(record.error_type is None for record in records)
    during = sum(record.error_type is None and record.completed_at <= start + duration for record in records)
    result = {"metrics": metrics, "target_rate_rps": run.rate, "requests": run.count,
              "offer_window_s": duration, "elapsed_with_drain_s": elapsed,
              "achieved_with_drain_rps": good / elapsed, "achieved_within_offer_rps": during / duration,
              "successful": good, "failures": run.count - good, "start_gpu": start_gpu,
              "clock_anchor": {"epoch_seconds_before_offer": wall, "monotonic_offer_start": start},
              "queue_median_thirds": waits,
              "growing_queue": all(value is not None for value in waits)
              and waits[0] <= waits[1] <= waits[2] and waits[2] - waits[0] >= 1}
    dump(run.path / "summary.json", result)
    print(json.dumps({"run": run.path.name, "target_rps": run.rate,
                      "achieved_rps": result["achieved_with_drain_rps"], "errors": result["failures"],
                      "p95_ttft_ms": (metrics["ttft_ms"] or {}).get("p95"), "queue": waits}), flush=True)
    return result


def knee_reasons(result, lowest_p95):
    ttft = (result["metrics"]["ttft_ms"] or {}).get("p95")
    return [reason for reason, applies in (
        ("achieved_below_95_percent", result["achieved_with_drain_rps"] < .95 * result["target_rate_rps"]),
        ("growing_queue", result["growing_queue"]),
        ("ttft_above_twice_lowest", ttft is not None and ttft > 2 * lowest_p95),
    ) if applies]


async def cross_check(path, prompts, target, model_snapshot):
    dataset = path / "cross-check-prompts.jsonl"
    dataset.write_text("".join(json.dumps({"prompt": prompt}) + "\n" for prompt in prompts[:60]))
    command = [str(Path(sys.executable).with_name("vllm")), "bench", "serve"]
    flags = [
        "--backend", "openai-chat", "--base-url", URL, "--endpoint", "/v1/chat/completions",
        "--model", MODEL, "--tokenizer", model_snapshot, "--dataset-name", "custom",
        "--dataset-path", str(dataset), "--custom-output-len", str(OUTPUT_TOKENS),
        "--num-prompts", "60", "--num-warmups", "4", "--request-rate", str(target),
        "--burstiness", "100", "--seed", "42", "--ignore-eos",
        "--extra-body", json.dumps({"chat_template_kwargs": CHAT_KWARGS, "min_tokens": OUTPUT_TOKENS,
                                    "temperature": 0}),
        "--save-result", "--save-detailed", "--result-dir", str(path),
        "--result-filename", "vllm-cross-check.json", "--percentile-metrics", "ttft,e2el",
        "--metric-percentiles", "95",
    ]
    help_process = await asyncio.create_subprocess_exec(*command, "--help=all", stdout=asyncio.subprocess.PIPE)
    help_output, _ = await asyncio.wait_for(help_process.communicate(), timeout=120)
    (path / "cross-check-help.txt").write_bytes(help_output)
    missing = [flag for flag in flags if flag.startswith("--") and flag.encode() not in help_output]
    if help_process.returncode or missing:
        raise RuntimeError(f"vLLM benchmark help exited {help_process.returncode}; missing flags: {missing}")
    dump(path / "cross-check-command.json", command + flags)
    with (path / "vllm-cross-check.log").open("w") as log:
        process = await asyncio.create_subprocess_exec(*command, *flags, stdout=log, stderr=log)
        try:
            await asyncio.wait_for(process.wait(), timeout=600)
        except TimeoutError:
            process.terminate()
            await process.wait()
            raise
    if process.returncode:
        raise RuntimeError(f"Independent vLLM benchmark failed with exit {process.returncode}")


async def remaining_sweep(session, prompts, path, fp):
    sweep_path = path / "sweep.json"
    sweep = json.loads(sweep_path.read_text())
    seen = {row["rate"] for row in sweep["runs"]}
    lowest = json.loads((path / "sweep-1" / "summary.json").read_text())["metrics"]["ttft_ms"]["p95"]
    for rate in (1, 2, 4, 8, 16):
        if rate in seen:
            continue
        run = Run(path / f"sweep-{rate}", rate, rate * SURVEY_SECONDS)
        result = await bench(session, prompts, run, fp, await thermal_gate(None))
        sweep["runs"].append({"run": run.path.name, "rate": rate, "reasons": knee_reasons(result, lowest),
                              "after_scored_baselines": True})
        dump(sweep_path, sweep)


async def scored_runs(session, prompts, path, fp, target):
    reference = None
    for index in range(1, 6):
        scored = path / f"baseline-{index}"
        if (scored / "summary.json").is_file():
            summary = json.loads((scored / "summary.json").read_text())
            if summary["requests"] != REQUESTS or summary["target_rate_rps"] != target:
                raise RuntimeError(f"Cannot resume from an incompatible scored run: {scored.name}")
            if reference is None:
                reference = summary["start_gpu"]["gpu_temp_c"]
            continue
        warmup = path / f"warmup-{index}"
        if warmup.exists():
            warmup = path / f"warmup-{index}-resumed"
        await bench(session, prompts[-16:], Run(warmup, 1, 8, True), fp, await thermal_gate(None))
        starting = await scored_temperature(session, prompts[-16:], path, fp, index, reference,
                                            await thermal_gate(None))
        if reference is None:
            reference = starting["gpu_temp_c"]
        await bench(session, prompts, Run(scored, target, REQUESTS), fp, starting)


async def main(args):
    if not ac_online():
        raise RuntimeError("AC power is required")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=MAX_WAIT_SECONDS),
                                     connector=aiohttp.TCPConnector(limit=128)) as session:
        fp = await fingerprint(session, args.server)
        dump(args.server / "baseline-fingerprint.json", fp)
        print(json.dumps(fp), flush=True)
        if args.check_only:
            return
        if args.cross_check_only:
            prompts = json.loads((args.out / "prompts-seed-42.json").read_text())
            knee = json.loads((args.out / "sweep.json").read_text())["confirmed_knee_rps"]
            snapshot = (args.server / "model-snapshot.txt").read_text().strip()
            await cross_check(args.out, prompts, 0.75 * knee, snapshot)
            return
        if args.remaining_sweep:
            prompts = json.loads((args.out / "prompts-seed-42.json").read_text())
            await remaining_sweep(session, prompts, args.out, fp)
            return
        if args.resume_scored:
            prompts = json.loads((args.out / "prompts-seed-42.json").read_text())
            knee = json.loads((args.out / "sweep.json").read_text())["confirmed_knee_rps"]
            await scored_runs(session, prompts, args.out, fp, 0.75 * knee)
            return
        args.out.mkdir()
        dump(args.out / "fingerprint.json", fp)
        model_snapshot = (args.server / "model-snapshot.txt").read_text().strip()
        prompts = fixture(model_snapshot)
        dump(args.out / "prompts-seed-42.json", prompts)
        dump(args.out / "protocol.json", {
            "fixture_seed": 42, "scored_requests": REQUESTS, "input_tokens": INPUT_TOKENS,
            "output_tokens": OUTPUT_TOKENS, "request_timeout_s": MAX_WAIT_SECONDS,
            "survey_seconds": SURVEY_SECONDS, "candidate_survey_rates_rps": SCHEDULE_RATES,
            "arrivals": "constant open loop", "target_fraction_of_knee": 0.75,
            "queue_test": "server waiting median must grow monotonically across thirds, by at least one request",
            "knee_delivery_denominator": "elapsed through the last response or the end of the offer window, whichever is later",
            "starting_gpu_temperature_tolerance_c": 2,
            "thinking": CHAT_KWARGS, "itl": "unvalidated, excluded from SLO proposals",
        })
        warmup = await bench(session, prompts[-16:], Run(args.out / "warmup-sweep", 1, 8, True),
                             fp, await thermal_gate(None))
        if warmup["successful"] != warmup["requests"]:
            raise RuntimeError("Warm-up protocol check failed. See warmup-sweep/sse.jsonl for request errors.")
        lowest = None
        knee = None
        sweeps = []
        for rate in SCHEDULE_RATES:
            run = Run(args.out / f"sweep-{rate}", rate, rate * SURVEY_SECONDS)
            result = await bench(session, prompts, run, fp, await thermal_gate(None))
            p95 = (result["metrics"]["ttft_ms"] or {}).get("p95")
            if lowest is None:
                if p95 is None:
                    raise RuntimeError("Lowest-rate pilot produced no valid TTFT")
                lowest = p95
            reasons = knee_reasons(result, lowest)
            sweeps.append({"run": run.path.name, "rate": rate, "reasons": reasons})
            if reasons:
                repeat = Run(args.out / f"sweep-{rate}-confirm", rate, rate * SURVEY_SECONDS)
                confirmation = await bench(session, prompts, repeat, fp, await thermal_gate(None))
                confirmed = knee_reasons(confirmation, lowest)
                sweeps.append({"run": repeat.path.name, "rate": rate, "reasons": confirmed})
                if set(reasons) & set(confirmed):
                    knee = rate
                    break
            dump(args.out / "sweep.json", {"runs": sweeps, "confirmed_knee_rps": knee})
        dump(args.out / "sweep.json", {"runs": sweeps, "confirmed_knee_rps": knee})
        if knee is None:
            raise RuntimeError("No knee confirmed up to the bounded maximum of 64 requests/s")
        target = 0.75 * knee
        await scored_runs(session, prompts, args.out, fp, target)
        await cross_check(args.out, prompts, target, model_snapshot)
        await remaining_sweep(session, prompts, args.out, fp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path, help="Baseline launcher evidence directory")
    parser.add_argument("out", type=Path, nargs="?", help="New Phase 2 output directory")
    parser.add_argument("--check-only", action="store_true", help="Verify fingerprint without inference")
    parser.add_argument("--remaining-sweep", action="store_true", help="Complete the nominal sweep on an existing campaign")
    parser.add_argument("--cross-check-only", action="store_true", help="Run the independent CLI check on an existing campaign")
    parser.add_argument("--resume-scored", action="store_true", help="Continue completed scored runs after a confirmed knee")
    args = parser.parse_args()
    if not args.check_only and args.out is None:
        parser.error("out is required for a benchmark")
    asyncio.run(main(args))
