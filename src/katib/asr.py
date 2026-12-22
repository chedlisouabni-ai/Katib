"""Speech-to-text with faster-whisper.

* Device ``auto``: CUDA when it really works (a 1 s probe decode catches a missing
  cuBLAS / cuDNN), else CPU int8. CUDA libraries installed by pip in the venv
  (``nvidia-cublas-cu12``, ``nvidia-cudnn-cu12``) are pre-loaded, so no system CUDA
  toolkit, no admin rights and no sudo are needed: ``lib/*.so`` on Linux,
  ``bin/*.dll`` on Windows.
* Compute type ``auto`` on GPU: int8_float16 when the card supports it, else float16
  (CTranslate2 disables int8 on some recent cards, e.g. RTX 50 / Blackwell).
* Local model folder ``data/models/whisper/<model>`` is used when present (offline).
* VAD, glossary as initial prompt, word timestamps.
* Language per segment: Whisper's audio guess for each segment, checked against the
  words (``language.detect``). Tunisian Darija that Whisper writes in Arabic script is
  tagged ``aeb`` and, with ``darija_script = "latin"``, written in Latin letters; the
  original text is kept in ``text_original``.
"""

from __future__ import annotations

import ctypes
import gc
import glob
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import hallucinations
from . import language as langmod
from .audio import SAMPLE_RATE, clip, load_wav
from .config import ASRConfig, Settings, get_settings
from .i18n import LocalizedError, encode
from .util import IS_WINDOWS, log, script_cmd, venv_cmd

Progress = Callable[[float, str], None]
GPU_LOCK = threading.RLock()  # one GPU stage at a time (Whisper, live captions)
_CUDA_PRELOADED = False


class ASRError(LocalizedError):
    pass


def _site_roots() -> list[Path]:
    """Folders that may contain the ``nvidia`` pip packages (venv site-packages first)."""
    roots: list[Path] = []
    try:
        import importlib.util

        spec = importlib.util.find_spec("nvidia")
        if spec and spec.submodule_search_locations:
            roots += [Path(p).parent for p in spec.submodule_search_locations]
    except (ImportError, ValueError):
        pass
    roots += [Path(p) for p in sys.path if p.rstrip("\\/").endswith("site-packages")]
    seen: set[str] = set()
    out = []
    for r in roots:
        key = os.path.normcase(str(r))
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


_LINUX_PATTERNS = (
    "nvidia/cublas/lib/libcublasLt.so.*",
    "nvidia/cublas/lib/libcublas.so.*",
    "nvidia/cudnn/lib/libcudnn*.so.*",
    "nvidia/cuda_runtime/lib/libcudart.so.*",
)
# cuDNN 9 loads its sub-libraries (cudnn_ops64_9.dll…) by name later: their folder must be
# on the DLL search path, so only the entry points are pre-loaded.
_WINDOWS_DLLS = ("cudart64_*.dll", "cublasLt64_*.dll", "cublas64_*.dll", "cudnn64_*.dll")
_WINDOWS_PACKAGES = ("cuda_runtime", "cublas", "cudnn", "cuda_nvrtc")
_DLL_DIR_HANDLES: list[Any] = []  # keep os.add_dll_directory handles alive


def preload_cuda_libraries(roots: list[Path] | None = None) -> list[str]:
    """Make the CUDA libraries shipped by pip packages (nvidia-*-cu12) visible to
    CTranslate2, without LD_LIBRARY_PATH, PATH edits by the user, or a CUDA toolkit.

    Linux: dlopen with RTLD_GLOBAL. Windows: add ``nvidia/<pkg>/bin`` to the DLL search
    path (``os.add_dll_directory`` and this process's PATH) and load the entry DLLs.
    Returns the loaded files."""
    global _CUDA_PRELOADED
    loaded: list[str] = []
    if _CUDA_PRELOADED:
        return loaded
    roots = roots if roots is not None else _site_roots()
    if IS_WINDOWS:
        _CUDA_PRELOADED = True
        return _preload_windows(roots)
    if not sys.platform.startswith("linux"):
        return loaded
    _CUDA_PRELOADED = True
    for root in roots:
        for pat in _LINUX_PATTERNS:
            for lib in sorted(glob.glob(str(root / pat))):
                try:
                    ctypes.CDLL(lib, mode=ctypes.RTLD_GLOBAL)
                    loaded.append(lib)
                except OSError as exc:
                    log.debug("could not preload %s: %s", lib, exc)
    return loaded


