"""Map step + grounding: transcript -> verified notes (notes.json).

1. Rules list every candidate commitment / decision / question line.
2. Per ~10 minute chunk, the model extracts items with quotes and reviews every
   candidate. A strong candidate the model neither extracted nor explicitly rejected is
   added back by the rules (flag ``added_by_rules``) — an action cannot vanish because
   the model skipped it.
3. ``grounding`` verifies quotes, timestamps, owners, deadlines and merges duplicates.

Without a model (or when it fails on a chunk), the rules alone produce the notes.
"""

from __future__ import annotations

import time
from datetime import date
from typing import Callable

from . import commitments, fallback, glossary, grounding, perf
from .chunking import chunk_segments, format_transcript
from .config import OUTPUT_LANGUAGE_NAMES, Settings
from .i18n import encode
from .grounding import GroundingContext, RawItem
from .llm import LLMError, OllamaClient
from .prompts import load_prompt
from .schema import validation_errors
from .util import log, now_iso, parse_iso

Progress = Callable[[float, str], None]


def meeting_date_of(meta: dict, transcript: dict) -> date | None:
    dt = parse_iso(meta.get("started_at") or transcript.get("started_at"))
    return dt.date() if dt else None


def known_names(meta: dict, segments: list[dict], entries: list | None = None) -> set[str]:
    names = {p.get("name") for p in meta.get("participants", []) if p.get("name")}
    names |= {s.get("speaker") for s in segments if s.get("speaker")}
    names |= glossary.names(entries if entries is not None else glossary.parse(meta.get("glossary")))
    return {n for n in names if n}


def chunk_chars_for(settings: Settings) -> int:
    """Transcript characters per model call so that prompt + answer fit in the context
    (~1 200 tokens of instructions, up to ~1 500 tokens of answer)."""
    from .llm import effective_num_ctx

    budget = int((effective_num_ctx(settings.llm) - 2900) * 2.6)
    return max(1500, min(settings.app.chunk_chars, budget))


def _participants_line(names: set[str], segments: list[dict]) -> str:
    if not names:
        return "unknown (speakers are not labelled; the segment header says 'unknown')"
    labelled = any(s.get("speaker") for s in segments)
    note = "" if labelled else " (speakers are not labelled in this transcript)"
    return ", ".join(sorted(names)) + note


def _chunk_validator(ids: set[int]) -> Callable[[dict], list[str]]:
    def check(data: dict) -> list[str]:
        errors = []
        for i, item in enumerate(data.get("items", [])):
            bad = [s for s in item.get("segment_ids", []) if s not in ids]
            if bad:
                errors.append(f"items/{i}/segment_ids: {bad} are not segment ids of this excerpt")
        for i, t in enumerate(data.get("topics", [])):
            if t["first_segment_id"] not in ids or t["last_segment_id"] not in ids:
                errors.append(f"topics/{i}: segment ids must come from this excerpt")
        return errors

    return check


