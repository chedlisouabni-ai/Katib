"""Notes extraction: rules mode, model mode with a scripted Ollama, fallbacks and stability."""

import json

import pytest

from katib import i18n
from katib import extraction
from katib.schema import validation_errors

from .conftest import FakeOllama, user_message


def actions_by_segment(notes):
    return {tuple(a["evidence"]["segment_ids"]): a for a in notes["actions"]}


def test_rules_mode_on_the_demo(settings, demo_transcript, demo_meta):
    notes = extraction.build_notes(demo_transcript, demo_meta, settings, None)
    assert not validation_errors("notes", notes)
    assert notes["method"] == "rules"
    owners = sorted(a["owner"] or "?" for a in notes["actions"])
    assert owners == ["Amina", "Nour", "Sami", "Sami", "Sami"] or owners == ["Amina", "Nour", "Sami", "Sami"]
    assert all("treasurer" not in (a["owner"] or "").lower() for a in notes["actions"])
    assert all("treasurer" not in (a.get("recipient") or "").lower() for a in notes["actions"])
    nour = next(a for a in notes["actions"] if a["owner"] == "Nour")
    assert nour["recipient"] == "Amina" and nour["due"] == "2026-11-28"
    assert len(notes["decisions"]) >= 2
    assert any("backup" in q["evidence"]["quote"].lower() for q in notes["questions"])
    assert notes["stats"]["grounding_rate"] == 1.0


def _extract_answer(payload):
    text = user_message(payload)
    items = [
        {"kind": "decision", "text": "The workshop moves to December 5.", "segment_ids": [2], "quote": "Let's move the workshop to December fifth.", "owner": None, "recipient": None, "due_text": None, "confidence": "high"},
        {"kind": "action", "text": "The treasurer sends the announcement draft.", "segment_ids": [6], "quote": "Nour will draft the announcement and send it to me by November twenty-eighth.", "owner": "the treasurer", "recipient": "the treasurer", "due_text": "November twenty-eighth", "confidence": "high"},
        {"kind": "action", "text": "The treasurer gives the exact balance.", "segment_ids": [12], "quote": "I'll ask the treasurer for the exact balance tomorrow.", "owner": "the treasurer", "recipient": None, "due_text": "tomorrow", "confidence": "high"},
        {"kind": "action", "text": "Sami confirms the AV equipment.", "segment_ids": [3], "quote": "I'll confirm the AV equipment by November twenty-second.", "owner": "Sami", "recipient": None, "due_text": "November twenty-second", "confidence": "high"},
        {"kind": "action", "text": "Hire a DJ.", "segment_ids": [9], "quote": "We will hire a DJ for the party.", "owner": "Sami", "recipient": None, "due_text": None, "confidence": "high"},
    ]
    assert "[S" in text
    return {
        "items": items,
        "candidate_review": [{"segment_id": 7, "label": "none", "reason": "relay of Nour's task"}],
        "topics": [{"title": "Workshop planning", "summary": "Date, venue, budget.", "first_segment_id": 0, "last_segment_id": 16}],
    }


def test_model_mode_is_grounded_and_corrected(llm_settings, demo_transcript, demo_meta):
    fake = FakeOllama(extract=_extract_answer)
    notes = extraction.build_notes(demo_transcript, demo_meta, llm_settings, fake.client(llm_settings))
    assert not validation_errors("notes", notes)
    assert notes["method"] in ("llm", "mixed")
    payload = fake.calls_of("extract")[0]
    assert payload["options"]["temperature"] == 0 and payload["options"]["seed"] == 42
    acts = actions_by_segment(notes)
    assert acts[(6,)]["owner"] == "Nour" and acts[(6,)]["recipient"] == "Amina"
    assert acts[(12,)]["owner"] == "Amina"
    assert acts[(11,)]["evidence"]["t_start"] >= 54.0, "timestamp recomputed from the real segment"
    # Invented quote rejected, not silently dropped.
    assert any("DJ" in r.get("quote", "") or "DJ" in r.get("text", "") for r in notes["rejected"])
    # The venue booking was missed by the model: the rules add it back, flagged.
    venue = [a for a in notes["actions"] if "venue" in a["evidence"]["quote"].lower()]
    assert venue and venue[0]["owner"] == "Sami" and "added_by_rules" in venue[0]["flags"]
    assert all("treasurer" not in (a["owner"] or "").lower() for a in notes["actions"])
    # The invented "DJ" item claimed segment 9: it must not hide the real catering decision there.
    catering = [d for d in notes["decisions"] if 9 in d["evidence"]["segment_ids"]]
    assert catering and "added_by_rules" in catering[0]["flags"]


def test_model_mode_is_stable(llm_settings, demo_transcript, demo_meta):
    fake = FakeOllama(extract=_extract_answer)
    runs = [extraction.build_notes(demo_transcript, demo_meta, llm_settings, fake.client(llm_settings)) for _ in range(3)]
    sig = [json.dumps({k: r[k] for k in ("decisions", "actions", "questions")}, sort_keys=True) for r in runs]
    assert len(set(sig)) == 1


def test_invalid_model_output_falls_back_to_rules(llm_settings, demo_transcript, demo_meta):
    fake = FakeOllama(extract="this is not json")
    notes = extraction.build_notes(demo_transcript, demo_meta, llm_settings, fake.client(llm_settings))
    assert not validation_errors("notes", notes)
    assert len(fake.calls_of("extract")) == 2, "one retry with the validation error, then fallback"
    assert notes["warnings"]
    assert any(a["owner"] == "Nour" for a in notes["actions"])


def test_ollama_down_uses_rules_with_a_warning(llm_settings, demo_transcript, demo_meta):
    fake = FakeOllama()
    fake.server_up = False
    notes = extraction.build_notes(demo_transcript, demo_meta, llm_settings, fake.client(llm_settings))
    assert notes["method"] == "rules"
    assert any("Ollama" in w or "rules" in w for w in i18n.render_all(notes["warnings"]))


@pytest.mark.parametrize("name", ["legacy-en-asr"])
def test_unknown_speakers_never_get_invented_owners(settings, name):
    from .conftest import load_gold_transcript

    t = load_gold_transcript(name)
    notes = extraction.build_notes(t, {"meeting_id": name, "title": name, "started_at": "2026-11-09"}, settings, None)
    for a in notes["actions"]:
        if a["owner_basis"] in ("speaker_first_person",):
            pytest.fail("no speaker labels: a first-person commitment cannot have an owner")
    av = next(a for a in notes["actions"] if "AV" in a["evidence"]["quote"])
    assert av["owner"] is None and av["due"] == "2026-11-22"
    venue = next(a for a in notes["actions"] if "venue" in a["evidence"]["quote"].lower())
    assert venue["owner"] == "Sami"


def test_darija_latin_meeting_is_processed(settings):
    t = {
        "schema_version": 2,
        "segments": [
            {"id": 0, "t_start": 0, "t_end": 4, "text": "Sami, tnajem tab3ath el devis ghodwa?", "speaker": "Amina", "lang": "aeb"},
            {"id": 1, "t_start": 4, "t_end": 8, "text": "Ey, nab3thou ghodwa inchallah.", "speaker": "Sami", "lang": "aeb"},
        ],
    }
    notes = extraction.build_notes(t, {"meeting_id": "d", "title": "d", "started_at": "2026-11-09"}, settings, None)
    assert not validation_errors("notes", notes)
    assert any(a["owner"] == "Sami" for a in notes["actions"])
