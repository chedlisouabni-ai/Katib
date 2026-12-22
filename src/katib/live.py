"""Live captions with a sliding window and LocalAgreement-2 commits.

Audio arrives as 16 kHz PCM16 chunks. About every ``step_s`` seconds the last
``window_s`` seconds after the last committed word are decoded. Words that two
consecutive decodes agree on are committed (stable lines); the rest is shown as a
dimmed draft. When the user stops, the full recording is saved and transcribed again
at full quality by the normal pipeline — live captions are never used for minutes.

The decoding function is injected, so this module is testable without Whisper and the
rest of Katib never depends on live mode.

The recording itself is written to disk as it arrives (``LiveRecording``): a closed tab, a
lost connection or a crash of the server loses at most the last moment.
"""

from __future__ import annotations

import re
import os
import shutil
import threading
import uuid
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from .audio import SAMPLE_RATE, pcm16_to_float
from .textnorm import fold
from .util import log, now_iso, read_json, write_json

Word = tuple[float, float, str]  # (start, end, text) in seconds from the recording start
DecodeFn = Callable[[np.ndarray], list[Word]]  # times relative to the given window


def _key(word: str) -> str:
    return re.sub(r"[^\w]", "", fold(word))


@dataclass
class LiveUpdate:
    committed: list[dict]  # newly committed lines {t_start, t_end, text}
    draft: str
    duration: float

    def to_dict(self) -> dict:
        return {"type": "caption", "committed": self.committed, "draft": self.draft, "duration": round(self.duration, 2)}


