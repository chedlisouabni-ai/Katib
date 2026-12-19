"""BM25 search, cited answers and explicit refusal."""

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
