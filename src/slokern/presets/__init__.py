"""
Purpose: Bundled vLLM serving presets and hardware/workload mismatch checks.
Owner: Rajdeep
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib import resources
from typing import Any


PINNED_VLLM_VERSION = "0.35.0"
DEFAULT_PRESET_NAME = "rtx5060-qwen3-1.7b-512-64"


@dataclass(frozen=True)
class Preset:
    name: str
    aliases: tuple[str, ...]
    description: str
    model: str
    model_revision: str
    served_model_name: str
    dtype: str
    max_model_len: int
    gpu_memory_utilization: float
    max_num_seqs: int
    max_num_batched_tokens: int
    enforce_eager: bool
    disable_prefix_caching: bool
    attention_backend: str | None
    long_prefill_token_threshold: int | None
    async_scheduling: bool | None
    validated_on: dict[str, Any]
    default_slo: dict[str, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "aliases": list(self.aliases),
            "description": self.description,
            "model": self.model,
            "model_revision": self.model_revision,
            "served_model_name": self.served_model_name,
            "dtype": self.dtype,
            "max_model_len": self.max_model_len,
            "gpu_memory_utilization": self.gpu_memory_utilization,
            "max_num_seqs": self.max_num_seqs,
            "max_num_batched_tokens": self.max_num_batched_tokens,
            "enforce_eager": self.enforce_eager,
            "disable_prefix_caching": self.disable_prefix_caching,
            "attention_backend": self.attention_backend,
            "long_prefill_token_threshold": self.long_prefill_token_threshold,
            "async_scheduling": self.async_scheduling,
            "validated_on": dict(self.validated_on),
            "default_slo": dict(self.default_slo),
        }


def _load_raw() -> dict[str, Any]:
    data_text = resources.files("slokern.presets").joinpath("presets.json").read_text(encoding="utf-8")
    return json.loads(data_text)


def load_presets() -> dict[str, Preset]:
    raw = _load_raw()
    presets: dict[str, Preset] = {}
    for name, cfg in raw["presets"].items():
        presets[name] = Preset(
            name=cfg["name"],
            aliases=tuple(cfg.get("aliases") or ()),
            description=cfg["description"],
            model=cfg["model"],
            model_revision=cfg["model_revision"],
            served_model_name=cfg["served_model_name"],
            dtype=cfg["dtype"],
            max_model_len=int(cfg["max_model_len"]),
            gpu_memory_utilization=float(cfg["gpu_memory_utilization"]),
            max_num_seqs=int(cfg["max_num_seqs"]),
            max_num_batched_tokens=int(cfg["max_num_batched_tokens"]),
            enforce_eager=bool(cfg["enforce_eager"]),
            disable_prefix_caching=bool(cfg["disable_prefix_caching"]),
            attention_backend=cfg.get("attention_backend"),
            long_prefill_token_threshold=(
                int(cfg["long_prefill_token_threshold"])
                if cfg.get("long_prefill_token_threshold") is not None
                else None
            ),
            async_scheduling=(
                bool(cfg["async_scheduling"])
                if cfg.get("async_scheduling") is not None
                else None
            ),
            validated_on=dict(cfg["validated_on"]),
            default_slo={k: float(v) for k, v in cfg["default_slo"].items()},
        )
    return presets


def get_preset(name: str) -> Preset:
    presets = load_presets()
    normalized = name.strip().lower()
    if normalized in presets:
        return presets[normalized]
    for preset in presets.values():
        if normalized in [alias.lower() for alias in preset.aliases]:
            return preset
    valid = ", ".join(sorted(presets))
    raise KeyError(f"Unknown preset '{name}'. Available presets: {valid} (aliases: base, tuned, best)")


def check_preset_match(
    preset: Preset,
    *,
    gpu_name: str | None = None,
    model: str | None = None,
    prompt_tokens: int | None = None,
    output_tokens: int | None = None,
    vllm_version: str | None = None,
) -> list[str]:
    """Return explicit warning strings whenever the environment differs from validated preset targets."""
    warnings: list[str] = []
    target = preset.validated_on
    target_gpu = str(target.get("gpu_substring", ""))
    if gpu_name is None:
        warnings.append(
            f"GPU not detected; preset '{preset.name}' was tuned only for '{target_gpu}' "
            f"({target.get('model')}, {target.get('prompt_tokens')}/{target.get('output_tokens')}). "
            "Run your own benchmark before relying on these settings."
        )
    elif target_gpu and target_gpu.lower() not in gpu_name.lower():
        warnings.append(
            f"Preset '{preset.name}' was tuned for '{target_gpu}', not '{gpu_name}'. "
            "Performance and VRAM headroom may differ significantly — run `slokern bench` to benchmark this GPU."
        )

    target_model = str(target.get("model", ""))
    if model is not None and target_model and model.strip() != target_model:
        warnings.append(
            f"Preset '{preset.name}' was tuned for model '{target_model}', not '{model}'. "
            "Re-benchmark for this model before trusting throughput or SLO margins."
        )

    t_in = target.get("prompt_tokens")
    t_out = target.get("output_tokens")
    if (prompt_tokens is not None and prompt_tokens != t_in) or (
        output_tokens is not None and output_tokens != t_out
    ):
        warnings.append(
            f"Preset '{preset.name}' was tuned for {t_in}/{t_out} tokens, "
            f"not {prompt_tokens}/{output_tokens}. "
            "Chunk thresholds (`long_prefill_token_threshold`) are workload-specific — run `slokern bench` to retune."
        )

    target_vllm = str(target.get("vllm_version", PINNED_VLLM_VERSION))
    if vllm_version is not None and vllm_version != target_vllm:
        warnings.append(
            f"Preset '{preset.name}' targets vLLM {target_vllm}, but found {vllm_version}. "
            "Kernel dispatch and flags may differ."
        )

    return warnings


def build_vllm_command(
    preset: Preset,
    *,
    python_executable: str,
    host: str = "127.0.0.1",
    port: int = 8000,
    model_override: str | None = None,
    served_model_name: str | None = None,
    max_model_len: int | None = None,
    gpu_memory_utilization: float | None = None,
    max_num_seqs: int | None = None,
    max_num_batched_tokens: int | None = None,
    enforce_eager: bool | None = None,
    attention_backend: str | None = None,
    long_prefill_token_threshold: int | None = None,
    async_scheduling: bool | None = None,
    use_revision: bool = True,
) -> list[str]:
    model_arg = model_override or preset.model
    served = served_model_name or preset.served_model_name
    eager = preset.enforce_eager if enforce_eager is None else enforce_eager
    attn = preset.attention_backend if attention_backend is None else attention_backend
    lptt = (
        preset.long_prefill_token_threshold
        if long_prefill_token_threshold is None
        else long_prefill_token_threshold
    )
    async_sched = preset.async_scheduling if async_scheduling is None else async_scheduling

    cmd = [
        python_executable,
        "-m",
        "vllm.entrypoints.cli.main",
        "serve",
        model_arg,
    ]
    if use_revision and not model_override:
        cmd.extend(["--revision", preset.model_revision, "--tokenizer-revision", preset.model_revision])
    cmd.extend([
        "--served-model-name", served,
        "--host", host,
        "--port", str(port),
        "--dtype", preset.dtype,
        "--max-model-len", str(preset.max_model_len if max_model_len is None else max_model_len),
        "--gpu-memory-utilization",
        f"{preset.gpu_memory_utilization if gpu_memory_utilization is None else gpu_memory_utilization:.2f}",
        "--max-num-seqs", str(preset.max_num_seqs if max_num_seqs is None else max_num_seqs),
        "--max-num-batched-tokens",
        str(preset.max_num_batched_tokens if max_num_batched_tokens is None else max_num_batched_tokens),
    ])
    cmd.append("--enforce-eager" if eager else "--no-enforce-eager")
    if preset.disable_prefix_caching:
        cmd.append("--disable-prefix-caching")
    if attn:
        cmd.extend(["--attention-backend", attn])
    if lptt is not None and lptt > 0:
        cmd.extend(["--long-prefill-token-threshold", str(lptt)])
    if async_sched is True:
        cmd.append("--async-scheduling")
    elif async_sched is False:
        cmd.append("--no-async-scheduling")
    return cmd
