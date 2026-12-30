"""One local campaign, global cumulative active GPU budget across all campaign roots."""
import asyncio
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from capacity_client import POLICY as p, URL, clock, save, window
from slokern.engine.serving.local_profile import _command
from slokern.engine.serving.readback import engine_settings


def _last_epoch_in_jsonl(path: Path) -> float | None:
    if not path.exists():
        return None
    last = None
    with path.open() as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            data = json.loads(line)
            if "epoch" in data:
                last = float(data["epoch"])
    return last


def global_elapsed_s(artifacts_root: Path, *, exclude_arm: Path | None = None) -> tuple[float, dict[str, float]]:
    """Sum active pre->post GPU seconds across all campaign dirs with an origin file."""
    total = 0.0
    by_campaign: dict[str, float] = {}
    excluded = exclude_arm.resolve() if exclude_arm is not None else None
    if not artifacts_root.exists():
        return 0.0, by_campaign
    for campaign_dir in sorted(artifacts_root.iterdir()):
        if not campaign_dir.is_dir() or not (campaign_dir / "origin").exists():
            continue
        elapsed = 0.0
        for arm in sorted(campaign_dir.iterdir()):
            if not arm.is_dir():
                continue
            if excluded is not None and arm.resolve() == excluded:
                continue
            pre_path = arm / "pre.json"
            if not pre_path.exists():
                continue
            pre = json.loads(pre_path.read_text())
            post_path = arm / "post.json"
            if post_path.exists():
                post = json.loads(post_path.read_text())
                elapsed += max(0.0, float(post["epoch"]) - float(pre["epoch"]))
            else:
                last_epoch = _last_epoch_in_jsonl(arm / "host.jsonl")
                if last_epoch is not None:
                    elapsed += max(0.0, last_epoch - float(pre["epoch"]))
        by_campaign[campaign_dir.name] = elapsed
        total += elapsed
    return total, by_campaign


BOOL_TOGGLES = {
    "--no-enforce-eager": ("--enforce-eager", False),
    "--enforce-eager": ("--no-enforce-eager", True),
    "--enable-prefix-caching": ("--disable-prefix-caching", True),
    "--disable-prefix-caching": ("--enable-prefix-caching", False),
    "--disable-chunked-prefill": ("--enable-chunked-prefill", False),
    "--enable-chunked-prefill": ("--disable-chunked-prefill", True),
    "--no-async-scheduling": ("--async-scheduling", False),
    "--async-scheduling": ("--no-async-scheduling", True),
}


def apply_overrides(cmd, extra_args):
    cmd = list(cmd)
    expected = {
        "enable_prefix_caching": False,
        "enforce_eager": True,
    }
    for arg in extra_args:
        if arg in BOOL_TOGGLES:
            opposite, val = BOOL_TOGGLES[arg]
            if opposite in cmd:
                cmd.remove(opposite)
            if arg not in cmd:
                cmd.append(arg)
            if "enforce-eager" in arg:
                expected["enforce_eager"] = val
            elif "prefix-caching" in arg:
                expected["enable_prefix_caching"] = val
            elif "chunked-prefill" in arg:
                expected["enable_chunked_prefill"] = val
            elif "async-scheduling" in arg:
                expected["async_scheduling"] = val
        elif arg.startswith("--"):
            key, eq, value = arg.partition("=")
            if not eq:
                raise ValueError(f"Expected --flag=value, got {arg}")
            if key in cmd:
                cmd[cmd.index(key)+1] = value
            else:
                cmd.extend([key, value])
            if key == "--max-num-queued-reqs":
                expected["max_num_queued_reqs"] = int(value)
            elif key == "--long-prefill-token-threshold":
                expected["long_prefill_token_threshold"] = int(value)
            elif key == "--attention-backend":
                expected["attention_backend"] = value
    return cmd, expected


def _readback_matches(key: str, got, want) -> bool:
    if key == "attention_backend" and isinstance(want, str):
        want_tokens = {
            "TRITON_ATTN": "TritonAttentionBackend",
            "FLEX_ATTENTION": "FlexAttentionBackend",
            "FLASH_ATTN": "FlashAttentionBackend",
            "FLASHINFER": "FlashInferBackend",
        }
        expected_cls = want_tokens.get(want.upper(), want)
        return isinstance(got, str) and (got == want or expected_cls in got)
    return got == want


