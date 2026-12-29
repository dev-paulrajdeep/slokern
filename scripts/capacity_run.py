"""One local campaign, cumulative wall-clock budget including cooldown and restarts."""
import asyncio
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

from capacity_client import POLICY as p, URL, clock, save, window
from capacity_host import Guard
from slokern.engine.serving.local_profile import _command
from slokern.engine.serving.readback import engine_settings

root = Path(os.environ.get("SLOKERN_CAMPAIGN_ROOT", "../goodput-v3"))
root.mkdir(exist_ok=True)
origin = root/"origin"
if not origin.exists():
    origin.write_text(str(time.time()))
deadline = clock()+float(origin.read_text())+p["budget_s"]-time.time()
fixture = Path("../local-vllm/phase3/scored/prompts-seed-42.json")
if hashlib.sha256(fixture.read_bytes()).hexdigest() != p["prompt_sha256"]:
    raise ValueError("prompt drift")
prompts = json.loads(fixture.read_text())
out = root/sys.argv[1]
out.mkdir()
guard = Guard(out, deadline)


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
    return cmd, expected


async def measure(session, name, rate, seconds, bounded=False):
    for attempt in range(90):
        temp = guard.last["temp_c"]
        if abs(temp-p["start_temp_c"]) <= p["tolerance_c"]:
            # Snapshot NVML immediately (<1 ms) instead of spawning pmon during idle gap.
            save(out/(name+"-before.json"), guard.sample())
            if abs(guard.last["temp_c"]-p["start_temp_c"]) <= p["tolerance_c"]:
                break
        if guard.last["temp_c"] < p["start_temp_c"]:
            await window(session, prompts[-16:], out/f"warm-{name}-{attempt}", 12, 3, warm=True)
        else:
            await asyncio.sleep(2)
    else:
        raise RuntimeError(f"thermal gate timeout (last temp={guard.last['temp_c']})")
    if deadline-clock() < seconds+45:
        raise TimeoutError("budget")
    result = await window(session, prompts[:600], out/name, round(rate*seconds), rate, bounded=bounded)
    save(out/(name+"-after.json"), guard.sample())
    print(name, result, flush=True)
    if result["errors"] == result["count"]:
        raise RuntimeError("all failed")
    if result["verdict"] == "INCONCLUSIVE":
        raise RuntimeError("dispatch saturation")
    return result["verdict"] == "FEASIBLE"


async def run(session):
    await guard.boundary(out/"pre.json")
    mode = sys.argv[2]
    extra_args = [a for a in sys.argv[3:] if a.startswith("--")]
    bounded = "bounded" in sys.argv[3:]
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
        if cfg.get(key) != want:
            raise ValueError(f"readback mismatch {key}: got {cfg.get(key)!r}, want {want!r}")
    if "bfloat16" not in str(cfg["dtype"]):
        raise ValueError(f"model dtype mismatch: {cfg['dtype']}")
    guard.ready = True
    await window(session, prompts[-16:], out/"warm", 8, 1, warm=True)
    if mode in ("baseline", "sweep"):
        start_q = int(round(float(os.environ.get("SLOKERN_SWEEP_START_RPS", "3.0")) * 20))
        low, high = 0, start_q
        while high <= 240 and await measure(session, f"s{high}", high/20, 40, bounded=bounded):
            low, high = high, high+10
        if low == 0:
            for q in range(start_q-10, 0, -10):
                if await measure(session, f"s{q}", q/20, 40, bounded=bounded):
                    low = q
                    break
                high = q
        while high-low > 1 and high <= 240:
            q = (high+low)//2
            if await measure(session, f"s{q}", q/20, 40, bounded=bounded):
                low = q
            else:
                high = q
        while low > 0:
            if await measure(session, f"confirm{low}", low/20, 200, bounded=bounded):
                break
            low -= 1
        save(out/"boundary.json", dict(low=low/20, high=high/20, confirmed=low > 0))
    else:
        for i, spec in enumerate(mode.split(",")):
            rate, seconds = spec.split("/")
            await measure(session, f"trial{i}", float(rate), int(seconds), bounded=bounded)


async def main():
    async with aiohttp.ClientSession() as session:
        monitor = asyncio.create_task(guard.monitor(session))
        campaign = asyncio.create_task(run(session))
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


asyncio.run(main())
