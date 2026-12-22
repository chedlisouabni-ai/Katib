"""Nothing in the minutes, the spoken brief or an answer that the recording does not say.

Most cases come from real recordings where the model filled empty notes with typical
meeting content (a financial report to send, a next meeting date).
"""

from __future__ import annotations

from datetime import date

import pytest

from katib import extraction, grounding, support
from katib.dates import resolve
from katib.grounding import GroundingContext, RawItem
from katib.pipeline import Pipeline
from katib.render import compose_brief, deterministic_summary
from katib.retrieval import answer_question, question_language
from katib.storage import Storage
from katib.summarize import build_minutes

from .conftest import FakeOllama, user_message

INVENTED = "Voici les points d'action : l'envoi d'un rapport financier à la direction n'a pas de responsable. La réunion du vingt novembre reste à confirmer."


def segs(*lines, lang="fr"):
    return [
        {"id": i, "t_start": i * 4.0, "t_end": i * 4.0 + 3.5, "text": t, "speaker": who, "lang": lang}
        for i, (who, t) in enumerate(line if isinstance(line, tuple) else (None, line) for line in lines)
    ]


def transcript(*lines, lang="fr"):
    s = segs(*lines, lang=lang)
    return {"schema_version": 2, "meeting_id": "m", "duration_s": s[-1]["t_end"], "language": lang, "segments": s}


META = {"meeting_id": "m", "title": "Point hebdo", "started_at": "2026-12-20T10:00:00", "participants": [], "output_language": "fr"}
CHAT = ("Bonjour, je fais un essai du microphone.", "Il fait froid à Tunis aujourd'hui.", "Voilà, je coupe.")


# ---------------------------------------------------------------- minutes and brief
def test_no_verified_note_means_no_model_text(llm_settings):
    """The model is not even asked to summarise empty notes."""
    fake = FakeOllama(extract={"items": [], "candidate_review": [], "topics": []}, minutes={"summary": INVENTED, "topics": []})
    client = fake.client(llm_settings)
    t = transcript(*CHAT)
    notes = extraction.build_notes(t, META, llm_settings, client)
    minutes = build_minutes(notes, t, META, llm_settings, client)
    assert not fake.calls_of("minutes")
    text = minutes["summary"] + " " + compose_brief(minutes)
    assert "rapport" not in text and "novembre" not in text
    assert "20 décembre" in compose_brief(minutes), "the real date of the meeting"
    assert CHAT[0].rstrip(".") in minutes["summary"], "a very short recording is quoted"


def test_unsupported_sentence_and_wrong_month_are_removed(llm_settings):
    t = transcript("Le serveur est tombé en panne lundi matin.", "On a perdu les commandes du site.")
    extract = {
        "items": [],
        "candidate_review": [],
        "topics": [{"title": "Panne du serveur", "first_segment_id": 0, "last_segment_id": 1}],
        "key_points": [{"text": "Le serveur est tombé en panne lundi matin.", "segment_id": 0, "quote": "Le serveur est tombé en panne lundi matin."}],
    }
    summary = "Le serveur est tombé en panne lundi. La direction attend un rapport financier détaillé. La réunion du vingt novembre portait sur le serveur."
    minutes_answer = {"summary": summary, "topics": [{"title": "Panne du serveur", "summary": "Une discussion a eu lieu.", "first_segment_id": 0, "last_segment_id": 1}]}
    fake = FakeOllama(extract=extract, minutes=minutes_answer)
    client = fake.client(llm_settings)
    notes = extraction.build_notes(t, META, llm_settings, client)
    minutes = build_minutes(notes, t, META, llm_settings, client)
    assert minutes["summary"] == "Le serveur est tombé en panne lundi."
    assert len(minutes["removed_sentences"]) == 2
    assert minutes["topics"][0]["summary"] == "", "a topic summary that says nothing is dropped"
    assert [k["id"] for k in minutes["key_points"]] == ["K1"]


