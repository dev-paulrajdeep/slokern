#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
work_dir="$PWD/artifacts/local-vllm"
export TMPDIR="$work_dir/tmp"
export XDG_CACHE_HOME="${SLOKERN_LOCAL_CACHE_DIR:-$work_dir/cache}"
export PIP_CACHE_DIR="$XDG_CACHE_HOME/pip"
export UV_CACHE_DIR="$XDG_CACHE_HOME/uv"
export UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-$work_dir/python}"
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

uv_bin="${SLOKERN_LOCAL_UV:-$work_dir/bootstrap/bin/uv}"
python_bin="$work_dir/venv/bin/python"
vllm_bin="$work_dir/venv/bin/vllm"
revision=70d244cc86ccca08cf5af4e1e306ecf908b1ad5e
model_name=slokern-qwen3-1.7b
requirements="experiments/configs/local_vllm_requirements.txt"

case "${1:-}" in
  setup)
    if [[ ! -x "$uv_bin" ]]; then
      python3 -m venv "$work_dir/bootstrap"
      "$work_dir/bootstrap/bin/python" -m pip install 'uv==0.9.21'
    fi
    if [[ ! -x "$python_bin" ]]; then
      "$uv_bin" venv --python 3.12.12 "$work_dir/venv"
    fi
    if [[ "$("$uv_bin" --version | awk '{print $2}')" != 0.9.21 ]]; then
      echo 'Expected uv 0.9.21' >&2
      exit 1
    fi
    install_requirements="$requirements"
    if [[ -n "${SLOKERN_LOCAL_WHEELHOUSE:-}" ]]; then
      # Substitute only the three direct URL wheels after checking their pinned hashes.
      install_requirements="$work_dir/requirements-local.txt"
      "$python_bin" - "$requirements" "$SLOKERN_LOCAL_WHEELHOUSE" "$install_requirements" <<'PY'
import hashlib
from pathlib import Path
import sys
from urllib.parse import unquote, urlsplit

source, wheels, output = map(Path, sys.argv[1:])
lines = []
for line in source.read_text().splitlines():
    if " @ https://" in line:
        package, url = line.split(" @ ", 1)
        parsed = urlsplit(url)
        wheel = (wheels / unquote(Path(parsed.path).name)).resolve(strict=True)
        with wheel.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if parsed.fragment != f"sha256={digest}":
            raise RuntimeError(f"Pinned local wheel checksum mismatch for {package}")
        line = f"{package} @ {wheel.as_uri()}#{parsed.fragment}"
    lines.append(line)
