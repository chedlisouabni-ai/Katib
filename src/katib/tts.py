"""Spoken brief with Kokoro-82M (ONNX).

* The engine is created once per process and reused (``warm_up`` can create it in the
  background when the server starts). It runs on the GPU when the installed onnxruntime
  offers CUDA or DirectML (``[tts] device = "auto"``), on the CPU otherwise.
* Text is normalised for speech first: ISO dates, times, numbers and ordinals ("5th",
  "1er") become words, symbols and Markdown are removed.
* Phonemes are made here (``phonemes_for``) with espeak-ng's language-switch flags
  removed; phonemizer's notices go to the ``katib.phonemizer`` logger instead of the
  console, so no global log filter is needed.
* Every sentence is read with the voice of its own language: a French brief that quotes
  an English sentence reads that sentence with the English voice. English uses
  ``[tts].voice`` (default af_heart), French ``[tts].voice_fr`` (default ff_siwis).
* Kokoro has no Arabic voice: an Arabic brief keeps its text and gets no audio
  (``TTSUnavailable``), and the UI says so.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from datetime import date
from pathlib import Path

import numpy as np

from . import language as langmod
from .audio import save_wav
from .config import Settings, get_settings
from .i18n import LocalizedError, encode
from .render import MONTHS
from .util import IS_WINDOWS, log, rename_folder

KOKORO_RATE = 24000
_LOCK = threading.Lock()
_ENGINE: dict[str, object] = {}

_ORD_EN = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth",
           11: "eleventh", 12: "twelfth", 13: "thirteenth", 14: "fourteenth", 15: "fifteenth", 16: "sixteenth", 17: "seventeenth",
           18: "eighteenth", 19: "nineteenth", 20: "twentieth", 21: "twenty-first", 22: "twenty-second", 23: "twenty-third",
           24: "twenty-fourth", 25: "twenty-fifth", 26: "twenty-sixth", 27: "twenty-seventh", 28: "twenty-eighth", 29: "twenty-ninth",
           30: "thirtieth", 31: "thirty-first"}


class TTSUnavailable(LocalizedError):
    pass


# Voices offered in Settings. Kokoro has one French voice and none for Arabic.
VOICES = (
    {"id": "ff_siwis", "lang": "fr", "name": "Siwis"},
    {"id": "af_heart", "lang": "en", "name": "Heart (US)"},
    {"id": "af_bella", "lang": "en", "name": "Bella (US)"},
    {"id": "am_michael", "lang": "en", "name": "Michael (US)"},
    {"id": "am_fenrir", "lang": "en", "name": "Fenrir (US)"},
    {"id": "bf_emma", "lang": "en", "name": "Emma (UK)"},
    {"id": "bm_george", "lang": "en", "name": "George (UK)"},
)


def model_files(settings: Settings) -> tuple[Path, Path]:
    kdir = settings.paths.kokoro_dir
    model = kdir / settings.tts.model_file
    if not model.exists():
        alt = kdir / settings.tts.model_file.replace(".onnx", ".int8.onnx")
        if alt.exists():
            model = alt
    return model, kdir / settings.tts.voices_file


def status(settings: Settings | None = None) -> tuple[bool, str]:
    settings = settings or get_settings()
    if not settings.tts.enabled:
        return False, encode("err.tts_disabled")
    try:
        import kokoro_onnx  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        return False, encode("err.tts_not_installed", error=type(exc).__name__)
    model, voices = model_files(settings)
    if not model.exists() or not voices.exists():
        return False, encode("err.tts_files_missing", folder=settings.paths.kokoro_dir)
    return True, model.name


_EN_UNITS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_EN_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_FR_UNITS = "zéro un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize dix-sept dix-huit dix-neuf".split()
_FR_TENS = "_ _ vingt trente quarante cinquante soixante soixante quatre-vingt quatre-vingt".split()


def number_words(n: int, lang: str) -> str:
    """0..999 999 in words (en, fr). Larger numbers are left as digits."""
    if n < 0 or n >= 1_000_000:
        return str(n)
    if lang == "fr":
        return _fr_words(n)
    return _en_words(n)


def _en_words(n: int) -> str:
    if n < 20:
        return _EN_UNITS[n]
    if n < 100:
        t, u = divmod(n, 10)
        return _EN_TENS[t] + (f"-{_EN_UNITS[u]}" if u else "")
    if n < 1000:
        h, r = divmod(n, 100)
        return f"{_EN_UNITS[h]} hundred" + (f" {_en_words(r)}" if r else "")
    th, r = divmod(n, 1000)
    return f"{_en_words(th)} thousand" + (f" {_en_words(r)}" if r else "")


def _fr_words(n: int) -> str:
    if n < 20:
        return _FR_UNITS[n]
    if n < 100:
        t, u = divmod(n, 10)
        if t in (7, 9):  # soixante-dix, quatre-vingt-dix
            base = _FR_TENS[t]
            return base + ("-et-" if (t == 7 and u == 1) else "-") + _FR_UNITS[10 + u]
        if u == 0:
            return "quatre-vingts" if t == 8 else _FR_TENS[t]
        if u == 1 and t != 8:
            return f"{_FR_TENS[t]}-et-un"
        return f"{_FR_TENS[t]}-{_FR_UNITS[u]}"
    if n < 1000:
        h, r = divmod(n, 100)
        head = "cent" if h == 1 else f"{_FR_UNITS[h]} cent" + ("s" if r == 0 else "")
        return head + (f" {_fr_words(r)}" if r else "")
    th, r = divmod(n, 1000)
    head = "mille" if th == 1 else f"{_fr_words(th)} mille"
    return head + (f" {_fr_words(r)}" if r else "")


def _fr_ordinal(n: int) -> str:
    """2 -> deuxième, 5 -> cinquième, 9 -> neuvième, 21 -> vingt-et-unième."""
    if n == 1:
        return "premier"
    word = _fr_words(n)
    if word.endswith("cinq"):
        return word + "uième"
    if word.endswith("neuf"):
        return word[:-1] + "vième"
    if word.endswith("e"):
        word = word[:-1]
    return word + "ième"


def normalize_for_speech(text: str, lang: str) -> str:
    def iso_date(m: re.Match) -> str:
        try:
            d = date.fromisoformat(m.group(0))
        except ValueError:
            return m.group(0)
        if lang == "en":
            return f"{MONTHS['en'][d.month - 1]} {_ORD_EN[d.day]}"
        if lang == "fr":
            return f"{'premier' if d.day == 1 else d.day} {MONTHS['fr'][d.month - 1]}"
        return m.group(0)

    text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", iso_date, text)
    text = re.sub(r"\[\d{1,2}:\d{2}(?::\d{2})?\]", "", text)  # citations
    text = re.sub(r"[*_#`>|]", " ", text)
    text = text.replace("&", " et " if lang == "fr" else " and ")
    text = re.sub(r"(\d+)\s*%", r"\1 pour cent" if lang == "fr" else r"\1 percent", text)
    text = re.sub(r"\b(\d+)\s*(?:DT|TND)\b", r"\1 dinars", text)
    text = re.sub(r"\b(\d{1,2})h(\d{2})\b", r"\1 heures \2" if lang == "fr" else r"\1:\2", text)
    text = text.replace("«", "").replace("»", "").replace("“", "").replace("”", "")
    if lang == "en":  # "December 5th" -> "December fifth" (not "fiveth")
        text = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", lambda m: _ORD_EN.get(int(m.group(1)), m.group(0)), text)
    if lang == "fr":  # "1er" -> "premier", "2e" -> "deuxième"
        text = re.sub(r"\b1(?:er|re|ère)\b", lambda m: "premier" if m.group(0) == "1er" else "première", text)
        text = re.sub(r"\b(\d{1,2})(?:e|è|ème|eme)\b", lambda m: _fr_ordinal(int(m.group(1))), text)
    if lang in ("en", "fr"):
        text = re.sub(r"(?<![\d.,:])\d{1,6}(?!\d)(?![.,:]\d)", lambda m: number_words(int(m.group(0)), lang), text)
    return re.sub(r"\s+", " ", text).strip()


def _short_path(path: Path) -> str | None:
    """Windows 8.3 short name (C:\\Users\\USER~1\\...), ASCII when the volume keeps them."""
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))  # type: ignore[attr-defined]
        return buf.value if 0 < n < len(buf) else None
    except Exception:  # noqa: BLE001
        return None


def _same_size(a: Path, b: Path) -> bool:
    return a.is_file() and b.is_file() and a.stat().st_size == b.stat().st_size


def c_safe_data_dir(path: Path) -> Path:
    """A path the espeak-ng C library can open. On Windows it opens files with the ANSI
    code page: a folder with a non-ASCII character (C:\\Users\\USERµ\\...) is not found,
    espeak falls back to its build path and then *exits the whole process*. So the data
    folder is reached through its short name, or copied once to an ASCII-only folder."""
    if not IS_WINDOWS or str(path).isascii():
        return path
    # A short 8.3 name is not enough: phonemizer resolve()s the folder back to its long name.
    short = _short_path(path)
    if short and str(Path(short).resolve()).isascii() and (Path(short) / "phontab").exists():
        return Path(short)
    bases = [os.environ.get("ProgramData") or r"C:\ProgramData", os.environ.get("PUBLIC") or r"C:\Users\Public"]
    for base in bases:
        target = Path(base) / "Katib" / "espeak-ng-data"
        if not str(target).isascii() or not str(target.parent.resolve()).isascii():
            continue
        try:
            if not _same_size(target / "phontab", path / "phontab"):  # absent, or a damaged copy
                tmp = target.with_name("espeak-ng-data.tmp")
                shutil.rmtree(tmp, ignore_errors=True)
                shutil.copytree(path, tmp)
                shutil.rmtree(target, ignore_errors=True)
                rename_folder(tmp, target)
            return target
        except OSError as exc:
            log.debug("cannot copy espeak-ng data to %s: %s", target, exc)
    return path


def _espeak_config():
    """Explicit espeak-ng library + data folder for kokoro-onnx (None: its own defaults)."""
    try:
        import espeakng_loader
        from kokoro_onnx.config import EspeakConfig
    except Exception:  # noqa: BLE001 - older kokoro-onnx or system espeak
        return None
    data = c_safe_data_dir(Path(espeakng_loader.get_data_path()))
    if not (data / "phontab").exists() or (IS_WINDOWS and not str(data).isascii()):
        # Never hand espeak-ng a folder it cannot read: it would kill the server.
        raise TTSUnavailable("err.espeak_data", path=data)
    return EspeakConfig(lib_path=espeakng_loader.get_library_path(), data_path=str(data))


_PROBE: dict[str, tuple[bool, str]] = {}


def _probe_in_process(lang_code: str = "fr-fr") -> str:
    """Run espeak-ng once (child process only): returns the data folder it used."""
    from kokoro_onnx.tokenizer import Tokenizer

    cfg = _espeak_config()
    phonemes = Tokenizer(cfg).phonemize("bonjour", lang_code)
    if not phonemes.strip():
        raise RuntimeError("espeak-ng returned no phonemes")
    return cfg.data_path if cfg else "default"


def probe_espeak(lang_code: str = "fr-fr") -> tuple[bool, str]:
    """espeak-ng kills the whole process when its data cannot be read (no exception).
    So it is tried once in a child process; the server only uses it after a success."""
    if lang_code in _PROBE:
        return _PROBE[lang_code]
    code = "import sys; from katib import tts; print('KATIB-ESPEAK-OK', tts._probe_in_process(sys.argv[1]))"
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0
    try:
        proc = subprocess.run([sys.executable, "-c", code, lang_code], capture_output=True, timeout=180, env=env, creationflags=flags)
        out = proc.stdout.decode("utf-8", "replace")
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        if proc.returncode == 0 and "KATIB-ESPEAK-OK" in out:
            result = (True, out.split("KATIB-ESPEAK-OK", 1)[1].strip())
        else:
            result = (False, (err[-1] if err else f"code {proc.returncode}")[:300])
    except Exception as exc:  # noqa: BLE001
        result = (False, f"{type(exc).__name__}: {exc}"[:300])
    if not result[0]:
        log.warning("espeak-ng probe failed: %s", result[1])
    _PROBE[lang_code] = result
    return result


_BACKENDS: dict[str, object] = {}
# phonemizer reports, as warnings, two things that are normal for meeting text: espeak-ng
# reading a foreign word with its own language ("workshop" in French) and joining two
# words into one ("There are"). Its messages go to this logger, kept for debugging.
_PHON_LOG = logging.getLogger("katib.phonemizer")
_PHON_LOG.setLevel(logging.ERROR)


def phonemes_for(text: str, lang_code: str, vocab: dict) -> str:
    """Phonemes for Kokoro, made here rather than by kokoro-onnx so that espeak-ng's
    language-switch flags are removed: kokoro-onnx keeps them, and "(en)" / "(fr)" were
    then read aloud as the sounds e-n / f-r inside French sentences with an English word."""
    from kokoro_onnx.tokenizer import _espeak_lock
    from phonemizer.backend import EspeakBackend

    with _espeak_lock:
        backend = _BACKENDS.get(lang_code)
        if backend is None:
            backend = EspeakBackend(
                lang_code,
                preserve_punctuation=True,
                with_stress=True,
                language_switch="remove-flags",
                words_mismatch="ignore",
                logger=_PHON_LOG,
            )
            _BACKENDS[lang_code] = backend
        out = backend.phonemize([text], strip=True)[0]
    return "".join(p for p in out if p in vocab).strip()


def providers(settings: Settings) -> list[str]:
    """onnxruntime execution providers for Kokoro: GPU first when this onnxruntime build
    has one and ``[tts] device`` allows it, CPU always last."""
    want = getattr(settings.tts, "device", "auto")
    if want == "cpu":
        return ["CPUExecutionProvider"]
    try:
        import onnxruntime as rt

        available = rt.get_available_providers()
    except Exception:  # noqa: BLE001
        return ["CPUExecutionProvider"]
    gpu = [p for p in ("CUDAExecutionProvider", "DmlExecutionProvider") if p in available]
    return gpu[:1] + ["CPUExecutionProvider"]


def engine_loaded(settings: Settings) -> bool:
    model, _ = model_files(settings)
    return str(model) in _ENGINE


ENGINE_INFO: dict[str, str] = {}


def _engine(settings: Settings):
    model, voices = model_files(settings)
    key = str(model)
    with _LOCK:
        if key not in _ENGINE:
            from kokoro_onnx import Kokoro

            ok, detail = probe_espeak()
            if not ok:
                raise TTSUnavailable("err.espeak_unavailable", error=detail)
            cfg = _espeak_config()
            provs = providers(settings)
            engine = None
            if provs[0] != "CPUExecutionProvider":
                try:
                    import onnxruntime as rt

                    if IS_WINDOWS or sys.platform.startswith("linux"):
                        from .asr import preload_cuda_libraries

                        preload_cuda_libraries()
                    session = rt.InferenceSession(str(model), providers=provs)
                    engine = Kokoro.from_session(session, str(voices), espeak_config=cfg)
                    used = session.get_providers()[0]
                    ENGINE_INFO.update(provider=used)
                except Exception as exc:  # noqa: BLE001 - CPU is always possible
                    log.warning("Kokoro on GPU failed (%s); using the CPU", exc)
                    engine = None
            if engine is None:
                import onnxruntime as rt

                session = rt.InferenceSession(str(model), providers=["CPUExecutionProvider"])
                engine = Kokoro.from_session(session, str(voices), espeak_config=cfg)
                ENGINE_INFO.update(provider="CPUExecutionProvider")
            log.info("Kokoro loaded (%s)", ENGINE_INFO.get("provider"))
            _ENGINE[key] = engine
        return _ENGINE[key]


def warm_up(settings: Settings | None = None) -> bool:
    """Create the engine now (espeak probe + model load) so the first brief is not slower."""
    settings = settings or get_settings()
    ok, _ = status(settings)
    if not ok:
        return False
    try:
        _engine(settings)
        return True
    except Exception as exc:  # noqa: BLE001 - reported again when a brief is synthesized
        log.info("Kokoro warm-up skipped: %s", exc)
        return False


def _voice_for(sentence: str, default_lang: str, settings: Settings) -> tuple[str, str]:
    """(voice, espeak language) for one sentence: its own language when it is clearly
    English or French, else the brief's language."""
    lang, _ = langmod.detect(sentence, None)
    if lang not in ("en", "fr") or len(sentence.split()) < 4:
        lang = default_lang  # short or unclear sentences keep the brief's voice
    if lang == "fr":
        return settings.tts.voice_fr, "fr-fr"
    return settings.tts.voice, "en-us"