async def thermal_gate(
    session,
    guard,
    prompts,
    out: Path,
    name: str,
    policy: dict,
    *,
    max_attempts: int = 90,
    max_prewarms: int = 2,
    settle_s: float = 1.0,
    min_warm_c: float = 45.0,
    max_idle_gpu_pct: int = 15,
    max_idle_watts: float = 25.0,
    sleep_fn=asyncio.sleep,
    warm_fn=window,
):
    """Wait for a quiescent, cool-to-warm NVML snapshot (<= start_temp_c + tolerance_c)."""
    max_temp = float(policy["start_temp_c"]) + float(policy["tolerance_c"])
    prewarms = 0
    snap = None
    for _attempt in range(max_attempts):
        # Always read a fresh NVML snapshot; never decide from stale monitor state.
        snap = guard.sample()
        if snap["gpu_pct"] > max_idle_gpu_pct or snap["watts"] > max_idle_watts:
            await sleep_fn(settle_s)
            continue
        if snap["temp_c"] > max_temp:
            await sleep_fn(2.0)
            continue
        if snap["temp_c"] < min_warm_c and prewarms < max_prewarms:
            await warm_fn(session, prompts[-16:], out/f"warm-{name}-{prewarms}", 12, 3, warm=True)
            prewarms += 1
            await sleep_fn(settle_s)
            continue
        below_min_warm = snap["temp_c"] < min_warm_c
        save(out/(name+"-before.json"), snap)
        print(
            f"thermal gate {name}: before temp={snap['temp_c']}C "
            f"watts={snap['watts']:.1f}W sm={snap['sm_mhz']}MHz gpu={snap['gpu_pct']}% "
            f"(band<={max_temp:.2f}C, prewarms={prewarms}, below_min_warm={below_min_warm})",
            flush=True,
        )
        return snap
    last = f"temp={snap['temp_c']}C, watts={snap['watts']:.1f}W, gpu={snap['gpu_pct']}%" if snap else "no sample"
    raise RuntimeError(f"thermal gate timeout ({last}, max={max_temp:.2f}C)")


async def measure(session, guard, prompts, out, deadline, name, rate, seconds, bounded=False):
    await thermal_gate(session, guard, prompts, out, name, p)
    if deadline-clock() < seconds+45:
        raise TimeoutError("budget")
    result = await window(session, prompts[:600], out/name, round(rate*seconds), rate, bounded=bounded)
    after = guard.sample()
    save(out/(name+"-after.json"), after)
    print(
        f"thermal gate {name}: after temp={after['temp_c']}C "
        f"watts={after['watts']:.1f}W sm={after['sm_mhz']}MHz gpu={after['gpu_pct']}%",
        flush=True,
    )
    print(name, result, flush=True)
    if result["errors"] == result["count"]:
        raise RuntimeError("all failed")
    if result["verdict"] == "INCONCLUSIVE":
        raise RuntimeError("dispatch saturation")
    return result["verdict"] == "FEASIBLE"