def _preload_windows(roots: list[Path]) -> list[str]:
    loaded: list[str] = []
    dirs = [root / "nvidia" / pkg / "bin" for root in roots for pkg in _WINDOWS_PACKAGES]
    dirs = [d for d in dirs if d.is_dir()]
    if not dirs:
        return loaded
    path_now = os.environ.get("PATH", "")
    known = {os.path.normcase(p) for p in path_now.split(os.pathsep) if p}
    fresh = [str(d) for d in dirs if os.path.normcase(str(d)) not in known]
    if fresh:
        os.environ["PATH"] = os.pathsep.join(fresh + ([path_now] if path_now else []))
    add_dir = getattr(os, "add_dll_directory", None)
    for d in dirs:
        if add_dir is not None:
            try:
                _DLL_DIR_HANDLES.append(add_dir(str(d)))
            except OSError as exc:
                log.debug("add_dll_directory(%s) failed: %s", d, exc)
    loader = getattr(ctypes, "WinDLL", ctypes.CDLL)
    for d in dirs:
        for pat in _WINDOWS_DLLS:
            for lib in sorted(glob.glob(str(d / pat))):
                try:
                    loader(lib)
                    loaded.append(lib)
                except OSError as exc:
                    log.debug("could not preload %s: %s", lib, exc)
    return loaded


def gpu_compute_type(requested: str) -> str:
    """Compute type for CUDA. ``auto`` picks int8_float16 when the card supports it and
    float16 otherwise (int8 is disabled by CTranslate2 on some recent GPUs)."""
    if requested not in ("auto", ""):
        return requested
    try:
        import ctranslate2

        supported = set(ctranslate2.get_supported_compute_types("cuda"))
    except Exception:  # noqa: BLE001
        supported = set()
    for ct in ("int8_float16", "float16", "int8_float32", "float32"):
        if ct in supported:
            return ct
    return "float16"


def cuda_device_count() -> int:
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count())
    except Exception:  # noqa: BLE001
        return 0


def model_source(cfg: ASRConfig, settings: Settings, name: str | None = None) -> tuple[str, bool]:
    """(path or name, is_local)."""
    name = name or cfg.model
    local = settings.paths.whisper_dir / name
    if (local / "model.bin").exists():
        return str(local), True
    return name, False


@dataclass
class LoadedModel:
    model: Any
    name: str
    device: str
    compute_type: str
    warning: str | None = None


class ModelCache:
    """Keeps at most one Whisper model per name in memory.

    ``park`` moves a GPU model's weights to CPU memory (CTranslate2 ``unload_model(to_cpu=True)``):
    the VRAM is free for the LLM, and the next ``get`` puts the weights back on the GPU in
    about a second instead of reading and converting the model from disk again (~7 s)."""

    def __init__(self) -> None:
        self._models: dict[str, LoadedModel] = {}
        self._parked: set[str] = set()
        self._lock = threading.Lock()
        self.last_resume_s: float | None = None

    def get(self, settings: Settings, name: str | None = None) -> LoadedModel:
        cfg = settings.asr
        key = name or cfg.model
        with self._lock:
            if key not in self._models:
                # one Whisper model at a time: switching models frees the previous one
                for other in [k for k in self._models if k != key]:
                    self._models.pop(other, None)
                    self._parked.discard(other)
                gc.collect()
                self._models[key] = _load_model(settings, key)
                self._parked.discard(key)
            elif key in self._parked:
                import time

                t = time.perf_counter()
                try:
                    self._models[key].model.model.load_model()
                except Exception as exc:  # noqa: BLE001 - reload from disk instead
                    log.warning("Whisper resume from RAM failed (%s); reloading", exc)
                    self._models[key] = _load_model(settings, key)
                self._parked.discard(key)
                self.last_resume_s = round(time.perf_counter() - t, 3)
                log.info("Whisper %s back on %s in %.2f s", key, self._models[key].device, self.last_resume_s)
            return self._models[key]

    def park(self, name: str | None = None) -> list[str]:
        """Free the VRAM of GPU models but keep their weights in RAM. Returns parked names."""
        done = []
        with self._lock:
            for key, lm in self._models.items():
                if (name and key != name) or lm.device != "cuda" or key in self._parked:
                    continue
                try:
                    lm.model.model.unload_model(to_cpu=True)
                    self._parked.add(key)
                    done.append(key)
                except Exception as exc:  # noqa: BLE001 - fall back to a full release
                    log.warning("could not park Whisper in RAM (%s); releasing it", exc)
                    self._models.pop(key, None)
                    break
        gc.collect()
        return done

    def release(self, name: str | None = None) -> None:
        with self._lock:
            keys = [name] if name else list(self._models)
            for k in keys:
                self._models.pop(k, None)
                self._parked.discard(k)
        gc.collect()

    def loaded(self) -> list[str]:
        return list(self._models)

    def is_loaded(self, settings: Settings, name: str | None = None) -> bool:
        """True when the model is ready on its device (not parked, not absent)."""
        key = name or settings.asr.model
        return key in self._models and key not in self._parked

    def is_parked(self, settings: Settings, name: str | None = None) -> bool:
        return (name or settings.asr.model) in self._parked

    def device_of(self, settings: Settings, name: str | None = None) -> str | None:
        m = self._models.get(name or settings.asr.model)
        return m.device if m else None


