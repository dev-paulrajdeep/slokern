"""Local 512/64 workload. Uses only installed benchmark-environment dependencies."""
import asyncio
import gc
import json
import time
from pathlib import Path

from slokern.core.metrics.capacity import decode, score

URL = "http://127.0.0.1:18021"
POLICY = json.loads(Path("experiments/protocols/qwen3-capacity-v2.json").read_text())
clock = time.monotonic


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


async def request(session, prompt, index, due):
    import aiohttp
    delay = due - clock()
    if delay > 0:
        await asyncio.sleep(delay)
    payload = dict(model="slokern-qwen3-1.7b", messages=[dict(role="user", content=prompt)],
                   temperature=0, max_tokens=64, min_tokens=64, ignore_eos=True, stream=True,
                   chat_template_kwargs={"enable_thinking": False}, return_token_ids=True,
                   stream_options={"include_usage": True})
    events = []
    row = dict(index=index, due=due, sent=max(due, clock()), status=None, error=None)
    try:
        async with session.post(URL+"/v1/chat/completions", json=payload,
                                timeout=POLICY["deadline_s"], allow_redirects=False) as response:
            row["status"] = response.status
            if response.status != 200:
                raise ValueError("HTTP error")
            async for line in response.content:
                stamp = clock()
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    events.append((stamp, "[DONE]"))
                    break
                event = json.loads(data)
                events.append((stamp, event))
                if event.get("usage"):
                    row["usage"] = event["usage"]
            row["end"] = clock()
            row["groups"] = decode(events, 512, 64)
    except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, KeyError, AttributeError) as exc:
        row["error"] = type(exc).__name__
        row["events"] = events
    row.setdefault("end", clock())
    return row


async def window(session, prompts, path, count, rate, *, sweep=True, warm=False, bounded=False):
    path.mkdir()
    gc.collect()
    gc_before = [s["collections"] for s in gc.get_stats()]
    start = clock() + .25
    save(path/"schedule.json", dict(count=count, rate=rate, start=start, sweep=sweep, warm=warm))
    pending = set()
    with (path/"requests.jsonl").open("x") as trace:
        async def one(i, due):
            row = await request(session, prompts[i % len(prompts)], i, due)
            row["run_id"] = path.parent.name + "-" + path.name
            trace.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
            trace.flush()
        try:
            for i in range(count):
                due = start + i / rate
                delay = due - clock()
                if delay > 0:
                    await asyncio.sleep(delay)
                if bounded and len(pending) >= 128:
                    done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                # Reap finished tasks eagerly so pending stays proportional to concurrency.
                if pending:
                    done = {t for t in pending if t.done()}
                    if done:
                        pending -= done
                        for task in done:
                            task.result()
                pending.add(asyncio.create_task(one(i, due)))
            await asyncio.gather(*pending)
            await asyncio.sleep(max(0, start + count/rate - clock()))
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
    gc_after = [s["collections"] for s in gc.get_stats()]
    gc_delta = {f"gen{idx}": gc_after[idx] - gc_before[idx] for idx in range(len(gc_after))}
    save(path/"gc.json", dict(collections_delta=gc_delta))
    with (path/"requests.jsonl").open() as trace:
        rows = [json.loads(line) for line in trace]
    result = score(rows, rate, count, POLICY, sweep=sweep)
    save(path/"metrics.json", result)
    if warm and result["errors"]:
        raise RuntimeError("warmup failed")
    return result
