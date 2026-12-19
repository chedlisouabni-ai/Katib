#!/usr/bin/env bash
# Start a local Ollama server (127.0.0.1 only) and make sure the model is present.
# No sudo: reuses an `ollama` on PATH, ~/.local/ollama, or downloads one into .tools/ollama.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODEL="${KATIB_LLM_MODEL:-qwen2.5:7b-instruct}"
OLLAMA_URL="${KATIB_LLM_URL:-http://127.0.0.1:11434}"

find_ollama() {
  for c in "$(command -v ollama 2>/dev/null || true)" "$HOME/.local/ollama/bin/ollama" "$ROOT/.tools/ollama/bin/ollama"; do
    if [ -n "$c" ] && [ -x "$c" ]; then echo "$c"; return 0; fi
  done
  return 1
}

if ! OLLAMA_BIN="$(find_ollama)"; then
  echo "Ollama is not installed. Downloading a local copy into .tools/ollama…"
  mkdir -p "$ROOT/.tools/ollama" "$ROOT/data/downloads"
  ASSET_URL="$(curl -sSL https://api.github.com/repos/ollama/ollama/releases/latest \
    | python3 -c 'import sys,json; d=json.load(sys.stdin); print(next(a["browser_download_url"] for a in d["assets"] if a["name"]=="ollama-linux-amd64.tar.zst"))')"
  curl -L --fail --progress-bar "$ASSET_URL" -o "$ROOT/data/downloads/ollama.tar.zst"
  tar --zstd -xf "$ROOT/data/downloads/ollama.tar.zst" -C "$ROOT/.tools/ollama"
  rm -f "$ROOT/data/downloads/ollama.tar.zst"
  OLLAMA_BIN="$ROOT/.tools/ollama/bin/ollama"
fi

if ! curl -sf --max-time 3 "$OLLAMA_URL/api/tags" >/dev/null 2>&1; then
  echo "Starting Ollama…"
  mkdir -p "$ROOT/data"
  OLLAMA_HOST=127.0.0.1:11434 nohup "$OLLAMA_BIN" serve > "$ROOT/data/ollama.log" 2>&1 &
  for _ in $(seq 1 30); do
    curl -sf --max-time 2 "$OLLAMA_URL/api/tags" >/dev/null 2>&1 && break
    sleep 1
  done
fi

if ! curl -sf --max-time 3 "$OLLAMA_URL/api/tags" >/dev/null 2>&1; then
  echo "Ollama did not start. Check $ROOT/data/ollama.log" >&2
  exit 1
fi

if ! "$OLLAMA_BIN" list 2>/dev/null | awk 'NR>1 {print $1}' | grep -qx "$MODEL"; then
  echo "Pulling $MODEL (one-time download, ~4.7 GB)…"
  "$OLLAMA_BIN" pull "$MODEL"
fi

echo "Ollama ready at $OLLAMA_URL with model $MODEL."
