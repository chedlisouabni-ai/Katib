#!/usr/bin/env python3
"""Download the Kokoro-82M ONNX model and voice pack into data/models/kokoro/ (one time)."""

from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from katib.config import load_settings  # noqa: E402

BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
FILES = {
    "kokoro-v1.0.onnx": 300_000_000,
    "voices-v1.0.bin": 25_000_000,
}


def download(url: str, dest: Path, min_size: int, force: bool = False) -> None:
    if dest.exists() and dest.stat().st_size >= min_size and not force:
        print(f"✓ {dest.name} already present ({dest.stat().st_size / 1e6:.0f} MB)")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"Downloading {dest.name}…")
    with urllib.request.urlopen(url, timeout=60) as response, tmp.open("wb") as fh:
        total = int(response.headers.get("Content-Length") or 0)
        done = last = 0
        while chunk := response.read(1 << 20):
            fh.write(chunk)
            done += len(chunk)
            if done - last > 50 << 20:
                last = done
                print(f"  {done / 1e6:.0f}" + (f" / {total / 1e6:.0f}" if total else "") + " MB")
    if tmp.stat().st_size < min_size:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"download too small: {dest.name}")
    tmp.replace(dest)
    print(f"✓ {dest} ({dest.stat().st_size / 1e6:.0f} MB)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="download again")
    args = parser.parse_args()
    settings = load_settings()
    target = settings.paths.kokoro_dir
    for name, min_size in FILES.items():
        download(BASE + name, target / name, min_size, force=args.force)
    print(f"Kokoro is ready in {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
