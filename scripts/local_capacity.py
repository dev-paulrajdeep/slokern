"""Bounded Qwen3 serving study. Synthetic prompts (DEMO DATA), real server timings."""
import asyncio
import json
import math
import os
import random
import time
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp
from transformers import AutoTokenizer

from local_vllm_benchmark import CHAT_KWARGS, MODEL, URL, gpu, scheduler_readback

ROOT = Path("artifacts/local-vllm/linkedin")
PROFILES = [(128, 128, 500), (512, 256, 1000), (1024, 256, 2000)]
CANDIDATES = [(2, 512), (4, 1024), (8, 512), (8, 2048)]
clock = time.monotonic


def log(message):
    print(time.strftime("%FT%T"), message, flush=True)


def quantify(rows, elapsed, limit, minimum):
    good = [r for r in rows if not r.get("error")]
    count = len(good)
    result = dict(n=len(rows), successes=count, seconds=elapsed, rps=count / elapsed,
                  errors=len(rows)-count, verdict="INCONCLUSIVE")
    if not good:
        return result
    def p95(key):
        return sorted(r[key] for r in good)[math.ceil(.95 * count)-1]
    result.update(ttft=p95("ttft"), itl=p95("itl"), tokens_s=sum(r["tokens"] for r in good)/elapsed,
                  lag=max((r["lag"] for r in rows if "lag" in r), default=None))
    if count >= minimum and all("lag" in r for r in rows) and result["lag"] <= 100:
        passed = result["ttft"] <= limit and result["itl"] <= 50 and result["errors"] / len(rows) <= .01
        result["verdict"] = "FEASIBLE" if passed else "INFEASIBLE"
    return result


async def request(client, prompt, profile, due):
    inputs, outputs, _ = PROFILES[profile]
    await asyncio.sleep(max(0, due-clock()))
    start = clock()
    row = dict(sent=start, lag=(start-due)*1000, chunks=[])
    params = dict(model=MODEL, messages=[dict(role="user", content=prompt)],
                  chat_template_kwargs=CHAT_KWARGS, min_tokens=outputs, max_tokens=outputs,
                  temperature=0, ignore_eos=True, stream=True, return_token_ids=True,
                  stream_options={"include_usage": True})
    try:
        async with client.post(URL+"/v1/chat/completions", json=params, timeout=24) as response:
            response.raise_for_status()
            usage = {}
            done = False
            async for line in response.content:
                stamp = clock()
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    done = True
                    break
                event = json.loads(data)
                usage = event.get("usage") or usage
                for choice in event.get("choices", []):
                    delta = choice["delta"]
                    if delta.get("reasoning") or delta.get("reasoning_content"):
                        raise ValueError("unexpected reasoning")
                    ids = choice.get("token_ids") or []
                    if ids:
                        row["chunks"].append([stamp, ids])
            row["usage"] = usage
            chunks = row["chunks"]
            if (not done or usage.get("prompt_tokens") != inputs or usage.get("completion_tokens") != outputs
                    or sum(len(ids) for _, ids in chunks) != outputs or len(chunks) < 2):
                raise ValueError("invalid stream or token counts")
            row.update(ttft=(chunks[0][0]-start)*1000, tokens=outputs,
                       itl=(chunks[-1][0]-chunks[0][0])*1000/(outputs-1))
    except (aiohttp.ClientError, TimeoutError, ValueError, KeyError) as exc:
        row["error"] = type(exc).__name__ + " " + str(exc)[:120]
    row["end"] = clock()
    return row


def prompts(snapshot):
    tokenizer = AutoTokenizer.from_pretrained(snapshot, local_files_only=True)
    rng = random.Random(42)
    words = "apple water green stone sun forest chair map".split()
    result = []
    for size, _, _ in PROFILES:
        group = []
        for i in range(32):
            prefix = f"Sample {i}. Continue this list of words:"
            def length(body):
                return len(tokenizer.apply_chat_template(
                    [{"role": "user", "content": body}], tokenize=True,
                    add_generation_prompt=True, return_dict=False, **CHAT_KWARGS))
            prompt = prefix + " " + " ".join(rng.choices(words, k=size-length(prefix)))
            if length(prompt) != size:
                raise ValueError("Rendered token count mismatch")
            group.append(prompt)
        result.append(group)
    return result


