"""Reduce step: verified notes -> minutes.json, and minutes -> spoken brief text.

The model writes only the summary, the topic titles and the brief, in ONE call
(prompt ``minutes.v3``). Decisions, actions and questions are copied from the verified
notes by code. Every sentence of the model's text is checked on its own: a sentence
that mentions a number or a person absent from the notes is removed and recorded in
``minutes.removed_sentences``; the rest of the text is kept. Only when nothing usable
is left does the model get one retry, then a deterministic text is used.
"""

from __future__ import annotations

import re
from typing import Any

from . import glossary
from . import language as langmod
from .attribution import NAME_STOPWORDS, people_in, same_person
from .config import OUTPUT_LANGUAGE_NAMES, Settings
from .i18n import encode
from .llm import LLMError, OllamaClient
from .prompts import load_prompt
from .render import deterministic_brief, deterministic_summary, human_date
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


def filter_sentences(text: str, numbers: set[str], people: list[str], blob: str, title: str) -> tuple[str, list[dict]]:
    """Keep the sentences that pass ``check_text``; return (kept text, removed sentences)."""
    kept: list[str] = []
    removed: list[dict] = []
    for sent in split_sentences(text or ""):
        errs = check_text(sent, numbers, people, blob, title)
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


def brief_problems(text: str, owners: list[str]) -> tuple[list[str], list[str]]:
    """(blocking problems, soft warnings) of a spoken brief."""
    words = len(re.findall(r"\w+", text))
    errs = []
    if words < 40 or words > 280:
        errs.append(f"length is {words} words; write 120 to 200 words")
    if re.search(r"[*#\[\]|]", text):
        errs.append("contains markdown or symbols")
    missing = [o for o in owners if fold(o) not in fold(text)]
    soft = [f"does not mention the owners {missing}"] if missing else []
    return errs, soft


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
    brief_draft: str | None = None
    removed: list[dict] = []
    topics = notes.get("topics") or []
    method = notes.get("method", "rules")
    if client is not None and settings.llm.enabled and method != "rules":
        numbers, people, blob = _fact_pool(notes, ("decisions", "actions", "questions"))
        numbers |= date_numbers(meta.get("started_at"))
        title = meta.get("title") or ""
        notes_lines = []
        for key, label in (("decisions", "decision"), ("actions", "action"), ("questions", "question")):
            for it in notes.get(key, []):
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
        valid_ids = set(by_id)

        def validator(data: dict) -> list[str]:
            errs = []
            kept, _ = filter_sentences(data["summary"], numbers, people, blob, title)
            if not kept:
                errs.append("every summary sentence mentions numbers or people that are not in the notes")
            for i, t in enumerate(data["topics"]):
                if t["first_segment_id"] not in valid_ids or t["last_segment_id"] not in valid_ids:
                    errs.append(f"topics/{i}: unknown segment id")
                elif t["first_segment_id"] > t["last_segment_id"]:
                    errs.append(f"topics/{i}: first_segment_id > last_segment_id")
            return errs

        try:
            result = client.generate(
                load_prompt("minutes", settings=settings),
                {
                    "title": title,
                    "meeting_date": (meta.get("started_at") or "")[:10] or "unknown",
                    "agenda": meta.get("agenda") or "(none)",
                    "glossary": glossary.prompt_block(glossary.merged(settings.paths.data_dir, meta.get("glossary"))),
                    "notes": "\n".join(notes_lines) or "(no decisions, actions or questions)",
                    "topics": "\n".join(topic_lines) or "(none)",
                    "output_language_name": OUTPUT_LANGUAGE_NAMES[out_lang],
                },
                validator=validator,
            )
            summary, removed_summary = filter_sentences(result.data["summary"].strip(), numbers, people, blob, title)
            removed += [dict(r, part="summary") for r in removed_summary]
            if result.data["topics"]:
                topics = []
                for t in sorted(result.data["topics"], key=lambda x: x["first_segment_id"]):
                    t_summary, rem = filter_sentences((t.get("summary") or "").strip(), numbers, people, blob, title)
                    removed += [dict(r, part="topic") for r in rem]
                    if _too_similar(t_summary, summary):
                        t_summary = ""  # a topic must not repeat the meeting summary
                    topics.append(
                        {
                            "title": t["title"].strip(),
                            "summary": t_summary,
                            "segment_ids": [t["first_segment_id"], t["last_segment_id"]],
                            "t_start": float(by_id[t["first_segment_id"]]["t_start"]),
                            "t_end": float(by_id[t["last_segment_id"]]["t_end"]),
                        }
                    )
            brief_raw = (result.data.get("brief") or "").strip()
            if brief_raw:
                brief_kept, rem = filter_sentences(brief_raw, numbers, people, blob + " " + summary, title)
                removed += [dict(r, part="brief") for r in rem]
                owners = [a["owner"] for a in notes.get("actions", []) if a.get("owner")]
                errs, soft = brief_problems(brief_kept, owners)
                if not errs:
                    brief_draft = brief_kept
                    if soft:
                        log.info("brief: %s", "; ".join(soft))
            if removed:
                warnings.append(encode("warn.sentences_removed", n=len(removed)))
        except LLMError as exc:
            log.warning("minutes summary fell back to deterministic text: %s", exc)
            warnings.append(encode("warn.summary_rules"))
    for t in topics:
        if summary and _too_similar(t.get("summary") or "", summary):
            t["summary"] = ""
    if summary is None:
        summary = deterministic_summary(notes, out_lang)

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
        "status": "draft",
        "method": method,
        "model": notes.get("model"),
        "warnings": list(dict.fromkeys(warnings)),
        "generated_at": now_iso(),
        "edited": False,
        "prompt": load_prompt("minutes", settings=settings).id if method != "rules" else None,
    }
    if brief_draft:
        minutes["brief_draft"] = brief_draft
    if removed:
        minutes["removed_sentences"] = removed
    errors = validation_errors("minutes", minutes)
    if errors:
        raise ValueError("minutes failed schema validation: " + "; ".join(errors[:5]))
    return minutes


