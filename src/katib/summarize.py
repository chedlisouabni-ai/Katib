"""Reduce step: verified notes -> minutes.json, and minutes -> spoken brief text.

The model writes only the summary and the topic titles, in ONE call (prompt
``minutes.v5``). Decisions, actions, questions and key points are copied from the
verified notes by code. Every sentence of the model's text is checked on its own: a
sentence that mentions a number, a month or a person absent from the notes, or whose
content no note supports, is removed and recorded in ``minutes.removed_sentences``; the
rest of the text is kept. When nothing usable is left a deterministic text is used.

The spoken brief is composed by code from the finished minutes (``render.compose_brief``).
The model used to write it, and with empty notes it invented tasks.
"""

from __future__ import annotations

import re
from typing import Any

from . import glossary, support
from . import language as langmod
from .attribution import NAME_STOPWORDS, people_in, same_person
from .config import OUTPUT_LANGUAGE_NAMES, Settings
from .i18n import encode
from .llm import LLMError, OllamaClient
from .prompts import load_prompt
from .render import compose_brief, deterministic_summary
from .schema import validation_errors
from .commitments import sentences as split_sentences
from .textnorm import content_tokens, fold, numbers_in
from .util import log, now_iso


def _fact_pool(notes_like: dict, keys: tuple[str, ...]) -> tuple[set[str], list[str], str]:
    """Numbers and people that verified content allows a model text to mention."""
    numbers: set[str] = set()
    people: list[str] = []
    text_blob = []
    counts = []
    for key in keys:
        items = notes_like.get(key) or []
        counts.append(len(items))
        for it in items:
            ev = it.get("evidence") or {}
            blob = " ".join([it.get("text") or "", ev.get("quote") or "", it.get("due_text") or ""])
            text_blob.append(blob)
            numbers |= numbers_in(blob)
            if it.get("due"):
                y, m, d = it["due"].split("-")
                numbers |= {y, str(int(m)), str(int(d))}
            for f in ("owner", "recipient", "requested_by"):
                if it.get(f):
                    people.append(it[f])
            if ev.get("speaker"):
                people.append(ev["speaker"])
    numbers |= {str(c) for c in counts} | {str(sum(counts))} | {"1"}
    for t in notes_like.get("topics") or []:
        text_blob.append(t.get("title", "") + " " + t.get("summary", ""))
    return numbers, people, " ".join(text_blob)


def _months_of(notes_like: dict, keys: tuple[str, ...], blob: str, started_at: str | None) -> set[int]:
    """Months the notes or the meeting date allow a text to name."""
    months = support.months_in(blob)
    dates = [started_at or ""] + [it.get("due") or "" for key in keys for it in notes_like.get(key) or []]
    return months | {int(d[5:7]) for d in dates if len(d) >= 7 and d[5:7].isdigit()}


def date_numbers(started_at: str | None) -> set[str]:
    """Numbers of the meeting date (given to the model as meeting_date): "2026-12-19" → {2026, 12, 19}."""
    parts = (started_at or "")[:10].split("-")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return set()
    return {parts[0], str(int(parts[1])), str(int(parts[2]))}


def check_text(text: str, numbers: set[str], people: list[str], blob: str, title: str) -> list[str]:
    errors = []
    extra = numbers_in(text) - numbers - numbers_in(title)
    if extra:
        errors.append(f"mentions numbers that are not in the notes: {sorted(extra)}")
    allowed_blob = blob + " " + title
    bad = []
    for p in people_in(text, set(people)):
        if any(same_person(p, x) for x in people):
            continue
        if fold(p.removeprefix("the ")) in fold(allowed_blob):
            continue
        if fold(p) in NAME_STOPWORDS:
            continue
        bad.append(p)
    if bad:
        errors.append(f"mentions people or roles that are not in the notes: {bad}")
    return errors


_NOTE_REF = re.compile(r"\s*[\[(](?:[DAQKST]\d+(?:\s*[,;]\s*)?)+[\])]")


