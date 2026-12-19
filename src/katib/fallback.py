"""Extraction without a language model (Ollama missing or failing).

It only keeps what the rules can recognise with some certainty: explicit commitments
("I'll…", "<Name> will…", "<Name>, can you…?"), proposals followed by agreement,
explicit decisions, and questions left unresolved. Item texts are the verbatim
sentences (the rules cannot translate or rephrase) and every item is marked
``source: rules``. Recall is lower than with the model; the UI says so.
"""

from __future__ import annotations

from .commitments import Candidate, detect
from .grounding import RawItem

LABELS = {
    "fr": {"discussion": "Discussion", "no_decision": "Aucune décision explicite n'a été détectée."},
    "en": {"discussion": "Discussion", "no_decision": "No explicit decision was detected."},
    "ar": {"discussion": "نقاش", "no_decision": "لم يتم رصد أي قرار صريح."},
}


def candidates_to_raw_items(cands: list[Candidate]) -> list[RawItem]:
    items: list[RawItem] = []
    action_segments: set[int] = set()
    answered = {sid for c in cands if c.kind == "question" for sid in c.support_segment_ids}
    for c in cands:
        if c.kind == "action":
            if c.strength != "strong" or c.segment_id in action_segments:
                continue
            action_segments.add(c.segment_id)
            items.append(RawItem("action", c.sentence, c.sentence, [c.segment_id], confidence="medium", source="rules"))
        elif c.kind == "decision":
            if c.strength != "strong":
                continue
            items.append(
                RawItem("decision", c.sentence, c.sentence, [c.segment_id], confidence="medium", source="rules", support_segment_ids=list(c.support_segment_ids))
            )
        elif c.kind == "question":
            if c.reason not in ("question left unresolved", "unresolved issue"):
                continue
            if c.reason == "unresolved issue" and c.segment_id in answered:
                continue  # the reply "not yet, we still need to decide" to a question already kept
            items.append(RawItem("question", c.sentence, c.sentence, [c.segment_id], confidence="medium", source="rules"))
    return items


def raw_items(segments: list[dict]) -> list[RawItem]:
    return candidates_to_raw_items(detect(segments))


def topics(segments: list[dict], lang: str) -> list[dict]:
    if not segments:
        return []
    labels = LABELS.get(lang, LABELS["en"])
    return [
        {
            "title": labels["discussion"],
            "summary": "",
            "segment_ids": [segments[0]["id"], segments[-1]["id"]],
            "t_start": float(segments[0]["t_start"]),
            "t_end": float(segments[-1]["t_end"]),
        }
    ]