def build_notes(
    transcript: dict,
    meta: dict,
    settings: Settings,
    client: OllamaClient | None,
    progress: Progress | None = None,
    *,
    clock: "perf.StageClock | None" = None,
) -> dict:
    progress = progress or (lambda p, m: None)
    clock = clock or perf.StageClock()
    segments = [s for s in transcript.get("segments", []) if (s.get("text") or "").strip()]
    out_lang = meta.get("output_language") or settings.app.output_language
    mdate = meeting_date_of(meta, transcript)
    entries = glossary.merged(settings.paths.data_dir, meta.get("glossary"))
    names = known_names(meta, segments, entries)
    cands = commitments.detect(segments)
    warnings: list[str] = []
    raw: list[RawItem] = []
    topics_raw: list[dict] = []
    dropped: list[dict] = []
    used_llm = used_rules = False

    use_llm = client is not None and settings.llm.enabled
    if use_llm:
        try:
            st = client.status()
            if not (st["server"] and st["model"]):
                warnings.append(encode("warn.llm_unavailable_rules", error=st["error"]))
                use_llm = False
        except Exception as exc:  # noqa: BLE001
            warnings.append(encode("warn.ollama_unavailable_rules", error=exc))
            use_llm = False

    chunks = chunk_segments(segments, settings.app.chunk_seconds, chunk_chars_for(settings) if use_llm else settings.app.chunk_chars)
    prompt = load_prompt("extract_notes", settings=settings) if use_llm else None
    quote_index = grounding.TranscriptIndex(segments)
    t_extract = time.perf_counter()
    for n, chunk in enumerate(chunks):
        progress(n / max(1, len(chunks)), f"extraction:{n}/{len(chunks)}")  # windows finished / total
        chunk_ids = {s["id"] for s in chunk.segments}
        chunk_cands = [c for c in cands if c.segment_id in chunk_ids]
        if use_llm and prompt is not None:
            values = {
                "title": meta.get("title") or "",
                "meeting_date": mdate.strftime("%Y-%m-%d (%A)") if mdate else "unknown",
                "participants": _participants_line(names, segments),
                "glossary": glossary.prompt_block(entries),
                "agenda": meta.get("agenda") or "(none)",
                "transcript": format_transcript(chunk.segments),
                "candidates": commitments.format_candidates(chunk_cands),
                "output_language_name": OUTPUT_LANGUAGE_NAMES[out_lang],
            }
            try:
                result = client.generate(prompt, values, validator=_chunk_validator(chunk_ids))
            except LLMError as exc:
                log.warning("chunk %d: model failed, using rules: %s", n, exc)
                warnings.append(encode("warn.chunk_failed", n=n + 1, error=exc))
                raw.extend(fallback.candidates_to_raw_items(chunk_cands))
                topics_raw.extend(fallback.topics(chunk.segments, out_lang))
                used_rules = True
                continue
            used_llm = True
            data = result.data
            for it in data["items"]:
                raw.append(
                    RawItem(
                        kind=it["kind"],
                        text=it["text"],
                        quote=it["quote"],
                        segment_ids=list(it["segment_ids"]),
                        owner=it.get("owner"),
                        recipient=it.get("recipient"),
                        due_text=it.get("due_text"),
                        confidence=it.get("confidence", "medium"),
                        source="llm",
                    )
                )
            # A candidate counts as covered only by an item whose quote really is in the
            # transcript: an invented quote (or wrong segment ids) must not hide a commitment.
            covered: set[int] = set()
            for it in data["items"]:
                found = quote_index.find(it["quote"], list(it["segment_ids"]))
                if found:
                    covered.update(found.segment_ids)
            review = {r["segment_id"]: r for r in data.get("candidate_review", [])}
            rules_items = {ri.segment_ids[0]: ri for ri in fallback.candidates_to_raw_items(chunk_cands)}
            for seg_id, ri in rules_items.items():
                if seg_id in covered:
                    continue
                verdict = review.get(seg_id)
                if verdict and verdict["label"] == "none":
                    dropped.append({"segment_id": seg_id, "text": ri.quote, "reason": verdict.get("reason") or "rejected by the model"})
                    continue
                ri.source = "rules"
                ri.confidence = "low"
                ri.flags.append("added_by_rules")
                raw.append(ri)
                used_rules = True
            for t in data.get("topics", []):
                a, b = sorted((t["first_segment_id"], t["last_segment_id"]))
                topics_raw.append({"title": t["title"], "summary": t.get("summary", ""), "segment_ids": [a, b]})
        else:
            raw.extend(fallback.candidates_to_raw_items(chunk_cands))
            topics_raw.extend(fallback.topics(chunk.segments, out_lang))
            used_rules = True

    clock.add("extraction", time.perf_counter() - t_extract)
    with clock.stage("grounding"):
        progress(0.9, "grounding")
        ctx = GroundingContext(segments, mdate, names)
        verified, rejected = grounding.ground_items(raw, ctx)
        merged = grounding.dedupe(verified)
        grounding.tidy_unknown_subject(merged, out_lang)
        by_kind = grounding.assign_ids(merged)

    by_id = {s["id"]: s for s in segments}
    topics = []
    for t in _merge_topics(topics_raw):
        a, b = t["segment_ids"]
        if a in by_id and b in by_id:
            topics.append({**t, "t_start": float(by_id[a]["t_start"]), "t_end": float(by_id[b]["t_end"])})

    method = "mixed" if used_llm and used_rules else ("llm" if used_llm else "rules")
    if method == "rules":
        warnings.append(encode("warn.rules_only"))
    notes = {
        "schema_version": 2,
        "meeting_id": meta.get("meeting_id") or transcript.get("meeting_id") or "",
        "generated_at": now_iso(),
        "method": method,
        "model": settings.llm.model if used_llm else None,
        "prompt": prompt.id if used_llm and prompt is not None else None,
        "output_language": out_lang,
        **by_kind,
        "topics": topics,
        "rejected": rejected,
        "dropped_candidates": dropped,
        "stats": {
            "segments": len(segments),
            "chunks": len(chunks),
            "candidates": len(cands),
            "raw_items": len(raw),
            "verified": len(verified),
            "after_dedupe": len(merged),
            "rejected": len(rejected),
            "grounding_rate": round(len(verified) / len(raw), 3) if raw else 1.0,
        },
        "warnings": warnings,
    }
    errors = validation_errors("notes", notes)
    if errors:  # a bug, not a model problem: fail loudly
        raise ValueError("notes failed schema validation: " + "; ".join(errors[:5]))
    progress(1.0, "notes_done")
    return notes


def _merge_topics(topics: list[dict]) -> list[dict]:
    """Merge consecutive topics with the same title (chunk overlap) and sort them."""
    out: list[dict] = []
    for t in sorted(topics, key=lambda x: x["segment_ids"][0]):
        if out and out[-1]["title"].strip().lower() == t["title"].strip().lower():
            out[-1]["segment_ids"][1] = max(out[-1]["segment_ids"][1], t["segment_ids"][1])
            continue
        out.append({"title": t["title"], "summary": t.get("summary", ""), "segment_ids": list(t["segment_ids"])})
    return out