@dataclass
class LiveTranscriber:
    decode: DecodeFn
    window_s: float = 12.0
    step_s: float = 1.0
    max_line_s: float = 8.0
    _buffer: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))  # recent audio only
    _buffer_start: int = 0  # sample index of the first buffered sample
    _total: int = 0
    _last_decode_at: int = 0
    _committed_until: float = 0.0
    _prev: list[Word] = field(default_factory=list)
    _line: list[Word] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return self._total / SAMPLE_RATE

    def append(self, samples: np.ndarray) -> None:
        """Add audio. Only what the next decode can still need is kept: the recording itself
        is on disk, and joining a whole hour again every second would never keep up."""
        if not len(samples):
            return
        self._buffer = np.concatenate([self._buffer, samples.astype(np.float32)])
        self._total += len(samples)
        keep_from = max(0, self._total - int((self.window_s + 2 * self.step_s + 1) * SAMPLE_RATE))
        if keep_from > self._buffer_start + SAMPLE_RATE:
            self._buffer = self._buffer[keep_from - self._buffer_start :].copy()
            self._buffer_start = keep_from

    def feed_pcm16(self, data: bytes) -> LiveUpdate | None:
        return self.feed(pcm16_to_float(data))

    def feed(self, samples: np.ndarray) -> LiveUpdate | None:
        self.append(samples)
        if self._total - self._last_decode_at < int(self.step_s * SAMPLE_RATE):
            return None
        self._last_decode_at = self._total
        return self._step(final=False)

    def finish(self) -> LiveUpdate:
        """Commit everything that is left (called on stop)."""
        return self._step(final=True)

    def _step(self, final: bool) -> LiveUpdate:
        start = max(self._committed_until, self.duration - self.window_s)
        if final:
            start = max(self._committed_until, self._buffer_start / SAMPLE_RATE)
        audio = self._buffer[max(0, int(start * SAMPLE_RATE) - self._buffer_start) :]
        words = [(s + start, e + start, w) for s, e, w in (self.decode(audio) if len(audio) > SAMPLE_RATE * 0.3 else [])]
        hyp = [w for w in words if w[1] > self._committed_until + 0.05 and _key(w[2])]

        new_words: list[Word] = []
        if final:
            new_words = hyp
            self._prev = []
        else:
            n = 0
            while n < len(hyp) and n < len(self._prev) and _key(hyp[n][2]) == _key(self._prev[n][2]):
                n += 1
            new_words = hyp[:n]
            rest = hyp[n:]
            # the window is full and nothing stabilises: force-commit the oldest half
            if not new_words and self.duration - self._committed_until >= self.window_s and len(rest) > 1:
                cut = max(1, len(rest) // 2)
                new_words, rest = rest[:cut], rest[cut:]
            self._prev = rest
        if new_words:
            self._committed_until = new_words[-1][1]
        committed = self._commit_words(new_words, flush=final)
        draft = " ".join(w[2].strip() for w in self._line + self._prev).strip()
        return LiveUpdate(committed, draft, self.duration)

    def _commit_words(self, words: list[Word], flush: bool) -> list[dict]:
        out = []
        for w in words:
            self._line.append(w)
            text = w[2].strip()
            long_enough = self._line[-1][1] - self._line[0][0] >= self.max_line_s
            if text.endswith((".", "?", "!", "؟")) or long_enough:
                out.append(self._close_line())
        if flush and self._line:
            out.append(self._close_line())
        self.lines.extend(out)
        return out

    def _close_line(self) -> dict:
        line = {"t_start": round(self._line[0][0], 2), "t_end": round(self._line[-1][1], 2), "text": " ".join(w[2].strip() for w in self._line)}
        self._line = []
        return line


class CaptionsBusy(RuntimeError):
    """Whisper is transcribing another meeting: captions wait, the recording goes on."""


def live_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "live"


class LiveRecording:
    """Raw 16 kHz mono PCM appended to ``data/live/<id>/audio.pcm`` while it is recorded."""

    def __init__(self, data_dir: Path, params: dict | None = None, *, folder: Path | None = None):
        self.folder = folder or live_dir(data_dir) / uuid.uuid4().hex[:12]
        self.path = self.folder / "audio.pcm"
        self._fh = None
        self._lock = threading.Lock()
        if folder is None:
            self.folder.mkdir(parents=True)
            write_json(self.folder / "recording.json", {"started_at": now_iso(), "params": dict(params or {})})
            self._fh = self.path.open("ab")

    @property
    def info(self) -> dict:
        return read_json(self.folder / "recording.json", default={}) or {}

    @property
    def duration(self) -> float:
        with self._lock:
            if self._fh is not None:
                self._fh.flush()
        return self.path.stat().st_size / 2 / SAMPLE_RATE if self.path.exists() else 0.0

    def write(self, data: bytes) -> None:
        with self._lock:
            if self._fh is None:
                return
            self._fh.write(data[: len(data) - len(data) % 2])
            self._fh.flush()

    def close(self) -> None:
        with self._lock:
            if self._fh is not None:
                self._fh.flush()
                os.fsync(self._fh.fileno())
                self._fh.close()
                self._fh = None

    def to_wav(self, dst: Path) -> None:
        self.close()
        dst.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("rb") as src, wave.open(str(dst), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(SAMPLE_RATE)
            while block := src.read(1 << 20):
                out.writeframes(block[: len(block) - len(block) % 2])

    def saved_as(self, meeting_id: str) -> None:
        """The meeting exists: this raw copy must not become a second one at the next start,
        even if Windows refuses to delete it now."""
        write_json(self.folder / "recording.json", {**self.info, "saved_as": meeting_id})

    def discard(self) -> None:
        self.close()
        shutil.rmtree(self.folder, ignore_errors=True)


def leftover_recordings(data_dir: Path) -> list[LiveRecording]:
    """Recordings whose meeting was never created (Katib stopped while recording)."""
    root = live_dir(data_dir)
    if not root.is_dir():
        return []
    out = []
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        rec = LiveRecording(data_dir, folder=folder)
        if rec.info.get("saved_as"):
            rec.discard()
        elif rec.duration >= 1.0:
            out.append(rec)
        else:
            log.info("empty live recording removed: %s", folder.name)
            rec.discard()
    return out


def whisper_decoder(settings, language: str | None = None) -> DecodeFn:
    """Decode function backed by faster-whisper (fast settings, word timestamps)."""
    from .asr import GPU_LOCK, MODELS

    name = settings.live.model or settings.asr.model
    lang = None if language in (None, "", "auto") else ("ar" if language == "aeb" else language)

    def decode(audio: np.ndarray) -> list[Word]:
        # Never wait for a meeting being transcribed: captions would fall minutes behind.
        if not GPU_LOCK.acquire(timeout=0.2):
            raise CaptionsBusy()
        try:
            model = MODELS.get(settings, name).model
            segments, _ = model.transcribe(audio, language=lang, beam_size=1, word_timestamps=True, vad_filter=True, condition_on_previous_text=False)
            out: list[Word] = []
            for seg in segments:
                for w in seg.words or []:
                    out.append((float(w.start), float(w.end), w.word))
            return out
        finally:
            GPU_LOCK.release()

    return decode