async def probe():
    group = prompts((ROOT/"preflight/model-snapshot.txt").read_text().strip())
    async with aiohttp.ClientSession() as client:
        async with client.get(URL+"/server_info?config_format=json") as response:
            info = await response.json()
            scheduler = info["vllm_config"]["scheduler_config"]
            log([scheduler[k] for k in ("max_num_seqs", "max_num_batched_tokens")])
        for i in range(3):
            row = await request(client, group[i][0], i, clock())
            log({k:v for k,v in row.items() if k != "chunks"})
            log(len(row["chunks"]))


from local_vllm_campaign import managed_server

DEFAULT = (256, 2048)


@asynccontextmanager
async def serve(client, name, limits):
    log(f"starting {name} {limits}")
    os.environ["SLOKERN_SCHEDULER_DEFAULTS"] = str(int(limits == DEFAULT))
    directory = ROOT/name
    directory.mkdir()
    async with managed_server(directory/"server", limits if limits != DEFAULT else (4, 1024)):
        async with client.get(URL+"/server_info?config_format=json") as response:
            info = await response.json()
            log(scheduler_readback(info, limits))
            (directory/"effective.json").write_text(json.dumps(info["vllm_config"]["scheduler_config"]))
        yield


async def trial(client, group, name, limits, i, rate, seconds, deadline, minimum=20):
    path = ROOT/(name+".json")
    if path.exists():
        raise FileExistsError(path)
    before = await gpu()
    if not before["ac_online"] or Path("/sys/firmware/acpi/platform_profile").read_text().strip() != "performance":
        raise RuntimeError("Power conditions changed")
    duration = min(seconds, deadline-clock()-12)
    if duration < 8:
        raise TimeoutError("insufficient measurement budget")
    log(f"{name} offered={rate:.3f}/s window={duration:.1f}s")
    start = clock()
    count = math.floor(rate*duration)
    tasks = [asyncio.create_task(request(client, group[i][j%len(group[i])], i, start+j/rate))
             for j in range(count)]
    done, pending = await asyncio.wait(tasks, timeout=duration+11)
    for task in pending:
        task.cancel()
    rows = await asyncio.gather(*tasks, return_exceptions=True)
    rows = [r if isinstance(r, dict) else dict(error=type(r).__name__) for r in rows]
    elapsed = max(count/rate, clock()-start)
    result = quantify(rows, elapsed, PROFILES[i][2], minimum)
    result.update(name=name, limits=limits, profile=i, offered=rate, start=start, before=before, after=await gpu())
    if pending or not result["after"]["ac_online"]:
        result["verdict"] = "INCONCLUSIVE"
    path.write_text(json.dumps(dict(summary=result, requests=rows)))
    log(result)
    if pending:
        log(f"Drain cutoff {name}: preserving inconclusive result and checking engine recovery")
        await asyncio.sleep(3)
        async with client.get(URL+"/health") as health:
            health.raise_for_status()
    if not result["successes"] and all("Timeout" not in r.get("error", "") for r in rows):
        raise RuntimeError(f"{name} drain or stream failure")
    return result


def passing(rows):
    return [r for r in rows if r["verdict"] == "FEASIBLE"]


async def study(client, group):
    start = clock()
    rates = {}
    base = {}
    search = {i: [] for i in range(3)}
    winners = {}
    if (ROOT/"rates.json").exists():
        start = json.loads((ROOT/"pilot-0-1.json").read_text())["summary"]["start"] - 60
        rates = {int(k): v for k,v in json.loads((ROOT/"rates.json").read_text()).items()}
        for i in range(3):
            base[i] = [json.loads((ROOT/f"base-{i}-{j}.json").read_text())["summary"] for j in range(3)]
        log("Resume from preserved baseline and rates")
    else:
        await baseline(client, group, start, rates, base)
    if (ROOT/"selection.json").exists():
        await verify(client, json.loads((ROOT/"selection.json").read_text()), start)
        return
    await search_trials(client, group, start, rates, base, search, winners)