def test_brief_restates_the_minutes_only():
    minutes = {
        "title": "Atelier",
        "started_at": "2026-12-20T10:00:00",
        "output_language": "fr",
        "summary": "L'atelier passe au 5 janvier.",
        "decisions": [{"text": "L'atelier passe au 5 janvier.", "confidence": "high"}, {"text": "Le budget est réduit", "confidence": "low"}],
        "action_items": [
            {"text": "Réserver la salle.", "owner": "Sami", "due": "2026-12-24", "confidence": "high"},
            {"text": "Appeler le traiteur", "owner": None, "due": None, "confidence": "medium"},
            {"text": "Déjà fait", "owner": "Nour", "due": None, "status": "done"},
        ],
        "open_questions": [{"text": "Qui anime ?"}],
    }
    text = compose_brief(minutes)
    assert text.count("5 janvier") == 1, "a decision already in the summary is not repeated"
    assert "Le budget est réduit, à confirmer." in text
    assert "Sami : Réserver la salle, pour le 24 décembre." in text
    assert "Responsable non précisé : Appeler le traiteur." in text
    assert "Nour" not in text and "Qui anime ?" in text and ".." not in text


@pytest.mark.parametrize("title", ["Enregistrement en direct", "Live recording"])
def test_brief_does_not_read_automatic_titles(title):
    text = compose_brief({"title": title, "started_at": "2026-12-20T10:00:00", "output_language": "fr", "summary": "Le site est en ligne.", "decisions": [], "action_items": [], "open_questions": []})
    assert title not in text and text.startswith("Résumé de la réunion du 20 décembre 2026.")


def test_deterministic_summary_in_each_language():
    for lang in ("fr", "en", "ar"):
        assert deterministic_summary({"decisions": [], "actions": [], "questions": []}, lang)


def test_support_ignores_inflection_and_generic_words():
    source = "Le serveur est tombé en panne lundi matin"
    assert not support.unsupported_words("La réunion évoque les pannes des serveurs.", source)
    assert support.unsupported_words("Un rapport financier sera envoyé à la direction.", source)
    assert support.is_generic("Une discussion a eu lieu.")
    assert support.months_in("le vingt novembre") == {11} and support.months_in("it may work") == set()


# ---------------------------------------------------------------- items
def ground(items, *lines, lang="fr"):
    ctx = GroundingContext(segs(*lines, lang=lang), date(2026, 12, 20), set())
    return grounding.ground_items(items, ctx)


def test_a_finished_task_is_not_an_action():
    ok, bad = ground([RawItem("action", "Envoyer le devis", "C'est fait, le devis est parti hier.", [0])], "C'est fait, le devis est parti hier.")
    assert not ok and bad[0]["reason"].startswith("already done")


def test_a_question_answered_yes_is_not_open():
    q = RawItem("question", "La salle est-elle réservée ?", "Est-ce que la salle est réservée ?", [0])
    ok, bad = ground([q], "Est-ce que la salle est réservée ?", "Oui, depuis hier.")
    assert not ok and bad[0]["reason"] == "answered in S1"
    ok, _ = ground([q], "Est-ce que la salle est réservée ?", "Non, pas encore.")
    assert len(ok) == 1


def test_a_question_settled_by_a_decision_is_not_open():
    lines = ("On garde quelle date pour l'atelier ?", "Le cinq janvier me va.", "D'accord, on a décidé, l'atelier garde la date du cinq janvier.")
    items = [
        RawItem("question", "Quelle date pour l'atelier ?", lines[0], [0]),
        RawItem("decision", "L'atelier garde la date du 5 janvier.", lines[2], [2], confidence="high"),
    ]
    ok, _ = ground(items, *lines)
    kept, dropped = grounding.drop_resolved_questions(grounding.dedupe(ok))
    assert [k["kind"] for k in kept] == ["decision"] and dropped[0]["reason"] == "answered in S2"


