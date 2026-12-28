"""Explicit offline launch for the laptop experiment. Never invoked by the adapter."""

import argparse
import os
import shlex
import sys
from importlib.metadata import version
from pathlib import Path

REVISION = "70d244cc86ccca08cf5af4e1e306ecf908b1ad5e"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--serve", action="store_true", help="Start local GPU serving (default: print only)")
    parser.add_argument("--eight-seqs", action="store_true", help="Allow eight running sequences")
    parser.add_argument("--cap-inflight", action="store_true", help="Reject arrivals above eight in flight")
    return parser


def _command(*, eight_seqs: bool, cap_inflight: bool) -> list[str]:
    args = [
        sys.executable, "-m", "vllm.entrypoints.cli.main", "serve", "Qwen/Qwen3-1.7B",
        "--revision", REVISION, "--tokenizer-revision", REVISION,
        "--served-model-name", "slokern-qwen3-1.7b", "--host", "127.0.0.1", "--port", "8000",
        "--dtype", "bfloat16", "--enforce-eager", "--max-model-len", "1024",
        "--gpu-memory-utilization", "0.80", "--max-num-seqs", "8" if eight_seqs else "4",
        "--max-num-batched-tokens", "1024", "--disable-prefix-caching",
    ]
    if cap_inflight:
        args.extend(["--max-num-queued-reqs", "8"])
    return args


def main() -> None:
    parser = _parser()
    opts = parser.parse_args()
    command = _command(eight_seqs=opts.eight_seqs, cap_inflight=opts.cap_inflight)
    print(shlex.join(command), flush=True)
    if not opts.serve:
        return

    cache = Path(sys.prefix).parent / "cache"
    hub = cache / "huggingface" / "hub"
    snapshot = hub / "models--Qwen--Qwen3-1.7B" / "snapshots" / REVISION
    if not (snapshot / "config.json").is_file() or not any(snapshot.glob("*.safetensors")):
        parser.error("Missing pinned snapshot in the local-vllm workspace cache")
    if version("vllm") != "0.35.0":
        parser.error("This profile requires the local vLLM 0.35.0 environment")

    env = dict(
        os.environ,
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_CACHE=str(hub),
        HF_HOME=str(hub.parent),
        VLLM_NO_USAGE_STATS="1",
        VLLM_USE_FLASHINFER_SAMPLER="0",
        XDG_CACHE_HOME=str(cache),
    )
    os.execve(sys.executable, command, env)


if __name__ == "__main__":
    main()
