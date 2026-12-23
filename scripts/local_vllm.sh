#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
work_dir="$PWD/artifacts/local-vllm"
export TMPDIR="$work_dir/tmp"
export XDG_CACHE_HOME="$work_dir/cache"
export PIP_CACHE_DIR="$XDG_CACHE_HOME/pip"
export UV_CACHE_DIR="$XDG_CACHE_HOME/uv"
export UV_PYTHON_INSTALL_DIR="$work_dir/python"
export UV_HTTP_TIMEOUT=120
export HF_HOME="$XDG_CACHE_HOME/huggingface"
export HF_HUB_CACHE="$HF_HOME/hub"
export HF_HUB_DOWNLOAD_TIMEOUT=60
export VLLM_CACHE_ROOT="$XDG_CACHE_HOME/vllm"
export FLASHINFER_WORKSPACE_BASE="$XDG_CACHE_HOME"
export TRITON_CACHE_DIR="$XDG_CACHE_HOME/triton"
export TORCHINDUCTOR_CACHE_DIR="$XDG_CACHE_HOME/torchinductor"
export CUDA_CACHE_PATH="$XDG_CACHE_HOME/cuda"
mkdir -p "$TMPDIR" "$XDG_CACHE_HOME"

uv_bin="$work_dir/bootstrap/bin/uv"
python_bin="$work_dir/venv/bin/python"
vllm_bin="$work_dir/venv/bin/vllm"
revision=70d244cc86ccca08cf5af4e1e306ecf908b1ad5e
model_name=slokern-qwen3-1.7b
torch_index=https://download-r2.pytorch.org/whl/cu132
torch_wheels=(
  "$torch_index/torch-2.14.0%2Bcu132-cp312-cp312-manylinux_2_28_x86_64.whl#sha256=0b059371a41b7c868589b00ff60a9f72118bc9b3c0bf12e820c06eb2a3aab55b"
  "$torch_index/torchvision-0.29.2%2Bcu132-py3-none-manylinux_2_28_x86_64.whl#sha256=9fd706c86025799e7dfec503513cd92f10081f3b99f1dd69994e2201406b8211"
  "$torch_index/torchaudio-2.11.1%2Bcu132-py3-none-manylinux_2_28_x86_64.whl#sha256=0fe03185cf2f6e0492c622bcce6222b2492646c8e651f98ff3c1b3e8544b1aee"
)

case "${1:-}" in
  setup)
    if [[ ! -x "$uv_bin" ]]; then
      python3 -m venv "$work_dir/bootstrap"
      "$work_dir/bootstrap/bin/python" -m pip install 'uv==0.9.21'
    fi
    if [[ ! -x "$python_bin" ]]; then
      "$uv_bin" venv --python 3.12.12 "$work_dir/venv"
    fi
    if [[ -s "$work_dir/requirements-resolved.txt" ]]; then
      "$uv_bin" pip sync --python "$python_bin" --index-url https://pypi.org/simple "$work_dir/requirements-resolved.txt"
    else
      "$uv_bin" pip install --python "$python_bin" --index-url https://pypi.org/simple \
        'vllm==0.35.0' "${torch_wheels[@]}"
      "$uv_bin" pip freeze --python "$python_bin" > "$work_dir/requirements-resolved.txt"
    fi
    "$uv_bin" pip check --python "$python_bin"
    ;;
  smoke)
    # CUDA 13.2 cannot compile the FlashInfer sampler with this host's GCC 16.
    export VLLM_USE_FLASHINFER_SAMPLER=0
    CUDA_HOME="$("$python_bin" -c 'import sysconfig; from pathlib import Path; print(Path(sysconfig.get_path("purelib")) / "nvidia" / "cu13")')"
    export CUDA_HOME PATH="$work_dir/venv/bin:$CUDA_HOME/bin:$PATH"
    if [[ ! -x "$CUDA_HOME/bin/nvcc" || ! -x "$work_dir/venv/bin/ninja" ]]; then
      echo 'The isolated CUDA compiler or Ninja is missing. Run setup first.' >&2
      exit 1
    fi
    run_dir="$(mktemp -d "$work_dir/smoke.XXXXXXXX")"
    printf 'Evidence directory %s\n' "$run_dir"
    git rev-parse HEAD > "$run_dir/commit.txt"
    cp "$work_dir/requirements-resolved.txt" "$run_dir/requirements-resolved.txt"
    nvidia-smi --query-gpu=name,memory.total,driver_version,compute_cap --format=csv > "$run_dir/gpu.csv"
    "$python_bin" - <<'PY' | tee "$run_dir/cuda-preflight.txt"