def build_brief_text(minutes: dict, settings: Settings, client: OllamaClient | None) -> tuple[str, list[str]]:
    """Return (brief text, warnings)."""
    warnings: list[str] = []
    out_lang = minutes.get("output_language") or settings.app.output_language
    if minutes.get("brief_draft") and not minutes.get("edited"):
        return minutes["brief_draft"], warnings  # written and checked with the minutes (same call)
    if client is not None and settings.llm.enabled and minutes.get("method") != "rules":
        numbers, people, blob = _fact_pool(minutes, ("decisions", "action_items", "open_questions"))
        numbers |= date_numbers(minutes.get("started_at"))
        owners = [a["owner"] for a in minutes.get("action_items", []) if a.get("owner")]
        full_blob = blob + " " + (minutes.get("summary") or "")
        title = minutes.get("title") or ""

        def validator(data: dict) -> list[str]:
            kept, _ = filter_sentences(data["text"], numbers, people, full_blob, title)
            errs, _soft = brief_problems(kept, owners)
            return errs

        lines = [f"Summary: {minutes.get('summary', '')}"]
        for d in minutes.get("decisions", []):
            lines.append(f"Decision: {d['text']}")
        for a in minutes.get("action_items", []):
            due = human_date(a["due"], out_lang) if a.get("due") else "no deadline stated"
            lines.append(f"Action: {a['text']} | owner: {a.get('owner') or 'not stated'} | deadline: {due}")
        for q in minutes.get("open_questions", []):
            lines.append(f"Open question: {q['text']}")
        try:
            result = client.generate(
                load_prompt("tts_brief"),
                {"title": minutes.get("title") or "", "minutes": "\n".join(lines), "output_language_name": OUTPUT_LANGUAGE_NAMES[out_lang]},
                validator=validator,
            )
            kept, _ = filter_sentences(result.data["text"].strip(), numbers, people, full_blob, title)
            return kept, warnings
        except LLMError as exc:
            log.warning("brief fell back to deterministic text: %s", exc)
            warnings.append(encode("warn.brief_rules"))
    return deterministic_brief(minutes), warnings


def recompute_after_edit(minutes: dict) -> dict:
    """After a manual edit: keep schema validity, mark edited."""
    minutes["edited"] = True
    minutes["generated_at"] = minutes.get("generated_at") or now_iso()
    return minutes


__all__ = ["build_minutes", "build_brief_text", "check_text", "recompute_after_edit", "Any"]
