"""Qwen3 capacity v2. Monotonic seconds throughout. No legacy metric reinterpretation."""

import math
from statistics import mean

from slokern.core.metrics.percentiles import calculate_percentiles


def decode(events, inputs, outputs):
    """Validate token-ID groups and final usage, including the terminal SSE marker."""
    if not events or events[-1][1] != "[DONE]":
        raise ValueError("incomplete stream")
    groups = []
    usage = None
    finished = False
    for stamp, event in events[:-1]:
        if not isinstance(event, dict) or event.get("error"):
            raise ValueError("invalid SSE event")
        if event.get("usage"):
            usage = event["usage"]
        for choice in event.get("choices", []):
            if finished or choice["index"] != 0:
                raise ValueError("unexpected choice")
            delta = choice.get("delta", {})
            if delta.get("reasoning") or delta.get("reasoning_content"):
                raise ValueError("reasoning enabled")
            ids = choice.get("token_ids") or []
            if not isinstance(ids, list) or any(type(i) is not int or i < 0 for i in ids):
                raise ValueError("invalid token IDs")
            if ids:
                groups.append((stamp, ids))
            finished = choice.get("finish_reason") in ("stop", "length")
    if not finished or not groups or not usage or (
        usage.get("prompt_tokens") != inputs or usage.get("completion_tokens") != outputs
        or sum(len(ids) for _, ids in groups) != outputs
    ):
        raise ValueError("usage or token-ID mismatch")
    return groups


def score(rows, rate, count, policy, *, sweep):
    """Use all offered slots, including failures in the denominator and drain."""
    if not math.isfinite(rate) or rate <= 0 or not rows or len(rows) != count:
        raise ValueError("incomplete schedule")
    ordered = sorted(rows, key=lambda r: r["index"])
    start = ordered[0]["due"]
    ttft, e2e, itl, lag = [], [], [], []
    grouped = timely = 0
    slo = policy["slo"]
    for i, row in enumerate(ordered):
        due, sent, end = row["due"], row["sent"], row["end"]
        if (row["index"] != i or not all(map(math.isfinite, (due, sent, end)))
                or abs(due - start - i / rate) > 1e-5 or not due <= sent <= end):
            raise ValueError("invalid schedule or clock order")
        lag.append((sent - due) * 1000)
        if row["error"] or row["status"] != 200:
            continue
        groups = row["groups"]
        if (not groups or sum(len(ids) for _, ids in groups) != policy["output_tokens"]
                or row["usage"]["prompt_tokens"] != policy["input_tokens"]
                or row["usage"]["completion_tokens"] != policy["output_tokens"]):
            raise ValueError("unvalidated success")
        times = [stamp for stamp, _ in groups]
        if times != sorted(times) or not all(sent <= t <= end for t in times):
            raise ValueError("invalid token times")
        ttft.append((times[0] - due) * 1000)
        e2e.append((end - due) * 1000)
        timely += ttft[-1] <= slo["ttft_p95_ms"] and e2e[-1] <= slo["e2e_p95_ms"]
        if any(len(ids) != 1 for _, ids in groups):
            grouped += 1
        else:
            itl.extend((b - a) * 1000 for a, b in zip(times, times[1:]))

    duration = max(count / rate, max(r["end"] for r in rows) - start)
    good = len(ttft)
    achieved = good / duration
    errors = count - good
    t95 = calculate_percentiles(ttft).p95
    e95 = calculate_percentiles(e2e).p95
    lag95 = calculate_percentiles(lag).p95
    failures = []
    if errors / count > slo["error_fraction"]:
        failures.append("errors")
    if t95 is not None and t95 > slo["ttft_p95_ms"]:
        failures.append("TTFT")
    if e95 is not None and e95 > slo["e2e_p95_ms"]:
        failures.append("E2E")
    if sweep and achieved < rate * slo["sweep_delivery_fraction"]:
        failures.append("delivery")
    verdict = "INFEASIBLE" if failures else "FEASIBLE"
    if lag95 > policy["max_dispatch_p95_ms"] or mean(lag) > 10:
        verdict = "INCONCLUSIVE"
        failures.append("client lag")
    return dict(offered_rps=rate, count=count, seconds=duration, achieved_rps=achieved,
                timely_rps=timely / duration, ttft_p95_ms=t95, e2e_p95_ms=e95,
                itl_p95_ms=None if grouped else calculate_percentiles(itl).p95,
                grouped_requests=grouped, errors=errors, error_fraction=errors / count,
                lag_p95_ms=lag95, lag_max_ms=max(lag), sweep=sweep,
                verdict=verdict, reasons=failures)
