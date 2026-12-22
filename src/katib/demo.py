"""Synthetic two-voice demo meeting (Amina and Sami, English/French/Darija code-switching).

``data/demo/fake_meeting.wav`` and ``transcript.gold.json`` are reused when present;
``--force`` regenerates them from ``script.json`` with Kokoro (two voices).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Callable

import numpy as np

from . import language as langmod
from . import tts
from .audio import SAMPLE_RATE, save_wav
from .config import Settings
from .i18n import t
from .util import write_json

VOICES = {"Amina": ("af_heart", "ff_siwis"), "Sami": ("am_michael", "ff_siwis")}
DEMO_TITLE = "Club Board — Workshop Planning"


PACKAGED = Path(__file__).resolve().parent / "demo_data"


def demo_paths(settings: Settings) -> tuple[Path, Path, Path]:
    d = settings.paths.demo_dir
    return d / "script.json", d / "fake_meeting.wav", d / "transcript.gold.json"


def ensure_demo_files(settings: Settings) -> None:
    """Put the packaged script and reference transcript in data/demo/ if they are missing
    (never overwrites what is there)."""
    settings.paths.demo_dir.mkdir(parents=True, exist_ok=True)
    for name in ("script.json", "transcript.gold.json"):
        dst = settings.paths.demo_dir / name
        if not dst.exists() and (PACKAGED / name).exists():
            shutil.copyfile(PACKAGED / name, dst)


def generate_demo_audio(settings: Settings, force: bool = False, progress: Callable[[float, str], None] | None = None) -> tuple[Path, Path]:
    progress = progress or (lambda p, m: None)
    ensure_demo_files(settings)
    script_p, wav_p, gold_p = demo_paths(settings)
    if wav_p.exists() and gold_p.exists() and not force:
        return wav_p, gold_p
    if not script_p.exists():
        raise FileNotFoundError(t("err.demo_script_missing", path=script_p))
    ok, msg = tts.status(settings)
    if not ok:
        raise tts.TTSUnavailable(msg)
    script = json.loads(script_p.read_text(encoding="utf-8"))
    engine = tts._engine(settings)
    pieces, segments, clock = [], [], 0.0
    gap = np.zeros(int(0.35 * SAMPLE_RATE), dtype=np.float32)
    for i, utt in enumerate(script["utterances"]):
        progress(0.02, f"demo:{i + 1}/{len(script['utterances'])}")
        lang, _ = langmod.detect(utt["text"])
        en_voice, fr_voice = VOICES.get(utt["speaker"], ("af_heart", "ff_siwis"))
        voice, code = (fr_voice, "fr-fr") if lang == "fr" else (en_voice, "en-us")
        samples, rate = engine.create(tts.normalize_for_speech(utt["text"], "fr" if lang == "fr" else "en"), voice=voice, speed=1.0, lang=code)
        samples = np.asarray(samples, dtype=np.float32)
        if rate != SAMPLE_RATE:  # resample 24 kHz -> 16 kHz (linear, enough for a demo)
            x_old = np.linspace(0, 1, len(samples), endpoint=False)
            x_new = np.linspace(0, 1, int(len(samples) * SAMPLE_RATE / rate), endpoint=False)
            samples = np.interp(x_new, x_old, samples).astype(np.float32)
        dur = len(samples) / SAMPLE_RATE
        segments.append({"id": i, "t_start": round(clock, 2), "t_end": round(clock + dur, 2), "text": utt["text"], "speaker": utt["speaker"]})
        pieces += [samples, gap]
        clock += dur + len(gap) / SAMPLE_RATE
    save_wav(wav_p, np.concatenate(pieces))
    write_json(gold_p, {"meeting_id": "demo-club-board", "title": script.get("title", DEMO_TITLE), "language": "auto", "duration_s": round(clock, 2), "segments": segments})
    return wav_p, gold_p


# The fictional meeting takes place on Monday 9 November 2026: its deadlines ("November
# twentieth", "tomorrow", "next Wednesday") only make sense relative to that date.
DEMO_DATE = "2026-11-09T18:00:00"


def run_demo(pipe, progress: Callable[[float, str], None] | None = None, *, fast: bool = True, output_language: str | None = None, force: bool = False) -> str:
    """Create a demo meeting and process it. Returns the meeting id."""
    progress = progress or (lambda p, m: None)
    settings = pipe.settings
    progress(0.02, "demo")
    out_lang = output_language or settings.app.output_language
    if fast:
        # The reference transcript is enough: the audio is attached only when it exists
        # (or can be generated with Kokoro), so the fast demo works on a fresh install.
        ensure_demo_files(settings)
        _, wav_p, gold_p = demo_paths(settings)
        try:
            wav_p, gold_p = generate_demo_audio(settings, force=force, progress=progress)
        except (tts.TTSUnavailable, FileNotFoundError):
            if not gold_p.exists():
                raise
        gold = json.loads(gold_p.read_text(encoding="utf-8"))
        mid = pipe.create_from_transcript(gold, title=DEMO_TITLE, started_at=DEMO_DATE, output_language=out_lang, is_test=True)
        if wav_p.exists():
            pipe.import_audio(mid, wav_p)
        pipe.process(mid, progress)
    else:
        wav_p, _ = generate_demo_audio(settings, force=force, progress=progress)
        mid = pipe.create_from_audio(wav_p, title=DEMO_TITLE, started_at=DEMO_DATE, output_language=out_lang, is_test=True)
        pipe.process(mid, progress, diarize_voices=True)
    return mid
