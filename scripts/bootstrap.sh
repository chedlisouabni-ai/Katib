#!/usr/bin/env bash
# One-command local setup for Debian/Ubuntu. No sudo, no system packages.
#   bash scripts/bootstrap.sh            # auto-detects an NVIDIA GPU
#   KATIB_GPU=0 bash scripts/bootstrap.sh  # force the CPU-only install
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

step() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

if command -v uv >/dev/null 2>&1; then
  UV="$(command -v uv)"
else
  if [ ! -x ".tools/uv/uv" ]; then
    step "Installing uv locally in .tools/uv"
    mkdir -p .tools
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$ROOT/.tools/uv" UV_NO_MODIFY_PATH=1 sh
  fi
  UV="$ROOT/.tools/uv/uv"
fi

if [ -d ".venv" ] && [ ! -x ".venv/bin/python" ]; then
  # A .venv made on Windows (synced folder) cannot run here: keep it aside, delete nothing.
  aside=".venv-autre-systeme-$(date +%Y%m%d-%H%M%S)"
  echo "The .venv folder was not made on Linux: renamed to $aside." >&2
  mv .venv "$aside"
fi
if [ ! -x ".venv/bin/python" ]; then
  step "Creating the Python 3.12 environment (.venv)"
  "$UV" venv --python 3.12 .venv
fi

EXTRAS="ui,export,dev"
GPU="${KATIB_GPU:-auto}"
if [ "$GPU" = "auto" ]; then
  if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then GPU=1; else GPU=0; fi
fi
if [ "$GPU" = "1" ]; then
  EXTRAS="$EXTRAS,gpu"
  echo "NVIDIA GPU detected: installing the CUDA 12 runtime libraries (cuBLAS, cuDNN) inside .venv."
fi

step "Installing Python dependencies ($EXTRAS)"
"$UV" pip install --python .venv/bin/python -e ".[${EXTRAS}]"

step "Downloading the Kokoro voice model (one time, ~340 MB)"
if ! .venv/bin/python scripts/download_kokoro.py; then
  echo "Kokoro download failed: briefs will be text-only until you rerun scripts/download_kokoro.py." >&2
fi

step "Preparing the Whisper model (one time, ~1.6 GB)"
if ! .venv/bin/python scripts/download_whisper.py; then
  echo "Whisper download failed: rerun .venv/bin/python scripts/download_whisper.py (Katib never downloads while processing a meeting)." >&2
fi

step "Starting Ollama and checking the model"
if ! bash scripts/start_ollama.sh; then
  echo "Ollama is not ready: Katib still works with rule-based extraction (lower recall)." >&2
fi

if command -v npm >/dev/null 2>&1; then
  step "Building the web interface"
  bash scripts/build_web.sh || echo "Web build failed: the API still runs; see the message above." >&2
else
  echo "Node.js/npm not found: install Node.js 20+ and run bash scripts/build_web.sh for the web interface." >&2
fi

step "Checking the installation"
.venv/bin/katib doctor || true

cat <<'MSG'

Setup complete. Next:
  .venv/bin/katib demo --fast     # 1-minute smoke test
  .venv/bin/katib ui --open       # web interface on http://127.0.0.1:7860
MSG