MODELS = ModelCache()


def _load_model(settings: Settings, name: str) -> LoadedModel:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:  # pragma: no cover - dependency is required
        raise ASRError("err.asr_not_installed", cmd=script_cmd("bootstrap")) from exc
    cfg = settings.asr
    source, is_local = model_source(cfg, settings, name)
    settings.paths.whisper_dir.mkdir(parents=True, exist_ok=True)
    download_root = str(settings.paths.whisper_dir / "hub")
    # Meetings are processed without any network access: the model must already be on disk
    # (data/models/whisper/<name>/ or the local Hugging Face cache). Downloads happen only in
    # scripts/download_whisper.py, never while a meeting is being transcribed.
    os.environ["HF_HUB_OFFLINE"] = "1"

    attempts: list[tuple[str, str]] = []
    if cfg.device in ("auto", "cuda"):
        preload_cuda_libraries()
        if cuda_device_count() > 0:
            gpu_ct = gpu_compute_type(cfg.compute_type)
            attempts.append(("cuda", gpu_ct))
            if cfg.compute_type in ("auto", "") and gpu_ct != "float16":
                attempts.append(("cuda", "float16"))  # second chance before falling back to CPU
        elif cfg.device == "cuda":
            log.warning("KATIB_ASR_DEVICE=cuda but no CUDA device is visible; using CPU")
    attempts.append(("cpu", cfg.compute_type if cfg.compute_type not in ("auto", "int8_float16", "float16") else "int8"))

    gpu_error: Exception | None = None
    last_exc: Exception | None = None
    for device, compute in attempts:
        try:
            model = WhisperModel(source, device=device, compute_type=compute, download_root=download_root, local_files_only=True)
            if device == "cuda":
                # A real decode catches missing cuBLAS/cuDNN, which only fail at inference time.
                list(model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), language="en", beam_size=1, vad_filter=False)[0])
            warning = None
            if device == "cpu" and gpu_error is not None:
                warning = encode("warn.asr_cpu_fallback", error=_short(gpu_error))
                log.warning("GPU unavailable for Whisper (%s): using the CPU", _short(gpu_error))
            log.info("Whisper %s loaded on %s (%s)", name, device, compute)
            return LoadedModel(model, name, device, compute, warning)
        except Exception as exc:  # noqa: BLE001 - fall back to the next device / compute type
            last_exc = exc
            if device == "cuda":
                gpu_error = exc
                log.warning("Whisper on GPU (%s) failed: %s", compute, _short(exc))
            continue
    if not is_local:
        raise ASRError(
            "err.asr_model_missing",
            model=name,
            folder=settings.paths.whisper_dir,
            cmd=venv_cmd("python scripts/download_whisper.py --model " + name),
        )
    raise ASRError("err.asr_load", model=name, error=_short(last_exc))


def _short(exc: Exception | None) -> str:
    text = str(exc or "").strip().splitlines()
    return (text[0] if text else type(exc).__name__)[:200]


