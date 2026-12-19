#!/usr/bin/env python3
"""Download the faster-whisper model into data/models/whisper/<model>/ so Katib runs offline.

Usage: python scripts/download_whisper.py [--model large-v3-turbo]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from katib.config import load_settings  # noqa: E402


def main() -> int:
    settings = load_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=settings.asr.model)
    args = parser.parse_args()
    target = settings.paths.whisper_dir / args.model
    if (target / "model.bin").exists():
        print(f"✓ Whisper {args.model} already present in {target}")
        return 0
    try:
        from faster_whisper.utils import download_model
    except ImportError:
        print("faster-whisper is not installed; run scripts/bootstrap.sh first", file=sys.stderr)
        return 1
    print(f"Downloading Whisper {args.model} (one time)…")
    target.mkdir(parents=True, exist_ok=True)
    download_model(args.model, output_dir=str(target))
    print(f"✓ Whisper {args.model} ready in {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