def filter_sentences(
    text: str,
    numbers: set[str],
    people: list[str],
    blob: str,
    title: str,
    *,
    months: set[int] | None = None,
    source: set[str] | None = None,
) -> tuple[str, list[dict]]:
    """Keep the sentences that pass ``check_text``; return (kept text, removed sentences).

    ``months``: months the text may name. ``source``: word stems of the notes; a sentence
    whose content none of them supports is removed."""
    kept: list[str] = []
    removed: list[dict] = []
    # "[A1]": the model copies the ids of the notes; they mean nothing to the reader
    for sent in split_sentences(_NOTE_REF.sub("", text or "").strip()):
        errs = check_text(sent, numbers, people, blob, title)
        if months is not None and support.months_in(sent) - months:
            errs.append("names a month that is not in the notes")
        if source is not None:
            missing = support.unsupported_words(sent, source)
            if missing:
                errs.append(f"not supported by the notes: {missing[:8]}")
        if errs:
            removed.append({"sentence": sent, "reasons": errs})
        else:
            kept.append(sent)
    return " ".join(kept).strip(), removed


def _too_similar(a: str, b: str) -> bool:
    ta, tb = content_tokens(a), content_tokens(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / min(len(ta), len(tb)) >= 0.7


def _foreign_share(notes: dict, out_lang: str) -> float:
    """Share of the note texts kept in another language than the minutes (a text replaced by
    its quote). The words of a translated summary cannot be compared with them."""
    texts = [it.get("text") or "" for key in ("decisions", "actions", "questions", "key_points") for it in notes.get(key) or []]
    if not texts:
        return 0.0
    langs = [langmod.detect(t, None)[0] for t in texts]
    return sum(1 for lang in langs if lang not in (None, out_lang)) / len(texts)


def build_minutes(
    notes: dict,
    transcript: dict,
    meta: dict,
    settings: Settings,
    client: OllamaClient | None,
) -> dict:
    out_lang = notes.get("output_language") or meta.get("output_language") or settings.app.output_language
    segments = transcript.get("segments", [])
    by_id = {s["id"]: s for s in segments}
    warnings = list(notes.get("warnings") or [])
    _, shares = langmod.dominant(segments)
    spoken = list(shares) or ([transcript["language"]] if transcript.get("language") else [])

    summary: str | None = None
    removed: list[dict] = []
    topics = notes.get("topics") or []
    method = notes.get("method", "rules")
    item_keys = ("decisions", "actions", "questions", "key_points")
    has_notes = any(notes.get(key) for key in item_keys)
    # Without a single verified note there is nothing to summarise: a model asked to do it
    # anyway writes plausible, invented content.
    if client is not None and settings.llm.enabled and method != "rules" and has_notes:
        numbers, people, blob = _fact_pool(notes, item_keys)
        numbers |= date_numbers(meta.get("started_at"))
        title = meta.get("title") or ""
        checks: dict[str, Any] = {"months": _months_of(notes, item_keys, blob, meta.get("started_at"))}
        if _foreign_share(notes, out_lang) <= 0.3:
            checks["source"] = support.stems(" ".join([blob, title, meta.get("agenda") or "", " ".join(people), meta.get("glossary") or ""]))
        notes_lines = []
        for key, label in (("decisions", "decision"), ("actions", "action"), ("questions", "question"), ("key_points", "key point")):
            for it in notes.get(key) or []:
                extra = ""
                if label == "action":
                    extra = f" | owner: {it.get('owner') or 'null'} | due: {it.get('due') or 'null'}"
                seg_ids = (it.get("evidence") or {}).get("segment_ids") or []
                where = f" | segment: S{seg_ids[0]}" if seg_ids else ""
                notes_lines.append(f"{it['id']} {label}: {it['text']}{extra}{where}")
        topic_lines = [
            f"- S{t['segment_ids'][0]}–S{t['segment_ids'][1]}: {t['title']}" + (f" — {t['summary']}" if t.get("summary") else "")
            for t in topics
            if t.get("segment_ids")
        ]

        try:
            result = client.generate(
                load_prompt("minutes", settings=settings),
                {
                    "title": title,
                    "meeting_date": (meta.get("started_at") or "")[:10] or "unknown",
                    "agenda": meta.get("agenda") or "(none)",
                    "glossary": glossary.prompt_block(glossary.merged(settings.paths.data_dir, meta.get("glossary"))),
                    "notes": "\n".join(notes_lines),
                    "topics": "\n".join(topic_lines) or "(none)",
                    "output_language_name": OUTPUT_LANGUAGE_NAMES[out_lang],
                },
            )
            kept, removed_summary = filter_sentences(result.data["summary"].strip(), numbers, people, blob, title, **checks)
            summary = kept or None
            removed += [dict(r, part="summary") for r in removed_summary]
            written = []
            for t in result.data["topics"]:
                first, last = sorted((t["first_segment_id"], t["last_segment_id"]))
                if first not in by_id or last not in by_id:
                    log.info("topic dropped: unknown segment id in %s–%s", first, last)
                    continue  # one wrong topic does not discard the others
                t_title, rem_title = filter_sentences(t["title"].strip(), numbers, people, blob, title, months=checks["months"])
                removed += [dict(r, part="topic") for r in rem_title]
                if not t_title:
                    continue
                t_summary, rem = filter_sentences((t.get("summary") or "").strip(), numbers, people, blob, title, **checks)
                removed += [dict(r, part="topic") for r in rem]
                if support.is_generic(t_summary) or _too_similar(t_summary, summary or "") or _too_similar(t_summary, t_title):
                    t_summary = ""  # nothing more than the title or the meeting summary
                written.append(
                    {
                        "title": t_title,
                        "summary": t_summary,
                        "segment_ids": [first, last],
                        "t_start": float(by_id[first]["t_start"]),
                        "t_end": float(by_id[last]["t_end"]),
                    }
                )
            if written:
                topics = sorted(written, key=lambda x: x["segment_ids"][0])
            if removed:
                warnings.append(encode("warn.sentences_removed", n=len(removed)))
            if summary is None:
                warnings.append("warn.summary_rules")
        except LLMError as exc:
            log.warning("minutes summary fell back to deterministic text: %s", exc)
            warnings.append(encode("warn.summary_rules"))
    for t in topics:
        if summary and _too_similar(t.get("summary") or "", summary):
            t["summary"] = ""
    if summary is None:
        summary = deterministic_summary(notes, out_lang, segments)

    minutes = {
        "schema_version": 2,
        "meeting_id": notes.get("meeting_id") or meta.get("meeting_id"),
        "title": meta.get("title") or notes.get("meeting_id"),
        "started_at": meta.get("started_at"),
        "duration_s": meta.get("duration_s") or transcript.get("duration_s"),
        "spoken_languages": spoken,
        "output_language": out_lang,
        "participants": [{"id": p.get("id"), "name": p["name"]} for p in meta.get("participants", []) if p.get("name")],
        "agenda": meta.get("agenda"),
        "summary": summary,
        "topics": topics,
        "decisions": notes.get("decisions", []),
        "action_items": notes.get("actions", []),
        "open_questions": notes.get("questions", []),
        "key_points": notes.get("key_points", []),
        "status": "draft",
        "method": method,
        "model": notes.get("model"),
        "warnings": list(dict.fromkeys(warnings)),
        "generated_at": now_iso(),
        "edited": False,
        "prompt": load_prompt("minutes", settings=settings).id if method != "rules" else None,
    }
    if removed:
        minutes["removed_sentences"] = removed
    errors = validation_errors("minutes", minutes)
    if errors:
        raise ValueError("minutes failed schema validation: " + "; ".join(errors[:5]))
    return minutes


def build_brief_text(minutes: dict) -> str:
    """Text read aloud: composed by code from the minutes as they are now, edits included."""
    return compose_brief(minutes)


def recompute_after_edit(minutes: dict) -> dict:
    """After a manual edit: keep schema validity, mark edited."""
    minutes["edited"] = True
    minutes["generated_at"] = minutes.get("generated_at") or now_iso()
    return minutes


__all__ = ["build_minutes", "build_brief_text", "check_text", "recompute_after_edit", "Any"]
