"""Allowlisted vLLM readback. Never persist the server's environment dump."""


def engine_settings(info: dict) -> dict:
    cfg = info["vllm_config"]
    model, sched, cache = (cfg[k] for k in ("model_config", "scheduler_config", "cache_config"))
    result = {
        "max_model_len": model["max_model_len"], "dtype": model["dtype"],
        "enforce_eager": model["enforce_eager"],
        "gpu_memory_utilization": cache["gpu_memory_utilization"],
        "enable_prefix_caching": cache["enable_prefix_caching"],
        **{key: sched[key] for key in (
            "max_num_seqs", "max_num_batched_tokens", "enable_chunked_prefill",
            "async_scheduling", "max_num_queued_reqs", "max_num_active_seqs",
            "max_num_scheduled_tokens",
        )},
    }
    if type(result["enforce_eager"]) is not bool:
        raise ValueError("missing execution mode")
    for key in ("max_num_seqs", "max_num_batched_tokens", "max_model_len"):
        if type(result[key]) is not int or result[key] <= 0:
            raise ValueError("invalid scheduler or model limit")
    result["execution_mode"] = "enforce_eager" if result["enforce_eager"] else "non_eager"
    for opt_key in ("scheduling_policy", "long_prefill_token_threshold", "max_num_partial_prefills", "stream_interval"):
        if opt_key in sched:
            result[opt_key] = sched[opt_key]
    comp = cfg.get("compilation_config") or {}
    if isinstance(comp, dict):
        for comp_key in ("mode", "cudagraph_mode", "cudagraph_capture_sizes", "max_cudagraph_capture_size"):
            if comp_key in comp:
                result[f"compilation_{comp_key}"] = comp[comp_key]
    attn = cfg.get("attention_config") or {}
    if isinstance(attn, dict) and "backend" in attn:
        result["attention_backend"] = attn["backend"]
    return result
