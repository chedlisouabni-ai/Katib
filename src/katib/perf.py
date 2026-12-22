"""Measured processing times: per-stage timer, history and remaining-time estimates.

* ``StageClock`` measures the wall time of each pipeline stage of one meeting; the
  result is stored in ``meta.json`` under ``timings`` (seconds, never estimates).
* Every finished run is appended to ``data/perf_history.jsonl``.
* ``estimate_stages`` predicts how long each stage will take for a new recording from
  that history (a fixed part plus a part per second of audio, both measured, and the
  measured cost of a cold model load). With no history, nothing is predicted: the UI then shows elapsed
  time only, never an invented remaining time.
"""

from __future__ import annotations

import json
import statistics
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from .util import log, now_iso

# Order shown to the user. Keys are stable identifiers (translated by the UI).
STAGES = (
    "audio_prep",
    "model_load",
    "transcription",
    "diarization",
    "extraction",
    "grounding",
    "writing",
    "tts",
)
HISTORY_FILE = "perf_history.jsonl"
HISTORY_KEEP = 200
_LOCK = threading.Lock()


@dataclass
class StageClock:
    """Accumulates wall-clock seconds per stage (a stage may run several times)."""

    seconds: dict[str, float] = field(default_factory=dict)
    cold: dict[str, bool] = field(default_factory=dict)
    started: float = field(default_factory=time.perf_counter)
    current: str | None = None
    current_since: float | None = None

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        prev, prev_since = self.current, self.current_since
        self.current, self.current_since = name, time.perf_counter()
        t0 = self.current_since
        try:
            yield
        finally:
            self.add(name, time.perf_counter() - t0)
            self.current, self.current_since = prev, prev_since

    def add(self, name: str, seconds: float) -> None:
        self.seconds[name] = round(self.seconds.get(name, 0.0) + max(0.0, seconds), 3)

    def mark_cold(self, what: str, cold: bool) -> None:
        self.cold[what] = bool(cold)

    def total(self) -> float:
        return round(time.perf_counter() - self.started, 3)

    def to_dict(self, audio_s: float | None, extra: dict | None = None) -> dict:
        out = {
            "measured_at": now_iso(),
            "audio_s": round(audio_s, 3) if audio_s else None,
            "total_s": self.total(),
            "stages_s": {k: self.seconds[k] for k in STAGES if k in self.seconds},
            "cold": dict(self.cold),
        }
        others = {k: v for k, v in self.seconds.items() if k not in STAGES}
        if others:
            out["other_s"] = others
        if audio_s:
            out["realtime_factor"] = round(out["total_s"] / audio_s, 3)
        if extra:
            out.update(extra)
        return out


def history_path(data_dir: Path) -> Path:
    return Path(data_dir) / HISTORY_FILE


def record(data_dir: Path, timings: dict) -> None:
    """Append one run to the history (keeps the last HISTORY_KEEP lines)."""
    path = history_path(data_dir)
    with _LOCK:
        try:
            lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
            lines.append(json.dumps(timings, ensure_ascii=False))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(lines[-HISTORY_KEEP:]) + "\n", encoding="utf-8")
        except OSError as exc:  # a full disk must not fail the meeting
            log.warning("could not record timings: %s", exc)


def load_history(data_dir: Path) -> list[dict]:
    path = history_path(data_dir)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def estimate_stages(data_dir: Path, audio_s: float, *, device: str | None = None, cold: dict | None = None) -> dict[str, float]:
    """Expected seconds per stage for ``audio_s`` seconds of audio, from measured history.

    Runs on the same device are used when there are some (see ``_predict``); ``model_load`` uses the median of past cold loads when a cold load is
    expected. Stages never measured are left out (unknown, not guessed)."""
    hist = [h for h in load_history(data_dir) if h.get("audio_s")]
    if device:
        same = [h for h in hist if h.get("device") == device]
        hist = same or hist
    hist = hist[-30:]
    out: dict[str, float] = {}
    for stage in STAGES:
        if stage == "model_load":
            loads = [h["stages_s"][stage] for h in hist if stage in h.get("stages_s", {}) and h["stages_s"][stage] > 0.5]
            expect_cold = cold is None or any(cold.values())
            if loads and expect_cold:
                out[stage] = round(statistics.median(loads), 1)
            continue
        points = [(float(h["audio_s"]), float(h["stages_s"][stage])) for h in hist if stage in h.get("stages_s", {})]
        if points:
            out[stage] = round(_predict(points, audio_s), 1)
    return out


def _predict(points: list[tuple[float, float]], audio_s: float) -> float:
    """Seconds for ``audio_s`` from measured (audio, seconds) points: a fixed part plus a part
    that grows with the recording (median of the slopes, so one odd run does not count).
    Writing and reading the summary aloud barely depend on the length: a purely
    proportional estimate was several times too low for a short recording."""
    slopes = [(y2 - y1) / (x2 - x1) for i, (x1, y1) in enumerate(points) for x2, y2 in points[i + 1 :] if abs(x2 - x1) >= 0.2 * max(x1, x2)]
    if not slopes:  # one length only: what it took, scaled when the recording is longer
        x, y = statistics.median(p[0] for p in points), statistics.median(p[1] for p in points)
        return y * max(1.0, audio_s / x)
    slope = max(0.0, statistics.median(slopes))
    base = max(0.0, statistics.median(y - slope * x for x, y in points))
    return base + slope * audio_s


__all__ = ["STAGES", "StageClock", "estimate_stages", "load_history", "record"]
