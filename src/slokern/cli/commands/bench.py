"""
Purpose: `slokern bench`: bounded open-loop capacity benchmark with SLO gating, streaming JSONL trace capture, and optional NVML telemetry.
Owner: Rajdeep
"""

from __future__ import annotations

import asyncio
import gc
import hashlib
import json
import math
import random
import re
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from slokern import __version__
from slokern.core.metrics.capacity import decode, score
from slokern.runtime.env import probe_gpu


def _utc_now_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _save_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _generate_prompts(count: int, prompt_tokens: int, seed: int) -> list[str]:
    """Deterministic unique prompts sized approximately for prompt_tokens (~1.3 words/tok)."""
    rng = random.Random(seed)
    vocab = [
        "kernel", "latency", "batch", "token", "cache", "matrix", "stream",
        "tensor", "memory", "queue", "clock", "graph", "budget", "thread",
        "vector", "window", "sample", "signal", "policy", "engine", "worker",
        "packet", "stride", "buffer", "offset", "sector", "metric", "report",
    ]
    words_needed = max(8, int(prompt_tokens * 0.72))
    prompts: list[str] = []
    for idx in range(count):
        body = " ".join(rng.choice(vocab) for _ in range(words_needed))
        prompts.append(f"Request {idx:04d}: Summarize the technical sequence clearly. {body}")
    return prompts


def _load_prompts(prompts_file: str | None, count: int, prompt_tokens: int, seed: int) -> tuple[list[str], str]:
    if prompts_file:
        p = Path(prompts_file).expanduser()
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list) and all(isinstance(x, str) for x in data) and data:
            prompts = data
        else:
            raise ValueError("prompts-file must be a non-empty JSON list of strings")
    else:
        prompts = _generate_prompts(max(count, 64), prompt_tokens, seed)
    digest = hashlib.sha256("\n".join(prompts).encode("utf-8")).hexdigest()
    return prompts, digest


def _check_endpoint_reachable(base_url: str, timeout_s: float = 5.0) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for suffix in ("/health", "/v1/models"):
        try:
            with opener.open(f"{base_url.rstrip('/')}{suffix}", timeout=timeout_s) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            continue
    return False


class _TelemetrySampler:
    """Optional background NVML/vLLM metrics sampler; never fabricates missing metrics."""

    def __init__(self, base_url: str, out_path: Path, interval_s: float = 0.75) -> None:
        self.base_url = base_url.rstrip("/")
        self.out_path = out_path
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.samples_written = 0
        self.available = False

    def start(self) -> None:
        probe = probe_gpu()
        self.available = bool(probe.get("available"))
        if not self.available:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with self.out_path.open("a", encoding="utf-8") as fh:
            while not self._stop.is_set():
                snap = probe_gpu()
                if snap.get("available"):
                    row: dict[str, Any] = {
                        "t": time.monotonic(),
                        "epoch": time.time(),
                        "temp_c": snap.get("temp_c"),
                        "used_mib": snap.get("vram_used_mib"),
                        "sm_mhz": snap.get("sm_mhz"),
                        "watts": snap.get("watts"),
                        "reasons": snap.get("reasons"),
                        "throttle_flags": snap.get("throttle_flags", []),
                    }
                    try:
                        with opener.open(f"{self.base_url}/metrics", timeout=1.5) as resp:
                            if resp.status == 200:
                                text = resp.read().decode("utf-8", errors="replace")
                                for name in (
                                    "num_requests_running",
                                    "num_requests_waiting",
                                    "kv_cache_usage_perc",
                                    "num_preemptions_total",
                                ):
                                    vals = re.findall(
                                        rf"^vllm:{name}(?:\{{[^\n]*\}})?\s+([\d.eE+-]+)",
                                        text,
                                        re.M,
                                    )
                                    if vals:
                                        row[name] = sum(map(float, vals))
                    except Exception:
                        pass
                    fh.write(json.dumps(row, allow_nan=False) + "\n")
                    fh.flush()
                    self.samples_written += 1
                self._stop.wait(self.interval_s)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)


