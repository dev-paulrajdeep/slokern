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

root = Path("../goodput-v2")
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


async def measure(session, name, rate, seconds, bounded=False):
    for attempt in range(60):
        temp = guard.last["temp_c"]
        if abs(temp-p["start_temp_c"]) <= p["tolerance_c"]:
            break
        if temp < p["start_temp_c"]:
            await window(session, prompts[-16:], out/f"warm-{name}-{attempt}", 8, 3, warm=True)
        else:
            await asyncio.sleep(2)
    else:
        raise RuntimeError("thermal gate timeout")
    await guard.boundary(out/(name+"-before.json"))
    if abs(guard.last["temp_c"]-p["start_temp_c"]) > p["tolerance_c"]:
        raise RuntimeError("temperature drift")
    if deadline-clock() < seconds+45:
        raise TimeoutError("budget")
    result = await window(session, prompts[:600], out/name, round(rate*seconds), rate, bounded=bounded)
    await guard.boundary(out/(name+"-after.json"))
    print(name, result)
    if result["errors"] == result["count"]:
        raise RuntimeError("all failed")
    if result["verdict"] == "INCONCLUSIVE":
        raise RuntimeError("dispatch saturation")
    return result["verdict"] == "FEASIBLE"


async def run(session):
    await guard.boundary(out/"pre.json")
    cmd = _command(eight_seqs=False, cap_inflight=False)
    cmd[cmd.index("--port")+1] = "18021"
    for arg in sys.argv[2:]:
        if arg.startswith("--"):
            key, _, value = arg.partition("=")
            if key in cmd:
                cmd[cmd.index(key)+1] = value
            else:
                cmd.append(arg)
    save(out/"launch.json",dict(args=cmd[4:],commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),policy=p))
    with (out/"server.log").open("x") as log:
        guard.server = subprocess.Popen(cmd, start_new_session=True,stdout=log,stderr=subprocess.STDOUT)
    async with asyncio.timeout(300):
        while True:
            try:
                async with session.get(URL+"/health",timeout=2) as res:
                    if res.status == 200:
                        break
            except (aiohttp.ClientError,TimeoutError):
                pass
            await asyncio.sleep(1)
    async with session.get(URL+"/server_info?config_format=json") as response:
        cfg = engine_settings(await response.json())
    save(out/"effective.json",cfg)
    print(cfg)
    for key in ("max_num_seqs","max_num_batched_tokens","max_model_len","gpu_memory_utilization"):
        if cfg[key] != float(cmd[cmd.index("--"+key.replace("_","-"))+1]):
            raise ValueError(key)
    if cfg["enable_prefix_caching"] or "bfloat16" not in str(cfg["dtype"]):
        raise ValueError("model mismatch")
    guard.ready = True
    await window(session,prompts[-16:],out/"warm",8,1,warm=True)
    if sys.argv[2] == "baseline":
        low, high = 0, 60
        while high <= 240 and await measure(session,f"s{high}",high/20,40):
            low, high = high, high+10
        if low == 0:
            for q in range(50,0,-10):
                if await measure(session,f"s{q}",q/20,40):
                    low = q
                    break
                high = q
        while high-low>1 and high<=240:
            q = (high+low)//2
            if await measure(session,f"s{q}",q/20,40):
                low = q
            else:
                high = q
        while low>0:
            if await measure(session,f"confirm{low}",low/20,200):
                break
            low -= 1
        save(out/"boundary.json",dict(low=low/20,high=high/20))
    else:
        for i,spec in enumerate(sys.argv[2].split(",")):
            rate,seconds = spec.split("/")
            await measure(session,f"trial{i}",float(rate),int(seconds),"bounded" in sys.argv)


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
