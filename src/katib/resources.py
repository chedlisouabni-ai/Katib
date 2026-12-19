"""GPU memory policy: which models stay loaded between stages and between meetings.

Loading Whisper (~1.5 GB of VRAM in int8_float16) and Qwen 7B through Ollama
(~5 GB with its context) costs seconds every time. Keeping both resident is the fastest
option, but only when the card really has room for both; otherwise Ollama would spill
layers to the CPU and the notes would become much slower than a reload.

Policy ``[resources] keep_models``:

* ``auto`` (default): measure free VRAM with ``nvidia-smi`` and keep a model loaded only
  when the other one still fits next to it, with a safety margin;
* ``always``: never unload (big cards);
* ``never``: the previous behaviour, one model on the GPU at a time.

Without ``nvidia-smi`` (no NVIDIA card, CPU-only machine) ``auto`` behaves like
``never`` for the GPU and keeps Whisper loaded when it runs on the CPU (RAM, not VRAM).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .util import IS_WINDOWS, log

_CACHE: dict[str, tuple[float, object]] = {}


@dataclass(frozen=True)
class GpuMemory:
    name: str
    total_mb: int
    used_mb: int
    free_mb: int


def gpu_memory(max_age_s: float = 1.0) -> GpuMemory | None:
    """First NVIDIA GPU's memory, or None when nvidia-smi is unavailable."""
    hit = _CACHE.get("gpu")
    if hit and time.monotonic() - hit[0] < max_age_s:
        return hit[1]  # type: ignore[return-value]
    exe = shutil.which("nvidia-smi")
    info: GpuMemory | None = None
    if exe:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0
        try:
            out = subprocess.run(
                [exe, "--query-gpu=name,memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=flags,
            ).stdout.strip().splitlines()
            if out:
                name, total, used, free = [x.strip() for x in out[0].split(",")]
                info = GpuMemory(name, int(float(total)), int(float(used)), int(float(free)))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            log.debug("nvidia-smi failed: %s", exc)
    _CACHE["gpu"] = (time.monotonic(), info)
    return info


@dataclass(frozen=True)
class Decision:
    act: bool  # True: unload / release now
    reason: str


def _policy(settings) -> str:
    return getattr(getattr(settings, "resources", None), "keep_models", "auto")


def _need(settings, what: str) -> int:
    """VRAM a model needs: the size measured on this machine when known, else the config."""
    res = getattr(settings, "resources", None)
    learned = remembered(settings.paths.data_dir, what) if getattr(settings, "paths", None) else None
    if learned:
        return learned
    if what == "asr":
        return int(getattr(res, "asr_vram_mb", 2000))
    return int(getattr(res, "llm_vram_mb", 5800))


def _vram_file(data_dir: Path) -> Path:
    return Path(data_dir) / "vram.json"


def remember(data_dir: Path, what: str, mb: int) -> None:
    """Store the VRAM a model was measured to use on this machine (asr | llm)."""
    if mb <= 0:
        return
    path = _vram_file(data_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        data[what] = int(mb)
        path.write_text(json.dumps(data), encoding="utf-8")
    except (OSError, ValueError) as exc:
        log.debug("could not store VRAM size: %s", exc)


def remembered(data_dir: Path, what: str) -> int | None:
    path = _vram_file(data_dir)
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get(what) if path.exists() else None
    except (OSError, ValueError):
        return None
    return int(value) if value else None


def _margin(settings) -> int:
    return int(getattr(getattr(settings, "resources", None), "margin_mb", 600))


def unload_llm_before_asr(settings, asr_on_gpu_expected: bool, asr_loaded: bool) -> Decision:
    """Should Ollama be asked to free its VRAM before Whisper runs?"""
    policy = _policy(settings)
    if not asr_on_gpu_expected:
        return Decision(False, "Whisper runs on the CPU")
    if policy == "always":
        return Decision(False, "keep_models=always")
    if policy == "never":
        return Decision(True, "keep_models=never")
    if asr_loaded:
        return Decision(False, "Whisper is already loaded")
    mem = gpu_memory(0)
    if mem is None:
        return Decision(True, "free VRAM unknown")
    need = _need(settings, "asr") + _margin(settings)
    if mem.free_mb >= need:
        return Decision(False, f"{mem.free_mb} MB free >= {need} MB for Whisper")
    return Decision(True, f"{mem.free_mb} MB free < {need} MB for Whisper")


def release_asr_after(settings, asr_device: str, llm_loaded: bool) -> Decision:
    """Should Whisper be released after transcription (to make room for the LLM)?"""
    policy = _policy(settings)
    if asr_device == "cpu":
        return Decision(False, "Whisper is on the CPU (RAM)")
    if policy == "always":
        return Decision(False, "keep_models=always")
    if policy == "never":
        return Decision(True, "keep_models=never")
    if llm_loaded:
        return Decision(False, "the LLM is already loaded next to Whisper")
    mem = gpu_memory(0)
    if mem is None:
        return Decision(True, "free VRAM unknown")
    need = _need(settings, "llm") + _margin(settings)
    if mem.free_mb >= need:
        return Decision(False, f"{mem.free_mb} MB free >= {need} MB for the LLM")
    return Decision(True, f"{mem.free_mb} MB free < {need} MB for the LLM")


__all__ = ["Decision", "GpuMemory", "gpu_memory", "release_asr_after", "unload_llm_before_asr"]


def warm_up(settings) -> dict:
    """Prepare the models in the background when the server starts, so the first meeting
    does not pay for them: Kokoro is created (CPU RAM), Whisper is loaded and then parked
    in RAM (its VRAM stays free for the LLM; it returns to the GPU in about a second).
    Nothing is downloaded. Returns what was done, for the log."""
    done: dict = {}
    try:
        from . import tts

        done["tts"] = tts.warm_up(settings)
    except Exception as exc:  # noqa: BLE001
        done["tts"] = f"skipped: {exc}"
    try:
        from . import asr

        local = (settings.paths.whisper_dir / settings.asr.model / "model.bin").exists()
        mem = gpu_memory(0)
        if not local:
            done["whisper"] = "skipped: model not downloaded"
        elif settings.asr.device == "cpu" or mem is None:
            done["whisper"] = "skipped: CPU (loaded at first use)"
        elif mem.free_mb < _need(settings, "asr") + _margin(settings):
            done["whisper"] = f"skipped: only {mem.free_mb} MB of VRAM free"
        else:
            with asr.GPU_LOCK:
                lm = asr.MODELS.get(settings)
                if lm.device == "cuda":
                    asr.MODELS.park()
            done["whisper"] = f"{lm.device}, parked in RAM" if lm.device == "cuda" else lm.device
    except Exception as exc:  # noqa: BLE001
        done["whisper"] = f"skipped: {exc}"
    log.info("warm-up: %s", done)
    return done