async def run(session, guard, prompts, out, deadline, mode, extra_args, bounded):
    import aiohttp
    await guard.boundary(out/"pre.json")
    cmd, expected = apply_overrides(_command(eight_seqs=False, cap_inflight=False), extra_args)
    cmd[cmd.index("--port")+1] = "18021"
    save(out/"launch.json", dict(
        args=cmd[4:],
        mode=mode,
        bounded=bounded,
        commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
        policy=p,
    ))
    with (out/"server.log").open("x") as log:
        guard.server = subprocess.Popen(cmd, start_new_session=True, stdout=log, stderr=subprocess.STDOUT)
    async with asyncio.timeout(360):
        while True:
            if guard.server.poll() is not None:
                raise RuntimeError(f"server exited early with rc={guard.server.returncode}")
            try:
                async with session.get(URL+"/health",timeout=2) as res:
                    if res.status == 200:
                        break
            except (aiohttp.ClientError,TimeoutError):
                pass
            await asyncio.sleep(1)
    async with session.get(URL+"/server_info?config_format=json",timeout=15) as response:
        if response.status != 200:
            raise RuntimeError(f"/server_info failed with HTTP {response.status}")
        cfg = engine_settings(await response.json())
    save(out/"effective.json", cfg)
    print(cfg)
    for key in ("max_num_seqs","max_num_batched_tokens","max_model_len","gpu_memory_utilization"):
        if cfg[key] != float(cmd[cmd.index("--"+key.replace("_","-"))+1]):
            raise ValueError(f"readback mismatch {key}: {cfg[key]}")
    for key, want in expected.items():
        if not _readback_matches(key, cfg.get(key), want):
            raise ValueError(f"readback mismatch {key}: got {cfg.get(key)!r}, want {want!r}")
    if "bfloat16" not in str(cfg["dtype"]):
        raise ValueError(f"model dtype mismatch: {cfg['dtype']}")
    guard.ready = True
    await window(session, prompts[-16:], out/"warm", 8, 1, warm=True)
    if mode in ("baseline", "sweep"):
        start_q = int(round(float(os.environ.get("SLOKERN_SWEEP_START_RPS", "3.0")) * 20))
        low, high = 0, start_q
        while high <= 240 and await measure(session, guard, prompts, out, deadline, f"s{high}", high/20, 40, bounded=bounded):
            low, high = high, high+10
        if low == 0:
            for q in range(start_q-10, 0, -10):
                if await measure(session, guard, prompts, out, deadline, f"s{q}", q/20, 40, bounded=bounded):
                    low = q
                    break
                high = q
        while high-low > 1 and high <= 240:
            q = (high+low)//2
            if await measure(session, guard, prompts, out, deadline, f"s{q}", q/20, 40, bounded=bounded):
                low = q
            else:
                high = q
        while low > 0:
            if await measure(session, guard, prompts, out, deadline, f"confirm{low}", low/20, 200, bounded=bounded):
                break
            low -= 1
        save(out/"boundary.json", dict(low=low/20, high=high/20, confirmed=low > 0))
    else:
        for i, spec in enumerate(mode.split(",")):
            rate, seconds = spec.split("/")
            await measure(session, guard, prompts, out, deadline, f"trial{i}", float(rate), int(seconds), bounded=bounded)


async def main(guard, prompts, out, deadline, mode, extra_args, bounded):
    import aiohttp
    async with aiohttp.ClientSession() as session:
        monitor = asyncio.create_task(guard.monitor(session))
        campaign = asyncio.create_task(run(session, guard, prompts, out, deadline, mode, extra_args, bounded))
        try:
            done,_ = await asyncio.wait([monitor,campaign],return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in (monitor,campaign):
                task.cancel()
            await asyncio.gather(monitor,campaign,return_exceptions=True)
            proc = guard.server
            if proc:
                try:
                    os.killpg(proc.pid,signal.SIGTERM)
                    await asyncio.to_thread(proc.wait,timeout=15)
                except (ProcessLookupError,subprocess.TimeoutExpired):
                    if proc.poll() is None:
                        os.killpg(proc.pid,signal.SIGKILL)
                        proc.wait()
            guard.server = None
            await guard.boundary(out/"post.json")


def cli(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    root = Path(os.environ.get("SLOKERN_CAMPAIGN_ROOT", "../goodput-v3"))
    out = root/args[0]
    mode = args[1]
    extra_args = [a for a in args[2:] if a.startswith("--")]
    bounded = "bounded" in args[2:]
    prior_s, by_campaign = global_elapsed_s(root.resolve().parent, exclude_arm=out)
    remaining_s = float(p["budget_s"]) - prior_s
    print(
        f"budget: prior_active_s={prior_s:.1f} remaining_s={remaining_s:.1f} "
        f"cap_s={p['budget_s']} campaigns={json.dumps(by_campaign, sort_keys=True)}",
        flush=True,
    )
    if remaining_s <= 45:
        raise TimeoutError(f"global budget exhausted (prior_active_s={prior_s:.1f}, cap_s={p['budget_s']})")
    root.mkdir(exist_ok=True)
    origin = root/"origin"
    if not origin.exists():
        origin.write_text(str(time.time()))
    deadline = clock() + remaining_s
    fixture = Path("../local-vllm/phase3/scored/prompts-seed-42.json")
    if hashlib.sha256(fixture.read_bytes()).hexdigest() != p["prompt_sha256"]:
        raise ValueError("prompt drift")
    prompts = json.loads(fixture.read_text())
    out.mkdir()
    from capacity_host import Guard
    guard = Guard(out, deadline)
    asyncio.run(main(guard, prompts, out, deadline, mode, extra_args, bounded))


if __name__ == "__main__":
    cli()
