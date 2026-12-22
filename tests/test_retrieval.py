"""BM25 search, cited answers and explicit refusal."""

import pytest

from katib.retrieval import BM25, answer_question, search_meetings, search_segments

from .conftest import FakeOllama, user_message


def test_bm25_ranks_the_relevant_segment_first(demo_transcript):
    hits = search_segments(demo_transcript["segments"], "catering budget dinars")
    assert hits and hits[0].segment["id"] in (8, 9, 10)


def test_bm25_handles_number_words(demo_transcript):
    hits = search_segments(demo_transcript["segments"], "300 dinars")
    assert hits[0].segment["id"] in (9, 10)


def test_unrelated_question_is_refused(settings, demo_transcript):
    ans = answer_question("What is the capital of Australia?", demo_transcript, settings, None, lang="fr")
    assert ans.found is False and ans.method == "refused" and not ans.citations


def test_without_model_returns_passages_not_an_invented_answer(settings, demo_transcript):
    ans = answer_question("Who books the venue?", demo_transcript, settings, None, lang="en")
    assert ans.found is False and ans.method == "retrieval_only"
    assert any(c["segment_id"] in (4, 5) for c in ans.citations)


def test_cited_answer_with_model(llm_settings, demo_transcript):
    def qa(payload):
        assert "[S5" in user_message(payload) or "[S4" in user_message(payload)
        return {"found": True, "answer": "Sami réserve la salle avant le 20 novembre.", "segment_ids": [5]}

    fake = FakeOllama(qa=qa)
    ans = answer_question("Who books the venue?", demo_transcript, llm_settings, fake.client(llm_settings), lang="fr")
    assert ans.found and ans.method == "llm"
    assert [c["segment_id"] for c in ans.citations] == [5]
    assert ans.citations[0]["ts"] == "00:25"


def test_answer_citing_unknown_segments_or_numbers_is_rejected(llm_settings, demo_transcript):
    fake = FakeOllama(qa={"found": True, "answer": "The budget is 999 dinars.", "segment_ids": [42]})
    ans = answer_question("What is the catering budget?", demo_transcript, llm_settings, fake.client(llm_settings), lang="en")
    assert not ans.found, "an unverifiable answer must not be shown as found"
    assert len(fake.calls_of("qa")) == 2


def test_model_says_not_found(llm_settings, demo_transcript):
    fake = FakeOllama(qa={"found": False, "answer": "", "segment_ids": []})
    ans = answer_question("Who books the venue?", demo_transcript, llm_settings, fake.client(llm_settings), lang="en")
    assert not ans.found and ans.method == "refused"


def test_search_across_meetings():
    texts = {"m1": ["hello everyone", "the venue is booked for Friday", "thanks"], "m2": ["budget review", "the catering costs too much", "see you"]}
    segs = [
        {"id": f"{m}:{i}", "meeting_id": m, "title": m.upper(), "seg_id": i, "t_start": i * 3.0, "t_end": i * 3.0 + 2, "text": t, "speaker": None}
        for m, lines in texts.items()
        for i, t in enumerate(lines)
    ]
    res = search_meetings(segs, "venue")
    assert res and res[0]["meeting_id"] == "m1" and res[0]["segment_id"] == 1
    assert all(r["meeting_id"] == "m1" for r in res), "neighbours never leak across meetings"


def test_bm25_class_scores():
    bm = BM25([["a", "b"], ["c"]])
    assert bm.score(["a"], 0) > bm.score(["a"], 1)


def test_french_question_finds_english_passage(demo_transcript):
    hits = search_segments(demo_transcript["segments"], "Qui réserve la salle ?")
    assert hits and hits[0].segment["id"] in (4, 5)


def _ask(llm_settings, question, line, answer, lang="fr"):
    segments = [{"id": 0, "t_start": 0.0, "t_end": 3.0, "text": line, "speaker": None, "lang": lang}]
    client = FakeOllama(qa=lambda _p: {"found": True, "answer": answer, "segment_ids": [0]}).client(llm_settings)
    return answer_question(question, {"segments": segments}, llm_settings, client, lang)


def test_a_true_sentence_about_something_else_is_not_given_as_the_answer(llm_settings):
    out = _ask(llm_settings, "Quel est le prix du loyer à Tunis ?", "Tu peux m'envoyer le brouillon avant demain soir ?", "Le brouillon doit être envoyé avant demain soir.")
    assert not out.found and out.method == "retrieval_only" and out.citations  # the passage stays visible


def test_an_answer_that_only_repeats_the_question_is_flagged(llm_settings):
    out = _ask(llm_settings, "Who is the president of France?", "Sami will book the venue.", "The president of France is Sami.", "en")
    assert out.found and "warn.answer_partial" in out.warnings


@pytest.mark.parametrize(
    "question, line, answer, lang",
    [
        ("Où se passe l'atelier ?", "L'atelier aura lieu à la bibliothèque.", "À la bibliothèque.", "fr"),
        ("Qui réserve la salle ?", "Sami réserve la salle avant vendredi.", "Sami.", "fr"),
        ("Quelle est la date limite ?", "On décale la date limite à vendredi.", "Vendredi.", "fr"),
        ("When is the deadline?", "Let's move it to Friday.", "Friday.", "en"),
        ("What was decided?", "We go with the second poster.", "The second poster was chosen.", "en"),
    ],
)
def test_right_answers_keep_no_warning_about_the_topic(llm_settings, question, line, answer, lang):
    out = _ask(llm_settings, question, line, answer, lang)
    assert out.found and "warn.answer_partial" not in out.warnings


def test_french_elisions_do_not_hide_a_word():
    segments = [{"id": 0, "t_start": 0, "t_end": 1, "text": "Bonjour à tous."}, {"id": 1, "t_start": 1, "t_end": 2, "text": "Atelier déplacé, équipe prévenue."}]
    assert search_segments(segments, "Où est l'atelier ?")[0].segment["id"] == 1
    assert search_segments(segments, "Et l’équipe ?")[0].segment["id"] == 1
