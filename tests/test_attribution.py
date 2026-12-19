from katib import attribution
from katib.commitments import detect

KNOWN = {"Amina", "Sami", "Nour"}


def test_named_subject_owner_and_recipient_is_the_speaker():
    a = attribution.resolve("Nour will draft the announcement and send it to me by November twenty-eighth.", "Amina", known_names=KNOWN)
    assert a.owner == "Nour" and a.owner_basis == "named_subject"
    assert a.recipient == "Amina"


def test_nour_send_it_to_me_never_goes_to_the_treasurer():
    a = attribution.resolve(
        "Nour will draft the announcement and send it to me by November twenty-eighth.",
        "Amina",
        proposed_owner="the treasurer",
        proposed_recipient="the treasurer",
        known_names=KNOWN,
    )
    assert a.owner == "Nour"
    assert a.recipient == "Amina"
    assert any(f.startswith("owner_corrected") for f in a.flags)
    assert any(f.startswith("recipient_rejected") for f in a.flags)


def test_i_will_ask_the_treasurer_is_the_speakers_commitment():
    a = attribution.resolve("Good. I'll ask the treasurer for the exact balance tomorrow.", "Amina", proposed_owner="treasurer", known_names=KNOWN)
    assert a.owner == "Amina" and a.owner_basis == "speaker_first_person"
    assert "the treasurer" in [m.lower() for m in a.mentioned] or "treasurer" in " ".join(a.mentioned).lower()


def test_unknown_speaker_gives_unknown_owner():
    a = attribution.resolve("I'll confirm the AV equipment by November 22nd.", None, known_names=KNOWN)
    assert a.owner is None and "speaker_unknown" in a.flags


def test_addressed_request():
    a = attribution.resolve("Sami, can you book the venue by November twentieth?", "Amina", known_names=KNOWN)
    assert a.owner == "Sami" and a.owner_basis == "addressed" and a.requested_by == "Amina"


def test_vocative_in_the_previous_sentence():
    a = attribution.resolve("Great, Sami. Can you book the venue by November 20th?", None, known_names=KNOWN)
    assert a.owner == "Sami" and a.owner_basis == "addressed"


def test_pronoun_resolved_only_when_unambiguous():
    a = attribution.resolve("She can send the draft by November 28th.", "Sami", previous_text="I'll tell Nour.", known_names=KNOWN)
    assert a.owner == "Nour" and a.owner_basis == "pronoun_resolved"
    b = attribution.resolve("She can send it.", "Sami", previous_text="Nour and Amina talked.", known_names=KNOWN)
    assert b.owner is None


def test_voice_labels_are_flagged():
    a = attribution.resolve("I'll confirm the AV equipment.", "Pers B", known_names=KNOWN)
    assert a.owner == "Pers B" and "owner_is_voice_label" in a.flags


def test_candidates_keep_vocative_and_trailing_deadline():
    cands = detect(
        [
            {"id": 0, "text": "Great, Sami. Can you book the venue by November 20th?", "speaker": None},
            {"id": 1, "text": "I'll confirm the AV equipment. By November 22nd.", "speaker": None},
        ]
    )
    quotes = [c.sentence for c in cands if c.kind == "action"]
    assert "Great, Sami. Can you book the venue by November 20th?" in quotes
    assert "I'll confirm the AV equipment. By November 22nd." in quotes


def test_hypothesis_is_not_a_decision_candidate():
    cands = detect([{"id": 0, "text": "Je pensais au vingt-deux novembre.", "speaker": "Sami"}])
    assert not [c for c in cands if c.kind == "decision"]


def test_proposal_needs_agreement():
    with_ok = detect(
        [
            {"id": 0, "text": "Let's cap catering at three hundred dinars.", "speaker": "Sami"},
            {"id": 1, "text": "Agreed. Three hundred dinars maximum.", "speaker": "Amina"},
        ]
    )
    dec = [c for c in with_ok if c.kind == "decision"]
    assert dec and dec[0].strength == "strong" and dec[0].support_segment_ids == [1]
    refused = detect(
        [
            {"id": 0, "text": "Let's cap catering at three hundred dinars.", "speaker": "Sami"},
            {"id": 1, "text": "No, I don't agree, that's too low.", "speaker": "Amina"},
        ]
    )
    assert all(c.strength != "strong" for c in refused if c.kind == "decision")