async def baseline(client, group, start, rates, base):
    async with serve(client, "default", DEFAULT):
        for i in range(3):
            warm = await request(client, group[i][0], i, clock())
            if "error" in warm:
                raise RuntimeError(warm["error"])
            scale = 4/(warm["end"]-warm["sent"])
            for factor in (1, 2):
                probe_run = await trial(client, group, f"pilot-{i}-{factor}", DEFAULT, i,
                                        scale*factor, 18, start+360, 5)
                if probe_run["verdict"] != "FEASIBLE":
                    break
            anchor = probe_run["rps"]
            rates[i] = [round(anchor*f, 3) for f in (.55, .9, 1.25)]
        log(f"Frozen rates {rates}")
        (ROOT/"rates.json").write_text(json.dumps(rates))
        for i in range(3):
            base[i] = []
            for j, rate in enumerate(rates[i]):
                base[i].append(await trial(client, group, f"base-{i}-{j}", DEFAULT, i, rate, 46, start+900))


async def search_trials(client, group, start, rates, base, search, winners):
    for k, limits in enumerate(CANDIDATES):
        async with serve(client, f"candidate-{k}-retry", limits):
            for i in range(3):
                previous = ROOT/f"screen-{k}-{i}.json"
                if previous.exists():
                    search[i].append(json.loads(previous.read_text())["summary"])
                    continue
                search[i].append(await trial(client, group, f"screen-{k}-{i}", limits, i,
                                             rates[i][1], 42, start+1980))
    for i, rows in search.items():
        feasible = passing(rows)
        if feasible:
            winners[i] = max(feasible, key=lambda r: (r["rps"], -r["ttft"]))["limits"]
    log(f"Selected {winners}")
    for k, limits in enumerate(dict.fromkeys(winners.values())):
        async with serve(client, f"curve-{k}", limits):
            for i, winner in winners.items():
                if limits == winner:
                    for j in (0, 2):
                        search[i].append(await trial(client, group, f"curve-{i}-{j}", limits, i,
                                                     rates[i][j], 35, start+2340))
    selected = {}
    for i in range(3):
        for label, rows in [("default", base[i]), ("tuned", [r for r in search[i] if r["limits"] == winners.get(i)])]:
            if passing(rows):
                selected[f"{label}-{i}"] = max(passing(rows), key=lambda r:r["offered"])
    (ROOT/"selection.json").write_text(json.dumps(selected))
    await verify(client, selected, start)


def normalize(rows):
    return {key: dict(row, limits=tuple(row["limits"])) for key, row in rows.items()}


async def verify(client, selected, start):
    selected = normalize(selected)
    for k, limits in enumerate(dict.fromkeys(r["limits"] for r in selected.values())):
        async with serve(client, f"fresh-{k}", limits):
            for key, row in selected.items():
                if row["limits"] == limits:
                    i = row["profile"]
                    await trial(client, held, "verify-"+key, limits, i, row["offered"], 145, start+3420, 100)
    log(f"Finished in {clock()-start:.1f}s")


async def main():
    global held
    os.environ.update(HF_HUB_OFFLINE="1", SLOKERN_BENCH_CONTEXT="1536")
    data = prompts((ROOT/"preflight/model-snapshot.txt").read_text().strip())
    (ROOT/"prompts.json").write_text(json.dumps(data))
    held = [g[16:] for g in data]
    async with aiohttp.ClientSession() as client:
        async with asyncio.timeout(3600):
            await study(client, [g[:16] for g in data])


if __name__ == "__main__":
    asyncio.run(main())