def test_key_points_need_their_passage():
    ctx = GroundingContext(segs("Les ventes ont baissé de dix pour cent.", "Il fait beau."), None, set())
    raw = [
        {"text": "Les ventes ont baissé de 10 %.", "quote": "Les ventes ont baissé de dix pour cent.", "segment_id": 0},
        {"text": "Les ventes ont baissé de 20 %.", "quote": "Les ventes ont baissé de dix pour cent.", "segment_id": 0},
        {"text": "La direction prépare un licenciement collectif.", "quote": "Il fait beau.", "segment_id": 1},
        {"text": "Un point inventé.", "quote": "phrase que personne n'a dite", "segment_id": 1},
    ]
    kept, rejected = grounding.ground_key_points(raw, ctx, [], "fr")
    assert [k["text"] for k in kept] == ["Les ventes ont baissé de 10 %."] and len(rejected) == 3


def test_one_wrong_segment_id_does_not_cost_a_second_answer(llm_settings):
    t = transcript("On a décidé de lancer le site lundi.", "Parfait, merci à tous.")
    answer = {
        "items": [{"kind": "decision", "text": "Le site est lancé lundi.", "segment_ids": [99], "quote": "On a décidé de lancer le site lundi.", "confidence": "high"}],
        "candidate_review": [],
        "topics": [{"title": "Site", "first_segment_id": 0, "last_segment_id": 77}],
    }
    fake = FakeOllama(extract=answer)
    notes = extraction.build_notes(t, META, llm_settings, fake.client(llm_settings))
    assert len(fake.calls_of("extract")) == 1 and len(notes["decisions"]) == 1 and notes["topics"] == []


def test_an_answer_cut_by_the_limit_splits_the_window(llm_settings):
    t = transcript(*[f"Phrase numéro {i} sur le projet." for i in range(8)])
    sizes = []

    def post(url, payload, timeout):
        n = user_message(payload).count("| unknown |")
        sizes.append(n)
        if n > 5:
            return {"message": {"content": '{"items": [{"kind"'}, "done_reason": "length"}
        return {"message": {"content": '{"items": [], "candidate_review": [], "topics": [], "key_points": []}'}}

    from katib.llm import OllamaClient

    client = OllamaClient(llm_settings.llm, transport=post, getter=lambda u, t: {"models": [{"name": llm_settings.llm.model}]})
    notes = extraction.build_notes(t, META, llm_settings, client)
    assert sizes == [8, 5, 4] and notes["stats"]["chunks"] == 2
    assert not any("chunk_failed" in w for w in notes["warnings"])


# ---------------------------------------------------------------- dates
@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("dans deux semaines", "2027-01-05"),
        ("in three days", "2026-12-25"),
        ("avant le 15", "2027-01-15"),
        ("before the 24th.", "2026-12-24"),
        ("ce soir", "2026-12-22"),
        ("vendredi dernier", None),
        ("by last Friday", None),
        ("pendant trois jours", None),
        ("avant le 15 personnes", None),
    ],
)
def test_relative_deadlines(said, expected):
    due = resolve(said, date(2026, 12, 22))
    assert (due.date if due else None) == expected


def test_no_problem_is_an_agreement():
    from katib.commitments import AGREEMENT, DISAGREE
    from katib.textnorm import fold

    assert AGREEMENT.search(fold("No problem.")) and not DISAGREE.search(fold("No problem."))
    assert AGREEMENT.search(fold("Bien sûr, ça marche."))
    assert DISAGREE.search(fold("No, that is too late."))


# ---------------------------------------------------------------- questions
def long_transcript():
    lines = [f"On passe au dossier numéro {i}, rien de spécial à signaler ici, tout avance comme prévu pour le moment." for i in range(120)]
    lines[70] = "Bon, on a décidé de fermer la boutique de Sousse."
    return transcript(*lines)