def _initial_prompt(glossary: str | None) -> str | None:
    if not glossary:
        return None
    terms = [t.strip() for t in glossary.replace(";", ",").split(",") if t.strip()]
    prompt = ", ".join(terms)
    return prompt[:220] or None


REDECODE_MAX_PROB = 0.72  # segments whose mean word probability is below this are re-checked
REDECODE_GAIN = 0.08  # a forced-language re-decode must be this much more confident to be kept
REDECODE_LANGS = ("en", "fr", "ar")
CLEAR_PROB = 0.8  # mean word probability above which the words alone tell the language


def clear_language(text: str, mean_prob: float | None) -> str | None:
    """Language of a segment that Whisper wrote with confidence and whose words belong
    plainly to one language; None when the audio has to be checked. (Checking costs one
    encoder pass per segment: 17 s for a recording of 221 s.)"""
    if mean_prob is None or mean_prob < CLEAR_PROB:
        return None
    if langmod.script_of(text) == "arabic":
        return "ar"
    scores = langmod.language_scores(text)
    best, second = max(("fr", "en"), key=lambda k: scores[k]), min(("fr", "en"), key=lambda k: scores[k])
    if scores["aeb"] == 0 and scores[best] >= 2 and scores[best] >= 2 * scores[second] and best != second:
        return best
    return None


def _mean_prob(words: list[dict]) -> float | None:
    probs = [w["p"] for w in words if w.get("p") is not None]
    return sum(probs) / len(probs) if probs else None


def _words_of(seg, offset: float = 0.0) -> list[dict]:
    # 3 decimals (1 ms): no flooring, the player highlights words from these times.
    return [
        {"w": w.word.strip(), "s": round(float(w.start) + offset, 3), "e": round(float(w.end) + offset, 3), "p": round(float(w.probability), 3)}
        for w in (seg.words or [])
        if w.word.strip()
    ]


def _redecode(model, samples: np.ndarray, seg: dict, lang: str, cfg: ASRConfig, prompt: str | None) -> dict | None:
    """Decode one segment again with its language forced; times are shifted back to the
    recording. Returns the new segment or None when nothing was recognised."""
    t0, t1 = seg["t_start"], seg["t_end"]
    piece = clip(samples, max(0.0, t0 - 0.1), t1 + 0.1)
    offset = max(0.0, t0 - 0.1)
    out_segs, _ = model.transcribe(
        piece,
        language=lang,
        beam_size=cfg.beam_size,
        word_timestamps=True,
        vad_filter=False,
        initial_prompt=prompt,
        condition_on_previous_text=False,
        temperature=[0.0, 0.2],
    )
    words: list[dict] = []
    texts: list[str] = []
    for s in out_segs:
        if (s.text or "").strip():
            texts.append(s.text.strip())
            words += _words_of(s, offset)
    if not texts:
        return None
    return {"t_start": seg["t_start"], "t_end": seg["t_end"], "text": " ".join(texts), "words": words}


class _BatchState:
    last_mode = "none"


LANGUAGE_BATCH = _BatchState()
LANGUAGE_BATCH_SIZE = 8


def segment_languages(model: Any, samples: np.ndarray, spans: list[tuple[float, float]]) -> list[tuple[str, float] | None]:
    """Spoken language of each (start, end) span, from the audio.

    Same computation as ``WhisperModel.detect_language`` on each clip (first 30 s, padded),
    but the clips go through the encoder in batches of 8 instead of one by one. Falls
    back to one call per clip if the batched path is not available."""
    if not spans:
        return []
    try:
        from faster_whisper.audio import pad_or_trim

        fe = model.feature_extractor
        feats = []
        for a, b in spans:
            piece = clip(samples, a, b)[: fe.n_samples]
            feats.append(pad_or_trim(fe(piece)[..., : fe.nb_max_frames]))
        out: list[tuple[str, float] | None] = []
        for i in range(0, len(feats), LANGUAGE_BATCH_SIZE):
            encoded = model.encode(np.stack(feats[i : i + LANGUAGE_BATCH_SIZE]))
            for result in model.model.detect_language(encoded):
                token, prob = result[0]
                out.append((token[2:-2], float(prob)))
        if len(out) != len(spans):
            raise RuntimeError(f"{len(out)} results for {len(spans)} clips")
        LANGUAGE_BATCH.last_mode = "batched"
        return out
    except Exception as exc:  # noqa: BLE001 - keep the proven path
        log.debug("batched language detection unavailable (%s); one clip at a time", exc)
    LANGUAGE_BATCH.last_mode = "sequential"
    out = []
    for a, b in spans:
        try:
            lang, prob, _ = model.detect_language(audio=clip(samples, a, b))
            out.append((lang, float(prob)))
        except Exception as exc:  # noqa: BLE001
            log.debug("segment language detection failed: %s", exc)
            out.append(None)
    return out


