"""Minutes reliability: request/acceptance/rephrase/new-action dedupe, question dedupe,
faithful restatements, glossary name corrections, distinct summary and topics."""

from __future__ import annotations

from katib import glossary, grounding
from katib.grounding import GroundingContext, RawItem
from katib.pipeline import apply_name_corrections


def _segs(*lines):
    out, t = [], 0.0
    for i, (speaker, text) in enumerate(lines):
        out.append({"id": i, "t_start": t, "t_end": t + 4.0, "text": text, "speaker": speaker, "lang": "en", "words": []})
        t += 4.5
    return out


def _items(segments, raws):
    ctx = GroundingContext(segments, None, {"Sami", "Nour", "Amina"})
    verified, rejected = grounding.ground_items(raws, ctx)
    assert not rejected, rejected
    return grounding.dedupe(verified)


def test_acceptance_merges_into_the_request_without_diarization():
    segs = _segs(
        (None, "Sami, can you book the venue by November 20th? C'est urgent."),
        (None, "Yes, I'll book the venue by November 20th."),
    )
    merged = _items(segs, [
        RawItem("action", "Sami réserve la salle", "Sami, can you book the venue by November 20th", [0], owner="Sami"),
        RawItem("action", "Réserver la salle", "Yes, I'll book the venue by November 20th", [1], source="rules"),
    ])
    assert len(merged) == 1
    a = merged[0]
    assert a["owner"] == "Sami" and a["owner_basis"] == "addressed"
    assert "accepted_in_next_segment" in a["flags"]
    assert a["merged_from"][0]["relation"] == "acceptance"


def test_a_genuinely_new_action_by_the_same_voice_is_kept():
    segs = _segs(
        (None, "Sami, can you book the venue by November 20th?"),
        (None, "Yes, I'll book the venue by November 20th."),
        (None, "I'll confirm the AV equipment by November 22nd."),
    )
    merged = _items(segs, [
        RawItem("action", "Sami réserve la salle", "Sami, can you book the venue by November 20th", [0], owner="Sami"),
        RawItem("action", "Réserver la salle", "Yes, I'll book the venue by November 20th", [1]),
        RawItem("action", "Confirmer le matériel AV", "I'll confirm the AV equipment by November 22nd", [2]),
    ])
    assert len(merged) == 2
    av = merged[1]
    assert av["owner"] is None, "an unknown owner, never an invented one"


def test_rephrased_question_is_listed_once():
    segs = _segs(
        ("Pers B", "One more thing. Do we have a backup date if the venue is unavailable?"),
        ("Pers A", "Not yet. We still need to decide on a backup date."),
    )
    merged = _items(segs, [
        RawItem("question", "Avons-nous une date de repli ?", "Do we have a backup date if the venue is unavailable?", [0]),
        RawItem("question", "Il faut décider d'une date de repli.", "We still need to decide on a backup date.", [1]),
    ])
    assert len(merged) == 1
    assert merged[0]["merged_from"][0]["relation"] == "rephrase"


def test_different_questions_stay_separate():
    segs = _segs(
        (None, "Do we have a backup date if the venue is unavailable?"),
        (None, "And who pays for the catering?"),
    )
    merged = _items(segs, [
        RawItem("question", "Date de repli ?", "Do we have a backup date if the venue is unavailable?", [0]),
        RawItem("question", "Qui paie le traiteur ?", "And who pays for the catering?", [1]),
    ])
    assert len(merged) == 2


def test_the_speaker_restating_i_will_is_not_an_invented_person():
    segs = _segs((None, "I'll confirm the AV equipment by November 22nd."))
    merged = _items(segs, [RawItem("action", "L'intervenant confirmera l'équipement AV d'ici le 22 novembre.", "I'll confirm the AV equipment by November 22nd", [0])])
    a = merged[0]
    assert a["text"].startswith("L'intervenant"), a["flags"]
    assert a["owner"] is None


def test_glossary_corrects_known_names_and_keeps_the_original():
    entries = glossary.parse("Nour; Sami; cap = plafonner")
    tr = {"segments": [
        {"id": 0, "t_start": 0, "t_end": 3, "text": "Nur will draft the announcement. Mercy Nur.",
         "words": [{"w": "Nur", "s": 0.0, "e": 0.3, "p": 0.9}, {"w": "will", "s": 0.3, "e": 0.5, "p": 0.9}, {"w": "Nur.", "s": 2.5, "e": 2.8, "p": 0.9}]},
        {"id": 1, "t_start": 3, "t_end": 5, "text": "Amine is here.", "words": []},
    ]}
    n = apply_name_corrections(tr, entries)
    seg = tr["segments"][0]
    assert n == 2 and seg["text"] == "Nour will draft the announcement. Mercy Nour."
    assert seg["text_raw"].startswith("Nur will") and seg["corrections"][0] == {"from": "Nur", "to": "Nour", "score": 0.86}
    assert [w["w"] for w in seg["words"]] == ["Nour", "will", "Nour."]
    assert "text_raw" not in tr["segments"][1], "a different real name is never changed"


def test_glossary_translations_reach_the_prompt(tmp_path):
    glossary.save_global(tmp_path, "cap = plafonner\nNour")
    entries = glossary.merged(tmp_path, "Amina, cap = limiter")
    block = glossary.prompt_block(entries)
    assert "cap = limiter" in block and "Nour" in block and "plafonner" not in block, "the meeting's own entry wins"
    assert glossary.names(entries) == {"Nour", "Amina"}


def test_topic_summary_never_repeats_the_meeting_summary(storage, llm_settings, demo_transcript):
    from katib.pipeline import Pipeline
    from katib.storage import Storage

    from .conftest import FakeOllama
    from .test_extraction import _extract_answer

    summary = "L'atelier est déplacé au 5 décembre et le traiteur est plafonné à 300 dinars."
    fake = FakeOllama(
        extract=_extract_answer,
        minutes={"summary": summary, "topics": [{"title": "Atelier", "summary": summary, "first_segment_id": 0, "last_segment_id": 16}], "brief": ""},
    )
    pipe = Pipeline(Storage(llm_settings), llm_settings, fake.client(llm_settings))
    mid = pipe.create_from_transcript(demo_transcript, title="Démo", started_at="2026-11-09", output_language="fr")
    minutes = pipe.minutes(mid)
    assert minutes["summary"] == summary
    assert minutes["topics"][0]["summary"] == ""


def test_meeting_date_numbers_are_allowed_in_the_summary():
    """Lot 3 benchmark: "réunion du 19 décembre 2026" was removed although the date is the
    meeting date the model is given. Its numbers are allowed; other numbers still are not."""
    from katib.summarize import check_text, date_numbers

    nums = {"5", "300"} | date_numbers("2026-12-19T21:52:08")
    assert check_text("Réunion du 19 décembre 2026 : workshop le 5, budget 300 dinars.", nums, [], "", "") == []
    assert check_text("Budget de 450 dinars.", nums, [], "", "")
    assert date_numbers("") == set() and date_numbers("hier") == set()


def test_markdown_warnings_are_rendered_not_coded():
    from katib.i18n import encode
    from katib.render import render_minutes_markdown as minutes_markdown

    md = minutes_markdown({"title": "x", "output_language": "fr", "warnings": [encode("warn.sentences_removed", n=1)], "decisions": [], "action_items": [], "open_questions": []})
    assert "warn.sentences_removed" not in md and "1 phrase" in md