MINUTES = {
    "decisions": [{"id": "D1", "text": "La boutique de Sousse ferme.", "confidence": "high", "evidence": {"segment_ids": [70], "quote": "x"}}],
    "action_items": [],
    "open_questions": [],
    "key_points": [],
}


def test_broad_question_reaches_the_evidence_of_the_minutes(llm_settings):
    """"What was decided?" shares no word with the line that decides."""

    def qa(payload):
        assert "[S70 " in user_message(payload)
        return {"found": True, "answer": "La boutique de Sousse va fermer.", "segment_ids": [70]}

    ans = answer_question("Qu'est-ce qui a été décidé ?", long_transcript(), llm_settings, FakeOllama(qa=qa).client(llm_settings), "fr", minutes=MINUTES)
    assert ans.found and [c["segment_id"] for c in ans.citations] == [70] and not ans.warnings


def test_short_meeting_is_sent_whole(llm_settings, demo_transcript):
    def qa(payload):
        assert user_message(payload).count("\n[S") >= len(demo_transcript["segments"]) - 1
        return {"found": False, "answer": "", "segment_ids": []}

    ans = answer_question("De quoi parle la réunion ?", demo_transcript, llm_settings, FakeOllama(qa=qa).client(llm_settings), "fr")
    assert not ans.found


def test_answer_naming_an_absent_person_is_refused(llm_settings, demo_transcript):
    fake = FakeOllama(qa={"found": True, "answer": "Karim réserve la salle.", "segment_ids": [5]})
    ans = answer_question("Qui réserve la salle ?", demo_transcript, llm_settings, fake.client(llm_settings), "fr")
    assert not ans.found and "Karim" not in ans.answer and ans.citations


def test_forgotten_citation_is_completed(llm_settings, demo_transcript):
    fake = FakeOllama(qa={"found": True, "answer": "Le traiteur est plafonné à 300 dinars.", "segment_ids": [0]})
    ans = answer_question("Quel est le budget du traiteur ?", demo_transcript, llm_settings, fake.client(llm_settings), "fr")
    assert ans.found and {c["segment_id"] for c in ans.citations} & {8, 9, 10}
    assert len(fake.calls_of("qa")) == 1


def test_answer_language_follows_the_question():
    assert question_language("Who books the venue?", "fr") == "en"
    assert question_language("Qui réserve la salle pour la réunion ?", "en") == "fr"
    assert question_language("Budget ?", "fr") == "fr"


def test_inflected_words_are_found(settings):
    t = transcript("Bonjour à tous.", "La livraison a été reportée à mars.", "Merci beaucoup.", "Rien d'autre.")
    ans = answer_question("Pourquoi reporter la livraison ?", t, settings, None, "fr")
    assert ans.citations[0]["segment_id"] == 1


def test_pipeline_passes_the_minutes_to_questions(llm_settings, demo_transcript):
    seen = {}

    def qa(payload):
        seen["msg"] = user_message(payload)
        return {"found": False, "answer": "", "segment_ids": []}

    from .test_extraction import _extract_answer

    fake = FakeOllama(extract=_extract_answer, minutes={"summary": "L'atelier change de date.", "topics": []}, qa=qa)
    pipe = Pipeline(Storage(llm_settings), llm_settings, fake.client(llm_settings))
    mid = pipe.create_from_transcript(demo_transcript, title="Démo", started_at="2026-11-09", output_language="fr")
    pipe.minutes(mid)
    pipe.ask(mid, "Quelles sont les décisions ?")
    assert "- decision:" in seen["msg"]


# ------------------------------------------------ found by using the application
def _seg(i, text, speaker=None):
    return {"id": i, "t_start": i * 4.0, "t_end": i * 4.0 + 3.5, "text": text, "speaker": speaker, "lang": "en"}


def _rules(segments):
    from datetime import date

    from katib import fallback, grounding

    ctx = grounding.GroundingContext(segments, date(2026, 12, 22), set())
    good, bad = grounding.ground_items(fallback.candidates_to_raw_items(fallback.detect(segments)), ctx)
    return grounding.dedupe(good), bad


