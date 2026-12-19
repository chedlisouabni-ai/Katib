"""Live captions with a sliding window and LocalAgreement-2 commits.

Audio arrives as 16 kHz PCM16 chunks. About every ``step_s`` seconds the last
``window_s`` seconds after the last committed word are decoded. Words that two
consecutive decodes agree on are committed (stable lines); the rest is shown as a
dimmed draft. When the user stops, the full recording is saved and transcribed again
at full quality by the normal pipeline — live captions are never used for minutes.

The decoding function is injected, so this module is testable without Whisper and the
rest of Katib never depends on live mode.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .audio import SAMPLE_RATE, pcm16_to_float
from .textnorm import fold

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
    _chunks: list[np.ndarray] = field(default_factory=list)
    _total: int = 0
    _last_decode_at: int = 0
    _committed_until: float = 0.0
    _prev: list[Word] = field(default_factory=list)
    _line: list[Word] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return self._total / SAMPLE_RATE

    def audio(self) -> np.ndarray:
        return np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype=np.float32)

    def append(self, samples: np.ndarray) -> None:
        """Keep audio without decoding (captions unavailable)."""
        if len(samples):
            self._chunks.append(samples.astype(np.float32))
            self._total += len(samples)

    def feed_pcm16(self, data: bytes) -> LiveUpdate | None:
        return self.feed(pcm16_to_float(data))

    def feed(self, samples: np.ndarray) -> LiveUpdate | None:
        if len(samples):
            self._chunks.append(samples.astype(np.float32))
            self._total += len(samples)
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
            start = self._committed_until
        audio = self.audio()[int(start * SAMPLE_RATE) :]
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


def whisper_decoder(settings, language: str | None = None) -> DecodeFn:
    """Decode function backed by faster-whisper (fast settings, word timestamps)."""
    from .asr import GPU_LOCK, MODELS

    name = settings.live.model or settings.asr.model
    lang = None if language in (None, "", "auto") else ("ar" if language == "aeb" else language)

    def decode(audio: np.ndarray) -> list[Word]:
        with GPU_LOCK:
            model = MODELS.get(settings, name).model
            segments, _ = model.transcribe(audio, language=lang, beam_size=1, word_timestamps=True, vad_filter=True, condition_on_previous_text=False)
            out: list[Word] = []
            for seg in segments:
                for w in seg.words or []:
                    out.append((float(w.start), float(w.end), w.word))
            return out

    return decode