async def _send_one(
    session,
    *,
    base_url: str,
    model: str,
    prompt: str,
    index: int,
    due: float,
    output_tokens: int,
    prompt_tokens: int,
    deadline_s: float,
    strict_token_ids: bool,
) -> dict[str, Any]:
    import aiohttp  # type: ignore[import-not-found]

    delay = due - time.monotonic()
    if delay > 0:
        await asyncio.sleep(delay)

    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "max_tokens": output_tokens,
        "min_tokens": output_tokens,
        "ignore_eos": True,
        "stream": True,
        "chat_template_kwargs": {"enable_thinking": False},
        "return_token_ids": True,
        "stream_options": {"include_usage": True},
    }
    events = []
    row: dict[str, Any] = {
        "index": index,
        "due": due,
        "sent": max(due, time.monotonic()),
        "status": None,
        "error": None,
    }
    try:
        async with session.post(
            f"{base_url.rstrip('/')}/v1/chat/completions",
            json=payload,
            timeout=aiohttp.ClientTimeout(total=deadline_s),
            allow_redirects=False,
        ) as resp:
            row["status"] = resp.status
            if resp.status != 200:
                raise ValueError(f"HTTP {resp.status}")
            async for raw_line in resp.content:
                stamp = time.monotonic()
                if not raw_line.startswith(b"data:"):
                    continue
                body = raw_line[5:].strip()
                if body == b"[DONE]":
                    events.append((stamp, "[DONE]"))
                    break
                event = json.loads(body)
                events.append((stamp, event))
                if event.get("usage"):
                    row["usage"] = event["usage"]
            row["end"] = time.monotonic()
            if strict_token_ids:
                row["groups"] = decode(events, prompt_tokens, output_tokens)
            else:
                usage = row.get("usage") or {}
                in_toks = int(usage.get("prompt_tokens") or prompt_tokens)
                out_toks = int(usage.get("completion_tokens") or output_tokens)
                row["usage"] = {"prompt_tokens": in_toks, "completion_tokens": out_toks}
                row["groups"] = decode(events, in_toks, out_toks)
    except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, KeyError, AttributeError) as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"
    row.setdefault("end", time.monotonic())
    return row


async def _run_window(
    *,
    base_url: str,
    model: str,
    prompts: list[str],
    trial_dir: Path,
    count: int,
    rate: float,
    policy: dict[str, Any],
    sweep: bool,
    warm: bool,
    strict_token_ids: bool,
) -> dict[str, Any]:
    import aiohttp  # type: ignore[import-not-found]

    trial_dir.mkdir(parents=True, exist_ok=True)
    gc.collect()
    gc_before = [s["collections"] for s in gc.get_stats()]
    start = time.monotonic() + 0.25
    _save_json(trial_dir / "schedule.json", {
        "count": count,
        "rate": rate,
        "start": start,
        "sweep": sweep,
        "warm": warm,
    })

    pending: set[asyncio.Task[None]] = set()
    connector = aiohttp.TCPConnector(limit=0, force_close=False)
    trace_path = trial_dir / "requests.jsonl"
    async with aiohttp.ClientSession(connector=connector, trust_env=False) as session:
        with trace_path.open("w", encoding="utf-8") as trace:
            async def one(i: int, due: float) -> None:
                row = await _send_one(
                    session,
                    base_url=base_url,
                    model=model,
                    prompt=prompts[i % len(prompts)],
                    index=i,
                    due=due,
                    output_tokens=policy["output_tokens"],
                    prompt_tokens=policy["input_tokens"],
                    deadline_s=policy["deadline_s"],
                    strict_token_ids=strict_token_ids,
                )
                row["run_id"] = f"{trial_dir.parent.name}-{trial_dir.name}"
                trace.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
                trace.flush()

            try:
                for i in range(count):
                    due = start + i / rate
                    delay = due - time.monotonic()
                    if delay > 0:
                        await asyncio.sleep(delay)
                    if pending:
                        done = {t for t in pending if t.done()}
                        if done:
                            pending -= done
                            for t in done:
                                t.result()
                    pending.add(asyncio.create_task(one(i, due)))
                await asyncio.gather(*pending)
                await asyncio.sleep(max(0.0, start + count / rate - time.monotonic()))
            finally:
                for t in pending:
                    t.cancel()
                await asyncio.gather(*pending, return_exceptions=True)

    gc_after = [s["collections"] for s in gc.get_stats()]
    _save_json(trial_dir / "gc.json", {
        "collections_delta": {f"gen{i}": gc_after[i] - gc_before[i] for i in range(len(gc_after))},
    })

    rows = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if strict_token_ids:
        result = score(rows, rate, count, policy, sweep=sweep)
    else:
        ok = [r for r in rows if not r.get("error") and r.get("status") == 200]
        if ok:
            eff_policy = dict(policy)
            eff_policy["input_tokens"] = ok[0]["usage"]["prompt_tokens"]
            eff_policy["output_tokens"] = ok[0]["usage"]["completion_tokens"]
            result = score(rows, rate, count, eff_policy, sweep=sweep)
        else:
            result = score(rows, rate, count, policy, sweep=sweep)
    _save_json(trial_dir / "metrics.json", result)
    return result


