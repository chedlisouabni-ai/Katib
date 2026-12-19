#!/usr/bin/env bash
# Build the React interface into src/katib/webui (served by `katib ui`).
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root/web"

if ! command -v npm >/dev/null 2>&1; then
  echo "npm was not found. Install Node.js 20 or newer, then rerun this script." >&2
  exit 1
fi
node_major="$(node -p 'process.versions.node.split(".")[0]')"
if [ "$node_major" -lt 20 ]; then
  echo "Node.js $node_major is too old; Node.js 20 or newer is required." >&2
  exit 1
fi

registry_args=()
if [ -n "${KATIB_NPM_REGISTRY:-}" ]; then
  registry_args=(--registry "$KATIB_NPM_REGISTRY")
fi

echo "Installing frontend dependencies…"
if [ -f package-lock.json ]; then
  npm ci --no-audit --no-fund "${registry_args[@]}" || npm install --no-audit --no-fund "${registry_args[@]}"
else
  npm install --no-audit --no-fund "${registry_args[@]}"
fi

echo "Type-checking and building…"
npm run build

echo
echo "Built $root/src/katib/webui — launch with: .venv/bin/katib ui"
