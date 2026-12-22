"""Split long transcripts into ~10 minute windows with a one-segment overlap.

A window closes when it exceeds ``max_seconds`` or ``max_chars``; the next window
starts with the last segment of the previous one, so a commitment said across a
boundary is seen whole at least once. Duplicates from the overlap are removed later by
``grounding.dedupe``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Chunk:
    index: int
    segments: list[dict]

    @property
    def first_id(self) -> int:
        return self.segments[0]["id"]

    @property
    def last_id(self) -> int:
        return self.segments[-1]["id"]

    @property
    def t_start(self) -> float:
        return float(self.segments[0]["t_start"])

    @property
    def t_end(self) -> float:
        return float(self.segments[-1]["t_end"])


def chunk_segments(segments: list[dict], max_seconds: float = 600, max_chars: int = 6000, overlap: int = 1) -> list[Chunk]:
    if not segments:
        return []
    chunks: list[Chunk] = []
    current: list[dict] = []
    chars = 0
    for seg in segments:
        seg_chars = len(seg.get("text") or "") + 40  # header overhead
        too_long = current and (float(seg["t_end"]) - float(current[0]["t_start"]) > max_seconds)
        too_big = current and (chars + seg_chars > max_chars)
        if too_long or too_big:
            chunks.append(Chunk(len(chunks), current))
            keep = current[-overlap:] if overlap and len(current) > overlap else []
            current = list(keep)
            chars = sum(len(s.get("text") or "") + 40 for s in current)
        current.append(seg)
        chars += seg_chars
    if current:
        # Avoid a final chunk that is only the overlap of the previous one.
        if chunks and all(s in chunks[-1].segments for s in current):
            return chunks
        chunks.append(Chunk(len(chunks), current))
    return chunks


def format_segment(seg: dict, *, with_lang: bool = True) -> str:
    from .util import fmt_ts

    speaker = seg.get("speaker") or "unknown"
    lang = seg.get("lang") or "?"
    head = f"S{seg['id']} {fmt_ts(seg['t_start'])} | {speaker}" + (f" | {lang}" if with_lang else "")
    return f"[{head}] {(seg.get('text') or '').strip()}"


def format_transcript(segments: list[dict]) -> str:
    return "\n".join(format_segment(s) for s in segments)


def split_chunk(chunk: Chunk) -> list[Chunk]:
    """The same window in two halves, with the usual one-segment overlap."""
    mid = len(chunk.segments) // 2
    return [Chunk(chunk.index, chunk.segments[: mid + 1]), Chunk(chunk.index, chunk.segments[mid:])]