def synthesize(text: str, lang: str, out_path: str | Path, settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    ok, msg = status(settings)
    if not ok:
        raise TTSUnavailable(msg)
    if lang not in ("en", "fr"):
        raise TTSUnavailable("err.tts_no_arabic")
    engine = _engine(settings)
    clean = normalize_for_speech(text, lang)
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", clean) if s.strip()]
    pause = np.zeros(int(0.25 * KOKORO_RATE), dtype=np.float32)
    pieces: list[np.ndarray] = []
    rate = KOKORO_RATE
    # consecutive sentences with the same voice are synthesized in one call
    groups: list[tuple[tuple[str, str], list[str]]] = []
    for sent in sentences:
        voice = _voice_for(sent, lang, settings)
        if groups and groups[-1][0] == voice:
            groups[-1][1].append(sent)
        else:
            groups.append((voice, [sent]))
    for (voice, lang_code), sents in groups:
        try:
            phonemes = phonemes_for(" ".join(sents), lang_code, engine.tokenizer.vocab)
            samples, rate = engine.create(phonemes, voice=voice, speed=settings.tts.speed, lang=lang_code, is_phonemes=True)
        except Exception as exc:  # noqa: BLE001
            raise TTSUnavailable("err.tts_failed", error=exc) from exc
        pieces += [np.asarray(samples, dtype=np.float32), pause]
    if not pieces:
        raise TTSUnavailable("err.tts_empty")
    audio = np.concatenate(pieces)
    log.info("brief synthesized: %.1f s (%s)", len(audio) / rate, ENGINE_INFO.get("provider", "cpu"))
    return save_wav(out_path, audio, rate)