def test_opening_an_agenda_point_is_not_a_decision_even_when_someone_says_okay():
    items, _ = _rules([_seg(0, "Good morning everyone, let's start with the budget review."), _seg(1, "Okay.")])
    assert items == []


def test_a_dated_start_stays_a_decision():
    items, _ = _rules([_seg(0, "Let's start the campaign on Monday."), _seg(1, "Okay, agreed.")])
    assert [i["kind"] for i in items] == ["decision"]


def test_sure_i_will_do_it_confirms_the_request_instead_of_adding_an_empty_task():
    items, _ = _rules([_seg(0, "Can you send me the draft by tomorrow evening?", "Pers A"), _seg(1, "Sure, I'll do it.", "Pers B")])
    assert len(items) == 1
    assert "draft" in items[0]["text"]
    assert items[0]["owner"] == "Pers B"  # the person who said "I'll do it"


def test_a_contraction_is_not_a_person():
    from katib.attribution import people_in

    assert people_in("Sure, I'll do it.", set()) == []
    assert people_in("Then They're late and Karim'll call.", set()) != ["They're"]


def test_this_afternoon_is_a_deadline():
    from datetime import date

    from katib import dates

    for text in ("I will call them this afternoon.", "Je l'appelle cet après-midi.", "Je le fais ce matin."):
        assert dates.resolve(text, date(2026, 12, 22)).date == "2026-12-22", text


def _minutes(**over):
    ev = lambda q, t: {"quote": q, "segment_ids": [0], "t_start": t, "t_end": t + 2, "speaker": None, "match": "exact"}  # noqa: E731
    base = {
        "schema_version": 2, "title": "Weekly", "started_at": "2026-12-22T09:00:00", "output_language": "en", "status": "draft", "summary": "The room must be confirmed.",
        "topics": [], "key_points": [{"id": "K1", "text": "The room is not confirmed", "evidence": ev("we need the venue confirmed", 3)}],
        "decisions": [{"id": "D1", "text": "Move the deadline", "confidence": "low", "evidence": ev("let's move it", 9), "flags": []}],
        "action_items": [{"id": "A1", "text": "Can you send me the draft?", "owner": None, "due": None, "confidence": "high", "evidence": ev("send me the draft", 12), "flags": []}],
        "open_questions": [], "warnings": [],
    }
    return {**base, **over}


def test_word_export_has_key_points_doubts_and_the_quotes_of_its_language(tmp_path):
    docx = pytest.importorskip("docx")
    from katib.export import export_docx

    doc = docx.Document(str(export_docx(_minutes(), tmp_path / "m.docx")))
    text = "\n".join([p.text for p in doc.paragraphs] + [c.text for t in doc.tables for r in t.rows for c in r.cells])
    assert "The room is not confirmed" in text and "Move the deadline (to be confirmed)" in text
    assert "“send me the draft”" in text and "«" not in text


def test_pdf_with_arabic_quotes_is_made(tmp_path):
    pytest.importorskip("fpdf")
    pytest.importorskip("uharfbuzz")
    from katib.export import export_pdf

    m = _minutes(output_language="fr")
    m["decisions"][0]["evidence"]["quote"] = "نبعثوها غدوة"
    assert export_pdf(m, tmp_path / "m.pdf").stat().st_size > 2000


def test_the_spoken_summary_has_no_double_punctuation():
    from katib.render import compose_brief

    m = _minutes()
    m["action_items"][0]["due"] = "2026-12-23"
    assert "?," not in compose_brief(m)


def test_note_references_copied_by_the_model_are_removed_from_the_text():
    from katib.summarize import filter_sentences

    text, removed = filter_sentences("The room must be confirmed [K1]. Sami calls (A1, A2). [D1]", set(), ["Sami"], "room confirmed Sami calls", "")
    assert text == "The room must be confirmed. Sami calls." and removed == []
