#!/usr/bin/env bash
# Run the synthetic demo with the already-installed environment.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ ! -x ".venv/bin/katib" ]; then
  echo "Environment not found. Run: bash scripts/bootstrap.sh" >&2
  exit 1
fi

exec .venv/bin/katib demo "$@"
