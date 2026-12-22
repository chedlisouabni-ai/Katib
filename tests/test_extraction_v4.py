"""Lot 3: shorter extraction answer (prompt v4), placeholder subjects, times kept as said."""

from __future__ import annotations

import copy

import pytest

from katib import extraction, summarize
from katib.config import set_settings
from katib.prompts import load_prompt
from katib.schema import validation_errors
from katib.textnorm import numbers_in

from .conftest import FakeOllama, user_message

# A v4-style answer: no null keys, only rejected candidates reviewed, topics without summary.
V4_ANSWER = {
    "items": [
        {"kind": "decision", "text": "Le workshop est déplacé au 5 décembre.", "segment_ids": [2], "quote": "Let's move the workshop to December fifth.", "confidence": "high"},
        {"kind": "action", "text": "Le speaker confirmera l'équipement AV avant le 22 novembre.", "segment_ids": [11], "quote": "I'll confirm the AV equipment by November twenty-second.", "due_text": "by November twenty-second", "confidence": "high"},
        {"kind": "action", "text": "L'owner demandera le solde exact au trésorier demain.", "segment_ids": [12], "quote": "I'll ask the treasurer for the exact balance tomorrow.", "due_text": "tomorrow", "confidence": "high"},
        {"kind": "decision", "text": "On se réunit mercredi prochain à 18h pour tout revoir.", "segment_ids": [15], "quote": "Let's meet again next Wednesday at six to review everything.", "confidence": "medium"},
    ],
    "candidate_review": [{"segment_id": 7, "label": "none", "reason": "relay of Nour's task"}],
    "topics": [{"title": "Organisation du workshop", "first_segment_id": 0, "last_segment_id": 16}],
}


def test_v5_is_the_default_and_older_prompts_stay_selectable(settings):
    assert load_prompt("extract_notes").id == "extract_notes.v5"
    assert load_prompt("minutes").id == "minutes.v5"
    set_settings(settings.with_overrides(llm={"extract_prompt": "v3", "minutes_prompt": "v3"}))
    assert load_prompt("extract_notes").id == "extract_notes.v3"
    assert load_prompt("minutes").id == "minutes.v3"


def test_v4_schema_accepts_the_short_answer_that_v3_refused():
    assert not validation_errors("llm/extract_output_v4", V4_ANSWER)
    assert validation_errors("llm/extract_output", V4_ANSWER)  # v3 requires owner/recipient/due_text


def test_v4_prompt_asks_for_a_shorter_answer(settings):
    p = load_prompt("extract_notes", "v4")
    assert p.output_schema == "llm/extract_output_v4"
    system, _ = p.render(**{k: "x" for k in p.placeholders()})
    assert "ONLY the candidates that are NOT" in system
    assert '"recipient": null' not in system and '"summary"' not in system
    assert "never \"18 h\"" in system


def test_times_glued_to_letters_are_numbers():
    assert numbers_in("à 18h") == {"18"}
    assert numbers_in("18h30") == {"18", "30"}
    assert numbers_in("at 6pm") == {"6"}
    assert numbers_in("18:00") == {"18"}
    assert numbers_in("December 5th") == {"5"}


@pytest.fixture
def unnamed_demo(demo_transcript):
    t = copy.deepcopy(demo_transcript)
    for s in t["segments"]:
        s["speaker"] = None  # no diarization: "I'll …" has no known owner
    return t


def test_short_answer_end_to_end(llm_settings, unnamed_demo, demo_meta):
    fake = FakeOllama(extract=V4_ANSWER)
    notes = extraction.build_notes(unnamed_demo, dict(demo_meta, output_language="fr"), llm_settings, fake.client(llm_settings))
    assert not validation_errors("notes", notes)
    by_seg = {tuple(i["evidence"]["segment_ids"])[0]: i for k in ("decisions", "actions") for i in notes[k]}
    # placeholder subject replaced, owner still unknown
    assert by_seg[11]["text"].startswith("L'intervenant confirmera") and by_seg[11]["owner"] is None
    assert by_seg[12]["text"].startswith("L'intervenant demandera") and by_seg[12]["owner"] is None
    # "at six" -> "18h" is a number the quote does not state: the quote is kept instead
    assert "18" not in by_seg[15]["text"]
    assert any(f.startswith("text_replaced_by_quote(numbers:18") for f in by_seg[15]["flags"])
    # candidates the model did not mention are still covered by the rules
    assert any("added_by_rules" in a["flags"] for a in notes["actions"])
    # topics come back without a summary
    assert notes["topics"] and all(not t.get("summary") for t in notes["topics"])


def test_minutes_prompt_gets_segments_and_titles_only(llm_settings, unnamed_demo, demo_meta):
    seen = {}

    def minutes(payload):
        seen["user"] = user_message(payload)
        return {"summary": "Le workshop est déplacé au 5 décembre. On se revoit mercredi prochain à 18h.", "topics": []}

    fake = FakeOllama(extract=V4_ANSWER, minutes=minutes)
    meta = dict(demo_meta, output_language="fr")
    notes = extraction.build_notes(unnamed_demo, meta, llm_settings, fake.client(llm_settings))
    m = summarize.build_minutes(notes, unnamed_demo, meta, llm_settings, fake.client(llm_settings))
    assert "| segment: S2" in seen["user"]
    assert "- S0–S16: Organisation du workshop\n" in seen["user"] + "\n"
    assert m["prompt"] == "minutes.v5"
    # the invented 18 h is removed, the verified sentence is kept
    assert m["summary"] == "Le workshop est déplacé au 5 décembre."
    assert any("18" in r["sentence"] for r in m["removed_sentences"])
