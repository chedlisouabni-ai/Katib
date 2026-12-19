"""Whisper models the user can choose from, with their size before any download.

Nothing here downloads on its own: a model is fetched only when the user asks for it
(``katib`` web settings → Download, or ``scripts/download_whisper.py``), never while a
meeting is processed. Sizes are the CTranslate2 ``model.bin`` files published for
faster-whisper (rounded); VRAM is what the model needs on the GPU in int8_float16.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from .config import Settings
from .util import IS_WINDOWS


@dataclass(frozen=True)
class WhisperModel:
    name: str
    profile: str  # quality | balanced | speed | low_memory
    size_mb: int  # download size
    vram_mb: int  # approximate GPU memory in int8_float16
    multilingual: bool = True


CATALOG: tuple[WhisperModel, ...] = (
    WhisperModel("large-v3", "quality", 3090, 3100),
    WhisperModel("large-v3-turbo", "balanced", 1620, 1700),
    WhisperModel("small", "speed", 484, 800),
    WhisperModel("base", "low_memory", 145, 400),
)
BY_NAME = {m.name: m for m in CATALOG}


def folder(settings: Settings, name: str) -> Path:
    return settings.paths.whisper_dir / name


def is_installed(settings: Settings, name: str) -> bool:
    return (folder(settings, name) / "model.bin").exists()


def installed_names(settings: Settings) -> list[str]:
    root = settings.paths.whisper_dir
    if not root.exists():
        return []
    return sorted(p.name for p in root.iterdir() if (p / "model.bin").exists())


def listing(settings: Settings) -> dict:
    """Catalog for the UI: every known model plus any other model already on disk."""
    installed = set(installed_names(settings))
    rows = [dict(asdict(m), installed=m.name in installed) for m in CATALOG]
    rows += [
        {"name": n, "profile": "custom", "size_mb": _dir_mb(folder(settings, n)), "vram_mb": None, "multilingual": True, "installed": True}
        for n in sorted(installed - set(BY_NAME))
    ]
    return {"default": settings.asr.model, "models": rows}


def usable(settings: Settings, name: str | None) -> bool:
    """A model a meeting may ask for: installed, or the configured default."""
    return bool(name) and (name == settings.asr.model or is_installed(settings, name))


def _dir_mb(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:
                pass
    return round(total / 1e6)


def download(settings: Settings, name: str, progress: Callable[[float, str], None] | None = None) -> dict:
    """Download one model on explicit request, in a child process (the server keeps its
    offline setting). Progress is the size on disk against the published size."""
    progress = progress or (lambda p, m: None)
    model = BY_NAME.get(name)
    if model is None:
        raise ValueError(name)
    if is_installed(settings, name):
        progress(1.0, "download_done")
        return {"model": name, "already": True}
    script = settings.paths.root / "scripts" / "download_whisper.py"
    env = {k: v for k, v in os.environ.items() if k not in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")}
    env["PYTHONIOENCODING"] = "utf-8"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0
    target = folder(settings, name)
    proc = subprocess.Popen(
        [sys.executable, str(script), "--model", name],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=flags,
    )
    while proc.poll() is None:
        done = _dir_mb(target) if target.exists() else 0
        progress(min(0.99, done / max(1, model.size_mb)), f"download:{done}/{model.size_mb}")
        time.sleep(1.0)
    out = (proc.stdout.read() if proc.stdout else b"").decode("utf-8", "replace").strip()
    if proc.returncode != 0 or not is_installed(settings, name):
        from .i18n import LocalizedError

        raise LocalizedError("err.download_failed", model=name, error=(out.splitlines() or ["?"])[-1][:300])
    progress(1.0, "download_done")
    return {"model": name, "size_mb": _dir_mb(target)}