def transcribe(
    audio: str | Path | np.ndarray,
    *,
    settings: Settings | None = None,
    language: str | None = "auto",
    glossary: str | None = None,
    progress: Progress | None = None,
    meeting_id: str | None = None,
    started_at: str | None = None,
) -> dict:
    """Transcribe audio to a transcript dict (see schemas/transcript.schema.json).

    One decoding pass over the whole recording (VAD, word timestamps), then two cheap
    checks per segment: the language heard in that segment (audio), and, for segments
    Whisper was unsure about, a second decode of that segment only with its language
    forced — code-switching inside a 30 s window otherwise makes Whisper write a French
    sentence as English-sounding words. The second decode is kept only when it is
    clearly more confident; the first text is kept in ``text_first_pass``."""
    import time

    settings = settings or get_settings()
    cfg = settings.asr
    progress = progress or (lambda p, m: None)
    samples = audio if isinstance(audio, np.ndarray) else load_wav(audio)
    duration = len(samples) / SAMPLE_RATE
    if duration < 0.2:
        raise ASRError("err.audio_too_short")

    hint = None if language in (None, "", "auto") else language
    whisper_lang = "ar" if hint == "aeb" else hint
    prompt = _initial_prompt(glossary)
    timings: dict[str, Any] = {}
    with GPU_LOCK:
        progress(0.02, "model_load")
        state = "loaded" if MODELS.is_loaded(settings) else ("parked" if MODELS.is_parked(settings) else "disk")
        t = time.perf_counter()
        loaded = MODELS.get(settings)
        timings["model_load_s"] = round(time.perf_counter() - t, 3)
        timings["model_cold"] = state != "loaded"
        timings["model_from"] = state  # disk: read from disk; parked: back from RAM; loaded: already on device
        model = loaded.model
        is_multi = bool(getattr(model.model, "is_multilingual", True))
        multilingual = bool(whisper_lang is None and cfg.segment_language and is_multi)
        t = time.perf_counter()
        segments_iter, info = model.transcribe(
            samples,
            language=whisper_lang,
            multilingual=multilingual,
            vad_filter=cfg.vad,
            vad_parameters={"min_silence_duration_ms": 500},
            beam_size=cfg.beam_size,
            word_timestamps=cfg.word_timestamps,
            initial_prompt=prompt,
            condition_on_previous_text=False,
            temperature=[0.0, 0.2, 0.4, 0.6],
        )
        raw_segments = []
        for seg in segments_iter:
            text = (seg.text or "").strip()
            if not text:
                continue
            raw_segments.append(
                {"t_start": round(float(seg.start), 3), "t_end": round(float(seg.end), 3), "text": text, "words": _words_of(seg), "no_speech": getattr(seg, "no_speech_prob", None)}
            )
            progress(min(0.85, 0.05 + 0.8 * float(seg.end) / max(duration, 1e-6)), f"transcription:{seg.end:.0f}/{duration:.0f}")
        timings["decode_s"] = round(time.perf_counter() - t, 3)
        raw_segments, dropped = hallucinations.clean(raw_segments, _mean_prob)

        # Language of every segment (audio guess), then checked against the words.
        audio_langs: list[tuple[str | None, float | None]] = []
        t = time.perf_counter()
        if cfg.segment_language and is_multi and hint is None:
            progress(0.87, "language")
            prev: tuple[str | None, float | None] = (getattr(info, "language", None), getattr(info, "language_probability", None))
            clear = [clear_language(seg["text"], _mean_prob(seg["words"])) for seg in raw_segments]
            long_enough = [seg["t_end"] - seg["t_start"] >= 1.0 and not lang for seg, lang in zip(raw_segments, clear)]
            spans = [(seg["t_start"], seg["t_end"]) for seg, ok in zip(raw_segments, long_enough) if ok]
            detected = iter(segment_languages(model, samples, spans))
            for ok, known in zip(long_enough, clear):
                if known:
                    audio_langs.append((known, None))
                    continue
                if ok:
                    found = next(detected, None)
                    if found is not None:
                        prev = found
                audio_langs.append(prev)
            timings["language_checked"] = len(spans)
            timings["language_batched"] = LANGUAGE_BATCH.last_mode == "batched"
        else:
            audio_langs = [(whisper_lang or getattr(info, "language", None), getattr(info, "language_probability", None))] * len(raw_segments)
        timings["language_s"] = round(time.perf_counter() - t, 3)

        # Targeted second decode of the segments Whisper was unsure about.
        t = time.perf_counter()
        redecoded = 0
        if cfg.redecode and hint is None and is_multi:
            for i, (seg, (alang, aprob)) in enumerate(zip(raw_segments, audio_langs)):
                before = _mean_prob(seg["words"])
                text_lang, _ = langmod.detect(seg["text"], None)
                unsure = before is not None and before < REDECODE_MAX_PROB
                mismatch = alang in REDECODE_LANGS and text_lang not in (None, alang) and (aprob or 0) >= 0.5
                if not (unsure or mismatch) or alang not in REDECODE_LANGS or seg["t_end"] - seg["t_start"] < 0.6:
                    continue
                progress(0.9, "redecode")
                try:
                    new = _redecode(model, samples, seg, alang, cfg, prompt)
                except Exception as exc:  # noqa: BLE001 - keep the first pass
                    log.debug("re-decode failed: %s", exc)
                    continue
                after = _mean_prob(new["words"]) if new else None
                if new and hallucinations.reason(new["text"], after):
                    continue  # forcing a language on noise makes Whisper invent a caption
                if new and after is not None and after >= (before or 0) + REDECODE_GAIN:
                    new["text_first_pass"] = seg["text"]
                    new["redecode"] = {"lang": alang, "p_before": round(before or 0, 3), "p_after": round(after, 3)}
                    raw_segments[i] = new
                    redecoded += 1
        timings["redecode_s"] = round(time.perf_counter() - t, 3)
        timings["redecoded_segments"] = redecoded

    segments = []
    for i, (seg, (alang, aprob)) in enumerate(zip(raw_segments, audio_langs)):
        primary, others = langmod.detect(seg["text"], alang)
        if hint == "aeb" and primary in ("ar", None):
            primary = "aeb"
        out: dict[str, Any] = {
            "id": i,
            "t_start": seg["t_start"],
            "t_end": max(seg["t_end"], seg["t_start"]),
            "text": seg["text"],
            "speaker": None,
            "lang": primary,
            "lang_prob": round(aprob, 3) if aprob is not None else None,
        }
        if others:
            out["mix"] = others
        if seg.get("text_first_pass"):
            out["text_first_pass"] = seg["text_first_pass"]
            out["redecode"] = seg["redecode"]
        if primary == "aeb" and cfg.darija_script == "latin" and langmod.script_of(seg["text"]) == "arabic":
            out["text_original"] = seg["text"]
            out["text"] = langmod.transliterate_arabic(seg["text"])
            # each word is written the same way as in the text, so its time still applies
            out["words"] = [dict(w, w=langmod.transliterate_arabic(w["w"])) for w in seg["words"]]
            out["words_original"] = seg["words"]
        else:
            out["words"] = seg["words"]
        segments.append(out)

    dominant, shares = langmod.dominant(segments)
    progress(1.0, "transcription_done")
    warnings = [loaded.warning] if loaded.warning else []
    if dropped:
        warnings.append(encode("info.not_speech", n=len(dropped)))
    return {
        "schema_version": 2,
        "meeting_id": meeting_id,
        "language": dominant or getattr(info, "language", None),
        "languages": shares,
        "duration_s": round(duration, 3),
        "model": loaded.name,
        "device": loaded.device,
        "compute_type": loaded.compute_type,
        "started_at": started_at,
        "warnings": warnings,
        "dropped": dropped,
        "timings": timings,
        "segments": segments,
    }


def release_models() -> None:
    MODELS.release()


def park_models() -> list[str]:
    """Free Whisper's VRAM but keep it in RAM for a fast return (see ModelCache.park)."""
    return MODELS.park()
