#!/usr/bin/env bash
# Starts the model server in the background and the platform in the foreground.
set -euo pipefail

: "${FORGE_AUTH_TOKEN:?Set FORGE_AUTH_TOKEN to a long random password in your pod settings}"
MODEL="${FORGE_MODEL_NAME:-Qwen/Qwen3-Coder-30B-A3B-Instruct-FP8}"
MAX_LEN="${FORGE_MAX_MODEL_LEN:-65536}"
export FORGE_MODEL_NAME="$MODEL"
mkdir -p "$FORGE_DATA_DIR"

if [ "${FORGE_SKIP_MODEL:-0}" != "1" ]; then
  echo "Starting vLLM with $MODEL (first start downloads the model; this can take a while)"
  vllm serve "$MODEL" --host 127.0.0.1 --port 8000 \
       --max-model-len "$MAX_LEN" --gpu-memory-utilization "${FORGE_GPU_UTIL:-0.90}" \
       ${FORGE_VLLM_ARGS:-} > "$FORGE_DATA_DIR/vllm.log" 2>&1 &
fi

cd /app/backend
exec python3 -m forge
