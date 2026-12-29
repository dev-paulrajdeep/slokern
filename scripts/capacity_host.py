"""RTX 5060 Laptop guard and sampler. Driver calls stay outside the request loop."""
import asyncio
import json
import os
import re
import subprocess
import time
from pathlib import Path

import psutil
import pynvml as nv

from capacity_client import URL, clock, save


THROTTLE_BITS = {
    0x04: "SW_POWER_CAP",
    0x08: "HW_SLOWDOWN",
    0x20: "SW_THERMAL_SLOWDOWN",
    0x40: "HW_THERMAL_SLOWDOWN",
    0x80: "HW_POWER_BRAKE_SLOWDOWN",
}


class Guard:
    def __init__(self, root, deadline):
        nv.nvmlInit()
        self.device = nv.nvmlDeviceGetHandleByIndex(0)
        self.root = root
        self.deadline = deadline
        self.server = None
        self.ready = False
        self.last = None
        self.stamp = 0
        self.cpu = {}
        self.samples = []
        self.model = nv.nvmlDeviceGetName(self.device)
        if "RTX 5060 Laptop" not in self.model:
            raise RuntimeError("unexpected GPU")
        if subprocess.check_output(["/usr/bin/python", "/usr/bin/powerprofilesctl", "get"], text=True).strip() != "performance":
            raise RuntimeError("OS not in performance mode")

    def sample(self):
        h = self.device
        profile = Path("/sys/firmware/acpi/platform_profile").read_text().strip()
        ac = Path("/sys/class/power_supply/ACAD/online").read_text().strip()
        reasons = nv.nvmlDeviceGetCurrentClocksEventReasons(h)
        loads = nv.nvmlDeviceGetUtilizationRates(h)
        display = {}
        foreign = []
        cpu = {}
        try:
            uses = nv.nvmlDeviceGetProcessUtilization(h, self.stamp)
        except nv.NVMLError_NotFound:
            uses = []
        if uses:
            self.stamp = max(u.timeStamp for u in uses)
        for p in nv.nvmlDeviceGetGraphicsRunningProcesses(h):
            name = psutil.Process(p.pid).name()
            activity = [u.smUtil for u in uses if u.pid == p.pid]
            display[str(p.pid)] = dict(name=name, mib=p.usedGpuMemory/2**20,
                                        sm_pct=max(activity, default=None))
            if name not in {"Xorg", "Hyprland"} or any(activity):
                foreign.append(p.pid)
        for p in nv.nvmlDeviceGetComputeRunningProcesses(h):
            proc = psutil.Process(p.pid)
            if not self.server or self.server.pid not in [p.pid] + [a.pid for a in proc.parents()]:
                foreign.append(p.pid)
        if self.server:
            parent = psutil.Process(self.server.pid)
            for child in [parent, *parent.children(recursive=True)]:
                try:
                    cpu[str(child.pid)] = self.cpu.setdefault(child.pid, child).cpu_percent()
                except psutil.NoSuchProcess:
                    continue
        throttle_flags = [name for bit, name in THROTTLE_BITS.items() if reasons & bit]
        sample = dict(t=clock(), epoch=time.time(), temp_c=nv.nvmlDeviceGetTemperature(h, 0),
                      used_mib=nv.nvmlDeviceGetMemoryInfo(h).used/2**20,
                      sm_mhz=nv.nvmlDeviceGetClockInfo(h, nv.NVML_CLOCK_SM),
                      mem_mhz=nv.nvmlDeviceGetClockInfo(h, nv.NVML_CLOCK_MEM),
                      gpu_pct=loads.gpu, mem_pct=loads.memory, reasons=reasons,
                      throttle_flags=throttle_flags,
                      watts=nv.nvmlDeviceGetPowerUsage(h)/1000, ac=ac, profile=profile,
                      display=display, foreign=foreign, cpu_pct=cpu)
        self.last = sample
        if ac != "1" or profile != "performance":
            raise RuntimeError(f"power condition changed (ac={ac}, profile={profile})")
        if foreign or sum(p["mib"] for p in display.values()) > 50:
            raise RuntimeError(f"competing GPU user or active display (foreign={foreign})")
        if reasons & 0xe8:
            raise RuntimeError(f"GPU throttle event {reasons:#x} ({','.join(throttle_flags)})")
        if clock() >= self.deadline - 25:
            raise TimeoutError("campaign deadline")
        return sample

    async def monitor(self, session):
        with (self.root/"host.jsonl").open("x") as trace:
            while True:
                try:
                    sample = await asyncio.to_thread(self.sample)
                    if self.server and self.server.poll() is not None:
                        raise RuntimeError("server exited")
                    if self.ready:
                        async with session.get(URL+"/metrics", timeout=3) as res:
                            res.raise_for_status()
                            data = await res.text()
                        for name in ("num_requests_running", "num_requests_waiting",
                                     "kv_cache_usage_perc", "num_preemptions_total"):
                            vals = re.findall("^vllm:"+name+r'(?:\{[^\n]*\})?\s+([\d.eE+-]+)', data, re.M)
                            if vals:
                                sample[name] = sum(map(float, vals))
                        self.samples.append(sample)
                finally:
                    trace.write(json.dumps(self.last)+"\n")
                    trace.flush()
                await asyncio.sleep(.75)

    async def boundary(self, path):
        def read():
            data = subprocess.check_output(["nvidia-smi", "pmon", "-c", "1"], text=True, timeout=5)
            path.with_suffix(".pmon").write_text(data)
            save(path, self.sample())
        await asyncio.to_thread(read)
