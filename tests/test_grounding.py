"""Quote verification, code-side timestamps, attribution checks and de-duplication."""

from datetime import date

from katib import grounding
from katib.grounding import GroundingContext, RawItem, TranscriptIndex


def ctx(transcript, names=("Amina", "Sami", "Nour")):
    return GroundingContext(transcript["segments"], date(2026, 11, 9), set(names))


def by_quote(items, needle):
    return next(i for i in items if needle in i["evidence"]["quote"])


def test_exact_quote_found_with_its_own_segment(demo_transcript):
    idx = TranscriptIndex(demo_transcript["segments"])
    m = idx.find("I'll confirm the AV equipment by November twenty-second.")
    assert m and m.segment_ids == [11] and m.kind == "exact"
    assert m.t_start >= 54.37 - 0.01 and m.t_end <= 58.42 + 0.01


def test_fuzzy_quote_maps_back_to_verbatim_words(demo_transcript):
    idx = TranscriptIndex(demo_transcript["segments"])
    m = idx.find("I will confirm the AV equipment by November 22")
    assert m is not None and m.segment_ids == [11]
    assert "AV equipment" in m.text


def test_invented_quote_is_rejected(demo_transcript):
    items, rejected = grounding.ground_items(
        [RawItem("action", "Hire a DJ", "We will hire a DJ for the party.", [9], owner="Sami")], ctx(demo_transcript)
    )
    assert items == []
    assert rejected and "quote" in rejected[0]["reason"].lower() or "citation" in rejected[0]["reason"].lower()


def test_timestamp_is_computed_from_the_segment_that_contains_the_quote(demo_transcript):
    # The model claims segment 3; the words are in segment 11. The code must use 11.
    items, _ = grounding.ground_items(
        [RawItem("action", "Confirm AV", "I'll confirm the AV equipment by November twenty-second.", [3])], ctx(demo_transcript)
    )
    ev = items[0]["evidence"]
    assert ev["segment_ids"] == [11]
    assert abs(ev["t_start"] - 54.37) < 3.0 and ev["t_start"] >= 54.37 - 0.01
    seg3 = demo_transcript["segments"][3]
    assert not (seg3["t_start"] <= ev["t_start"] <= seg3["t_end"]), "no timestamp borrowed from another segment"


def test_owner_and_recipient_are_checked_against_the_quote(demo_transcript):
    items, _ = grounding.ground_items(
        [
            RawItem("action", "The treasurer sends the announcement", "Nour will draft the announcement and send it to me by November twenty-eighth.", [6], owner="the treasurer", recipient="the treasurer"),
            RawItem("action", "Treasurer gives the balance", "I'll ask the treasurer for the exact balance tomorrow.", [12], owner="the treasurer"),
        ],
        ctx(demo_transcript),
    )
    nour = by_quote(items, "Nour will draft")
    assert nour["owner"] == "Nour" and nour["recipient"] == "Amina"
    assert nour["due"] == "2026-11-28"
    ask = by_quote(items, "ask the treasurer")
    assert ask["owner"] == "Amina" and ask["owner_basis"] == "speaker_first_person"
    assert ask["due"] == "2026-11-10"
    assert "treasurer" not in (ask.get("owner") or "").lower()
    # The text written by the model named the wrong person: it is replaced by the quote.
    assert "treasurer" not in nour["text"].lower() or nour["text"] == nour["evidence"]["quote"]


def test_due_date_only_from_the_quote(demo_transcript):
    items, _ = grounding.ground_items(
        [RawItem("action", "Confirm AV by December 1", "I'll confirm the AV equipment", [11], due_text="December 1")], ctx(demo_transcript)
    )
    assert items[0]["due"] in (None, "2026-11-22")
    assert items[0]["due"] != "2026-12-01", "a deadline absent from the evidence is never kept"


def test_hypothesis_is_not_accepted_as_decision(demo_transcript):
    items, rejected = grounding.ground_items(
        [RawItem("decision", "Workshop on 22 November", "Je pensais au vingt-deux novembre.", [1])], ctx(demo_transcript)
    )
    assert not items and rejected


def test_request_and_acceptance_merge_into_one_confirmed_action(demo_transcript):
    items, _ = grounding.ground_items(
        [
            RawItem("action", "Book the venue", "Sami, can you book the venue by November twentieth?", [4]),
            RawItem("action", "Book the venue", "Yes, I'll book the venue by November twentieth.", [5]),
        ],
        ctx(demo_transcript),
    )
    merged = grounding.dedupe(items)
    assert len(merged) == 1
    a = merged[0]
    assert a["owner"] == "Sami" and a["confidence"] == "high" and "owner_confirmed" in a["flags"]
    assert a["due"] == "2026-11-20"


def test_voice_label_answer_merges_with_named_request():
    segs = [
        {"id": 0, "t_start": 0.0, "t_end": 4.0, "text": "Sami, can you book the venue by November 20th?", "speaker": "Pers A"},
        {"id": 1, "t_start": 4.2, "t_end": 8.0, "text": "Yes, I'll book the venue by November 20th.", "speaker": "Pers B"},
    ]
    c = GroundingContext(segs, date(2026, 11, 9), {"Sami"})
    items, _ = grounding.ground_items(
        [RawItem("action", "Book", segs[0]["text"], [0], source="rules"), RawItem("action", "Book", segs[1]["text"], [1], source="rules")], c
    )
    merged = grounding.dedupe(items)
    assert len(merged) == 1 and merged[0]["owner"] == "Sami"
    assert any(f.startswith("voice_label_answered") for f in merged[0]["flags"])


def test_distinct_actions_never_vanish_in_dedupe(demo_transcript):
    items, _ = grounding.ground_items(
        [
            RawItem("action", "Confirm AV", "I'll confirm the AV equipment by November twenty-second.", [11]),
            RawItem("action", "Ask treasurer", "I'll ask the treasurer for the exact balance tomorrow.", [12]),
        ],
        ctx(demo_transcript),
    )
    assert len(grounding.dedupe(items)) == 2