output.write_text("\n".join(lines) + "\n")
PY
    fi
    "$uv_bin" pip sync --python "$python_bin" --index-url https://pypi.org/simple "$install_requirements"
    "$uv_bin" pip check --python "$python_bin"
    cp "$requirements" "$work_dir/requirements-resolved.txt"
    ;;
  smoke|baseline)
    # CUDA 13.2 cannot compile the FlashInfer sampler with this host's GCC 16.
    export VLLM_USE_FLASHINFER_SAMPLER=0
    # ZMQ uses a UUID socket name within the Linux 107-byte pathname limit.
    export VLLM_RPC_BASE_PATH="${SLOKERN_LOCAL_IPC_DIR:-$(dirname "$XDG_CACHE_HOME")/ipc}"
    mkdir -p "$VLLM_RPC_BASE_PATH"
    if (( $(printf '%s' "$VLLM_RPC_BASE_PATH" | wc -c) > 70 )); then
      echo 'Set SLOKERN_LOCAL_IPC_DIR to a shorter workspace path for vLLM IPC' >&2
      exit 1
    fi
    CUDA_HOME="$("$python_bin" -c 'import sysconfig; from pathlib import Path; print(Path(sysconfig.get_path("purelib")) / "nvidia" / "cu13")')"
    export CUDA_HOME VIRTUAL_ENV="$work_dir/venv"
    export PATH="$VIRTUAL_ENV/bin:$(dirname "$uv_bin"):$CUDA_HOME/bin:$PATH"
    if [[ ! -x "$CUDA_HOME/bin/nvcc" || ! -x "$work_dir/venv/bin/ninja" ]]; then
      echo 'The isolated CUDA compiler or Ninja is missing. Run setup first.' >&2
      exit 1
    fi
    port=18000
    max_seqs="${3:-4}"
    max_batched="${4:-1024}"
    if [[ ! "$max_seqs" =~ ^(2|4|8)$ || ! "$max_batched" =~ ^(512|1024|2048)$ ]]; then
      echo 'Scheduler limits outside the local campaign envelope' >&2
      exit 1
    fi
    if [[ "$1" == baseline ]]; then
      port=8000
      export VLLM_SERVER_DEV_MODE=1
    fi
    run_dir="${2:-}"
    if [[ -z "$run_dir" ]]; then
      run_dir="$(mktemp -d "$work_dir/$1.XXXXXXXX")"
    else
      mkdir "$run_dir"
    fi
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
    help_path="$work_dir/serve-help-v0.35.0.txt"
    if [[ ! -s "$help_path" ]]; then
      "$vllm_bin" serve --help=all > "$run_dir/serve-help.txt"
      cp "$run_dir/serve-help.txt" "$help_path"
    else
      cp "$help_path" "$run_dir/serve-help.txt"
    fi
    launch_args=(
      --revision "$revision" --tokenizer-revision "$revision"
      --served-model-name "$model_name" --host 127.0.0.1 --port "$port"
      --dtype bfloat16 --enforce-eager --max-model-len "${SLOKERN_BENCH_CONTEXT:-1024}"
      --gpu-memory-utilization 0.80 --max-num-seqs "$max_seqs"
      --max-num-batched-tokens "$max_batched" --disable-prefix-caching
    )
    if [[ "${SLOKERN_SCHEDULER_DEFAULTS:-0}" == 1 ]]; then
      launch_args=("${launch_args[@]:0:${#launch_args[@]}-5}" --disable-prefix-caching)
    fi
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
    if curl --noproxy '*' --silent --output /dev/null --max-time 2 "http://127.0.0.1:$port/health"; then
      printf 'Port %s already has an HTTP listener\n' "$port" >&2
      exit 1
    fi
    printf '%q ' env "VLLM_USE_FLASHINFER_SAMPLER=$VLLM_USE_FLASHINFER_SAMPLER" \
      "VLLM_SERVER_DEV_MODE=${VLLM_SERVER_DEV_MODE:-0}" "HF_HUB_OFFLINE=$HF_HUB_OFFLINE" \
      "VLLM_RPC_BASE_PATH=$VLLM_RPC_BASE_PATH" \
      "$vllm_bin" serve Qwen/Qwen3-1.7B "${launch_args[@]}" > "$run_dir/launch.txt"
    printf '\n' >> "$run_dir/launch.txt"
    "$vllm_bin" serve Qwen/Qwen3-1.7B "${launch_args[@]}" > "$run_dir/server.log" 2>&1 &
    server_pid=$!
    trap 'kill "$server_pid" 2>/dev/null || true; wait "$server_pid" 2>/dev/null || true' EXIT
    trap 'exit 143' TERM INT
    deadline=$((SECONDS + 1200))
    until curl --noproxy '*' --fail --silent --max-time 2 "http://127.0.0.1:$port/health" >/dev/null; do
      if ! kill -0 "$server_pid" 2>/dev/null || (( SECONDS >= deadline )); then
        tail -n 80 "$run_dir/server.log" >&2
        exit 1
      fi
      sleep 2
    done
    if [[ "$1" == baseline ]]; then
      printf '%s\n' "$server_pid" > "$run_dir/server.pid"
      wait "$server_pid"
    else
      "$python_bin" scripts/local_vllm_smoke.py "$run_dir" "$model_name" | tee "$run_dir/response.json"
    fi
    ;;
  phase2)
    if [[ ! -s "$work_dir/requirements-resolved.txt" ]]; then
      bash "$0" setup
    fi
    campaign_dir="$(mktemp -d "$work_dir/phase2.XXXXXXXX")"
    bash "$0" baseline "$campaign_dir/server" &
    launcher_pid=$!
    trap 'kill "$launcher_pid" 2>/dev/null || true; wait "$launcher_pid" 2>/dev/null || true' EXIT
    trap 'exit 143' TERM INT
    deadline=$((SECONDS + 1800))
    until [[ -s "$campaign_dir/server/server.pid" ]]; do
      if ! kill -0 "$launcher_pid" 2>/dev/null || (( SECONDS >= deadline )); then
        echo 'Baseline server did not become ready' >&2
        exit 1
      fi
      sleep 2
    done
    PYTHONPATH=src "$python_bin" scripts/local_vllm_benchmark.py "$campaign_dir/server" "$campaign_dir/runs"
    PYTHONPATH=src "$python_bin" scripts/local_vllm_report.py "$campaign_dir/runs" --output "$campaign_dir/REPORT.md"
    printf 'Phase 2 report %s\n' "$campaign_dir/REPORT.md"
    ;;
  phase3)
    if [[ ! -s "$work_dir/requirements-resolved.txt" ]]; then
      bash "$0" setup
    fi
    campaign_dir="${SLOKERN_PHASE3_RUN_DIR:-$(mktemp -d "$work_dir/phase3.XXXXXXXX")}"
    printf 'Phase 3 evidence directory %s\n' "$campaign_dir"
    shift
    PYTHONPATH=src "$python_bin" scripts/local_vllm_campaign.py "$campaign_dir" "$@"
    ;;
  *)
    echo "Usage: bash scripts/local_vllm.sh {setup|smoke|baseline|phase2|phase3 [--dry-run]}" >&2
    exit 2
    ;;
esac
