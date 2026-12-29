#!/bin/bash
set -eu
L=$(realpath ../local-vllm)
export CUDA_HOME="$L/venv/lib/python3.12/site-packages/nvidia/cu13"
export VIRTUAL_ENV="$L/venv" UV_OFFLINE=1 UV_CACHE_DIR="$L/cache/uv"
export PATH="$L/bootstrap/bin:$L/venv/bin:$CUDA_HOME/bin:$PATH" PYTHONPATH="$PWD/src:$PWD/scripts"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 VLLM_SERVER_DEV_MODE=1 VLLM_USE_FLASHINFER_SAMPLER=0
export HF_HOME="$L/cache/huggingface" VLLM_RPC_BASE_PATH="$L/ipc" XDG_CACHE_HOME="$L/cache"
export TMPDIR="$L/tmp" VLLM_NO_USAGE_STATS=1 DO_NOT_TRACK=1 NO_PROXY=127.0.0.1,localhost
export TRITON_CACHE_DIR="$L/cache/triton" TORCHINDUCTOR_CACHE_DIR="$L/cache/torchinductor"
export CUDA_CACHE_PATH="$L/cache/cuda" FLASHINFER_WORKSPACE_BASE="$L/cache"
exec "$L/venv/bin/python" -u scripts/capacity_run.py "$@"