def bench_command(
    *,
    url: str = "http://127.0.0.1:8000",
    model: str = "slokern-qwen3-1.7b",
    rate: float = 4.0,
    duration: float = 20.0,
    warmup: float = 0.0,
    prompt_tokens: int = 512,
    output_tokens: int = 64,
    prompts_file: str | None = None,
    seed: int = 42,
    ttft_p95_ms: float = 120.0,
    e2e_p95_ms: float = 1500.0,
    max_error_rate: float = 0.01,
    min_delivery: float = 0.95,
    deadline_s: float = 10.0,
    sweep: bool = False,
    strict_token_ids: bool = False,
    output_dir: str | None = None,
    preset: str = "custom",
    json_output: bool = False,
) -> int:
    if not math.isfinite(rate) or rate <= 0 or not math.isfinite(duration) or duration <= 0:
        msg = "--rate and --duration must be positive finite numbers."
        if json_output:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"[ERROR] {msg}", file=sys.stderr)
        return 1

    try:
        import aiohttp  # noqa: F401
    except ImportError:
        msg = "Missing optional dependency `aiohttp`. Install `pip install 'slokern[bench]'`."
        if json_output:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"[ERROR] {msg}", file=sys.stderr)
        return 4

    if not _check_endpoint_reachable(url):
        msg = f"Endpoint {url} is unreachable. Start a server first with `slokern serve`."
        if json_output:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"[ERROR] {msg}", file=sys.stderr)
        return 4

    count = max(1, int(round(rate * duration)))
    warm_count = int(round(rate * warmup)) if warmup > 0 else 0
    try:
        prompts, prompt_sha = _load_prompts(prompts_file, count + warm_count, prompt_tokens, seed)
    except Exception as exc:
        msg = f"Failed to load prompts: {exc}"
        if json_output:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(f"[ERROR] {msg}", file=sys.stderr)
        return 1

    run_root = Path(output_dir) if output_dir else Path("runs") / f"bench-{_utc_now_id()}"
    run_root.mkdir(parents=True, exist_ok=True)
    arm_dir = run_root / preset
    arm_dir.mkdir(parents=True, exist_ok=True)

    policy: dict[str, Any] = {
        "name": "slokern-cli-bench-v1",
        "input_tokens": prompt_tokens,
        "output_tokens": output_tokens,
        "seed": seed,
        "prompt_sha256": prompt_sha,
        "deadline_s": deadline_s,
        "max_dispatch_p95_ms": 10.0,
        "slo": {
            "ttft_p95_ms": ttft_p95_ms,
            "e2e_p95_ms": e2e_p95_ms,
            "error_fraction": max_error_rate,
            "sweep_delivery_fraction": min_delivery,
        },
    }
    _save_json(arm_dir / "launch.json", {
        "slokern_version": __version__,
        "provenance": "MEASURED",
        "preset": preset,
        "model": model,
        "url": url,
        "commit": "release-v0.1.0",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "policy": policy,
        "strict_token_ids": strict_token_ids,
    })

    gpu_before = probe_gpu()
    if gpu_before.get("available"):
        _save_json(arm_dir / "trial0-before.json", gpu_before)

    sampler = _TelemetrySampler(url, arm_dir / "host.jsonl")
    sampler.start()

    old_int = signal.getsignal(signal.SIGINT)
    old_term = signal.getsignal(signal.SIGTERM)
    def _raise_int(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGINT, _raise_int)
    signal.signal(signal.SIGTERM, _raise_int)

    try:
        if warm_count > 0:
            if not json_output:
                print(f"Warmup: {warm_count} reqs @ {rate:.2f} req/s...", flush=True)
            asyncio.run(_run_window(
                base_url=url,
                model=model,
                prompts=prompts,
                trial_dir=arm_dir / "warm",
                count=warm_count,
                rate=rate,
                policy=policy,
                sweep=False,
                warm=True,
                strict_token_ids=strict_token_ids,
            ))

        if not json_output:
            print(f"Measuring: {count} reqs @ {rate:.2f} req/s ({duration:.1f} s) -> {arm_dir}", flush=True)
        result = asyncio.run(_run_window(
            base_url=url,
            model=model,
            prompts=prompts,
            trial_dir=arm_dir / "trial0",
            count=count,
            rate=rate,
            policy=policy,
            sweep=sweep,
            warm=False,
            strict_token_ids=strict_token_ids,
        ))
    except KeyboardInterrupt:
        if not json_output:
            print("\nBenchmark interrupted (Ctrl+C). Partial trace preserved.", file=sys.stderr)
        return 130
    except Exception as exc:
        msg = f"Benchmark execution error: {exc}"
        if json_output:
            print(json.dumps({"ok": False, "error": msg, "output_dir": str(arm_dir)}))
        else:
            print(f"[ERROR] {msg}", file=sys.stderr)
        return 4
    finally:
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGTERM, old_term)
        sampler.stop()

    verdict = result["verdict"]
    exit_code = {"FEASIBLE": 0, "INFEASIBLE": 2, "INCONCLUSIVE": 3}.get(verdict, 4)
    payload = {
        "ok": exit_code == 0,
        "provenance": "MEASURED",
        "output_dir": str(arm_dir),
        "telemetry_status": "MEASURED" if sampler.samples_written > 0 else "MISSING",
        "telemetry_samples": sampler.samples_written,
        "result": result,
    }
    if json_output:
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"[{verdict}] achieved={result['achieved_rps']:.3f}/{result['offered_rps']:.2f} req/s | "
            f"TTFT p95={result['ttft_p95_ms'] if result['ttft_p95_ms'] is not None else 'MISSING'} ms | "
            f"E2E p95={result['e2e_p95_ms'] if result['e2e_p95_ms'] is not None else 'MISSING'} ms | "
            f"errors={result['errors']}/{result['count']} | telemetry={payload['telemetry_status']}"
        )
        if result["reasons"]:
            print(f"Reasons: {', '.join(result['reasons'])}")
        print(f"Saved: {arm_dir}")
    return exit_code