from importlib.metadata import version
import torch

print(f"vLLM {version('vllm')}, PyTorch {torch.__version__}, CUDA {torch.version.cuda}", flush=True)
if version("vllm") != "0.35.0" or torch.__version__ != "2.14.0+cu132" or torch.version.cuda != "13.2":
    raise RuntimeError("Unexpected vLLM or PyTorch version")
if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported(including_emulation=False):
    raise RuntimeError("Native CUDA BF16 is unavailable")
value = torch.ones((16, 16), dtype=torch.bfloat16, device="cuda")
result = value @ value
if result.dtype != torch.bfloat16 or result[0, 0].item() != 16:
    raise RuntimeError("CUDA BF16 matrix multiplication produced an unexpected result")
print(f"BF16 matmul passed on {torch.cuda.get_device_name()}")
PY
    "$vllm_bin" serve --help=all > "$run_dir/serve-help.txt"
    launch_args=(
      --revision "$revision" --tokenizer-revision "$revision"
      --served-model-name "$model_name" --host 127.0.0.1 --port 18000
      --dtype bfloat16 --enforce-eager --max-model-len 1024
      --gpu-memory-utilization 0.80 --max-num-seqs 4
      --max-num-batched-tokens 1024 --disable-prefix-caching
    )
    for arg in "${launch_args[@]}"; do
      if [[ "$arg" == --* ]]; then
        if ! grep -Fq -- "$arg" "$run_dir/serve-help.txt"; then
          printf 'Installed vLLM help does not list %s\n' "$arg" >&2
          exit 1
        fi
      fi
    done
    "$python_bin" - "$revision" <<'PY' | tee "$run_dir/model-snapshot.txt"
import sys

from huggingface_hub import snapshot_download

print(snapshot_download(
    "Qwen/Qwen3-1.7B",
    revision=sys.argv[1],
    allow_patterns=["*.safetensors", "*.json", "*.txt", "*.jinja"],
))
PY
    export HF_HUB_OFFLINE=1
    if curl --noproxy '*' --silent --output /dev/null --max-time 2 http://127.0.0.1:18000/health; then
      echo 'Port 18000 already has an HTTP listener' >&2
      exit 1
    fi
    printf '%q ' env "VLLM_USE_FLASHINFER_SAMPLER=$VLLM_USE_FLASHINFER_SAMPLER" \
      "$vllm_bin" serve Qwen/Qwen3-1.7B "${launch_args[@]}" > "$run_dir/launch.txt"
    printf '\n' >> "$run_dir/launch.txt"
    "$vllm_bin" serve Qwen/Qwen3-1.7B "${launch_args[@]}" > "$run_dir/server.log" 2>&1 &
    server_pid=$!
    trap 'kill "$server_pid" 2>/dev/null || true; wait "$server_pid" 2>/dev/null || true' EXIT
    deadline=$((SECONDS + 1200))
    until curl --noproxy '*' --fail --silent --max-time 2 http://127.0.0.1:18000/health >/dev/null; do
      if ! kill -0 "$server_pid" 2>/dev/null || (( SECONDS >= deadline )); then
        tail -n 80 "$run_dir/server.log" >&2
        exit 1
      fi
      sleep 2
    done
    "$python_bin" scripts/local_vllm_smoke.py "$run_dir" "$model_name" | tee "$run_dir/response.json"
    ;;
  *)
    echo "Usage: bash scripts/local_vllm.sh {setup|smoke}" >&2
    exit 2
    ;;
esac
