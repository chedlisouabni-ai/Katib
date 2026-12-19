"""End-to-end pipeline without GPU/Ollama/Kokoro, SQLite persistence and legacy data."""

import json
import sqlite3

import pytest

from katib import i18n
from katib.pipeline import Pipeline, PipelineError
from katib.schema import validation_errors
from katib.storage import Storage

from .conftest import FakeOllama

SCRIPT = [
    (0.0, 3.0, "Good evening everyone. Let's start.", "en"),
    (3.2, 6.0, "Sami, can you book the venue by November twentieth?", "en"),
    (6.2, 9.0, "Oui, je réserve la salle avant le vingt novembre.", "fr"),
    (9.2, 11.8, "Bch n3awedhom ghodwa inchallah.", "ar"),
]


def test_transcript_to_minutes_and_brief_without_any_model(storage, settings, demo_transcript):
    pipe = Pipeline(storage, settings)
    mid = pipe.create_from_transcript(demo_transcript, title="Démo", started_at="2026-11-09T18:00:00", output_language="fr")
    minutes = pipe.minutes(mid)
    assert not validation_errors("minutes", minutes)
    assert minutes["status"] == "draft", "minutes are a draft until a human reviews them"
    assert minutes["output_language"] == "fr"
    md = storage.artifact(mid, "minutes.md").read_text(encoding="utf-8")
    assert "[00:" in md and "Nour" in md
    brief = pipe.brief(mid)
    assert brief["audio"] is None and brief["text"]
    assert storage.artifact(mid, "brief.txt").exists()
    notes = storage.load_notes(mid)
    assert not validation_errors("notes", notes)


def test_missing_kokoro_keeps_the_text_brief(storage, settings, demo_transcript):
    s = settings.with_overrides(tts={"enabled": True})
    pipe = Pipeline(Storage(s), s)
    mid = pipe.create_from_transcript(demo_transcript, title="Démo", started_at="2026-11-09", output_language="en")
    pipe.minutes(mid)
    out = pipe.brief(mid)
    assert out["audio"] is None
    assert any("audio" in w.lower() or "kokoro" in w.lower() for w in i18n.render_all(out["warnings"]))
    assert pipe.storage.load_brief_text(mid)


def test_minutes_with_model_written_summary(storage, llm_settings, demo_transcript):
    from .test_extraction import _extract_answer

    brief_text = (
        "Voici le point sur la réunion du bureau. L'atelier est déplacé au 5 décembre. Sami réserve la salle avant le 20 novembre. "
        "Nour envoie le brouillon de l'annonce à Amina avant le 28 novembre. Sami confirme le matériel audiovisuel avant le 22 novembre. "
        "Amina demande le solde exact au trésorier demain. Le traiteur est plafonné à 300 dinars. Une date de repli reste à décider. "
        "Ce compte rendu est un brouillon à relire avant diffusion."
    )
    fake = FakeOllama(
        extract=_extract_answer,
        minutes={
            "summary": "Le bureau a déplacé l'atelier au 5 décembre et plafonné le traiteur à 300 dinars.",
            "topics": [{"title": "Atelier", "summary": "Date et budget.", "first_segment_id": 0, "last_segment_id": 16}],
            "brief": brief_text,
        },
    )
    pipe = Pipeline(Storage(llm_settings), llm_settings, fake.client(llm_settings))
    mid = pipe.create_from_transcript(demo_transcript, title="Démo", started_at="2026-11-09", output_language="fr")
    minutes = pipe.minutes(mid)
    assert "5 décembre" in minutes["summary"]
    brief = pipe.brief(mid, speak=False)
    assert "Sami" in brief["text"]
    # the brief comes from the same call as the summary: no separate brief request
    assert len(fake.calls_of("brief")) == 0 and len(fake.calls_of("minutes")) == 1


def test_only_the_faulty_sentence_is_removed(storage, llm_settings, demo_transcript):
    """One invented number removes its sentence, not the whole summary."""
    from .test_extraction import _extract_answer

    fake = FakeOllama(
        extract=_extract_answer,
        minutes={
            "summary": "L'atelier est déplacé au 5 décembre. Le budget total est de 13 000 dinars. Une date de repli reste à décider.",
            "topics": [],
            "brief": "",
        },
    )
    pipe = Pipeline(Storage(llm_settings), llm_settings, fake.client(llm_settings))
    mid = pipe.create_from_transcript(demo_transcript, title="Démo", started_at="2026-11-09", output_language="fr")
    minutes = pipe.minutes(mid)
    assert "5 décembre" in minutes["summary"] and "repli" in minutes["summary"]
    assert "13" not in minutes["summary"]
    assert minutes["removed_sentences"][0]["part"] == "summary"
    assert len(fake.calls_of("minutes")) == 1, "no retry when part of the text is usable"


def test_summary_with_invented_number_is_refused(storage, llm_settings, demo_transcript):
    from .test_extraction import _extract_answer

    fake = FakeOllama(extract=_extract_answer, minutes={"summary": "Le budget est de 5000 dinars.", "topics": [], "brief": ""}, brief={"text": "x"})
    pipe = Pipeline(Storage(llm_settings), llm_settings, fake.client(llm_settings))
    mid = pipe.create_from_transcript(demo_transcript, title="Démo", started_at="2026-11-09", output_language="fr")
    minutes = pipe.minutes(mid)
    assert "5000" not in minutes["summary"]


def test_audio_file_to_transcript_with_simulated_whisper(storage, settings, fake_whisper, wav_file):
    model = fake_whisper(SCRIPT)
    pipe = Pipeline(storage, settings)
    mid = pipe.create_from_audio(wav_file(12.0), title="Réunion test", language="auto")
    tr = pipe.transcribe(mid)
    assert not validation_errors("transcript", tr)
    langs = [s["lang"] for s in tr["segments"]]
    assert langs[0] == "en" and langs[2] == "fr"
    assert langs[3] == "aeb", "Latin-script darija tagged as darija even when Whisper says 'ar'"
    assert model.calls[0]["multilingual"] is True and model.calls[0]["temperature"][0] == 0.0
    assert storage.get_summary(mid)["status"] == "transcribed"


def test_full_process_then_question(storage, settings, fake_whisper, wav_file):
    fake_whisper(SCRIPT)
    pipe = Pipeline(storage, settings)
    mid = pipe.create_from_audio(wav_file(12.0), title="Réunion test", started_at="2026-11-09")
    out = pipe.process(mid, speak=False)
    assert out["meeting_id"] == mid
    minutes = storage.load_minutes(mid)
    assert any(a["owner"] == "Sami" for a in minutes["action_items"])
    ans = pipe.ask(mid, "Who books the venue?")
    assert ans.method in ("retrieval_only", "refused")


def test_unsupported_upload_is_refused(storage, settings, tmp_path):
    bad = tmp_path / "notes.txt"
    bad.write_text("hello")
    with pytest.raises(PipelineError):
        Pipeline(storage, settings).create_from_audio(bad, title="x")


def test_review_edit_and_reviewed_status(storage, settings, demo_transcript):
    pipe = Pipeline(storage, settings)
    mid = pipe.create_from_transcript(demo_transcript, title="Démo", started_at="2026-11-09")
    minutes = pipe.minutes(mid)
    action = next(a for a in minutes["action_items"] if a["owner"] == "Nour")
    pipe.update_item(mid, action["id"], {"owner": "Nour B.", "due": "2026-11-27"})
    edited = storage.load_minutes(mid)
    a2 = next(a for a in edited["action_items"] if a["id"] == action["id"])
    assert a2["owner"] == "Nour B." and a2["owner_basis"] == "manual" and a2["due"] == "2026-11-27"
    assert edited.get("edited")
    pipe.set_reviewed(mid, True)
    assert storage.load_minutes(mid)["status"] == "reviewed"


def test_sqlite_persistence_and_reindex(settings, demo_transcript):
    st = Storage(settings)
    pipe = Pipeline(st, settings)
    mid = pipe.create_from_transcript(demo_transcript, title="Démo persistante", started_at="2026-11-09")
    pipe.minutes(mid)
    again = Storage(settings)  # new connection, same files
    rows = again.list_meetings()
    row = next(r for r in rows if r["id"] == mid)
    assert row["has_minutes"] and row["n_actions"] >= 4
    assert any(s["meeting_id"] == mid for s in again.all_segments())
    with sqlite3.connect(settings.paths.db_path) as conn:
        conn.execute("DELETE FROM meetings")
    stats = again.sync_from_disk()
    assert any(r["id"] == mid for r in again.list_meetings()), stats


def test_rename_speakers_everywhere(storage, settings):
    t = {
        "schema_version": 2,
        "segments": [
            {"id": 0, "t_start": 0, "t_end": 3, "text": "I'll confirm the AV equipment by November 22nd.", "speaker": "Pers B"},
            {"id": 1, "t_start": 3, "t_end": 5, "text": "Thanks.", "speaker": "Pers A"},
        ],
    }
    pipe = Pipeline(storage, settings)
    mid = pipe.create_from_transcript(t, title="Voix", started_at="2026-11-09")
    pipe.minutes(mid)
    storage.rename_speakers(mid, {"Pers B": "Sami"})
    assert storage.load_transcript(mid)["segments"][0]["speaker"] == "Sami"
    assert storage.load_minutes(mid)["action_items"][0]["owner"] == "Sami"
    assert storage.load_notes(mid)["actions"][0]["owner"] == "Sami"


def test_delete_moves_to_trash(storage, settings, demo_transcript):
    pipe = Pipeline(storage, settings)
    mid = pipe.create_from_transcript(demo_transcript, title="À supprimer")
    target = storage.delete_meeting(mid)
    assert target.exists() and settings.paths.trash_dir in target.parents
    assert all(r["id"] != mid for r in storage.list_meetings())


def test_legacy_v1_meeting_is_migrated_without_loss(settings):
    folder = settings.paths.meetings_dir / "20261109-064245-old"
    folder.mkdir(parents=True)
    segs = [{"id": 0, "t_start": 0.0, "t_end": 3.0, "text": "I'll book the venue by November 20th.", "speaker": None}]
    (folder / "transcript.json").write_text(json.dumps({"language": "en", "duration_s": 3.0, "segments": segs}))
    (folder / "meta.json").write_text(json.dumps({"meeting_id": "20261109-064245-old", "title": "Old meeting", "created_at": "2026-11-09T06:42:45"}))
    v1 = {
        "title": "Old meeting",
        "summary": "Old summary",
        "decisions": [],
        "action_items": [{"task": "Book the venue", "owner": "Sami", "due": "2026-11-20", "evidence": {"quote": "I'll book the venue", "t_start": 0.0}}],
        "open_questions": [],
    }
    (folder / "minutes.json").write_text(json.dumps(v1))
    # an old v1 database with only the legacy columns
    with sqlite3.connect(settings.paths.db_path) as conn:
        conn.execute("CREATE TABLE meetings (id TEXT PRIMARY KEY, title TEXT NOT NULL, started_at TEXT, duration_s REAL, language TEXT, created_at TEXT NOT NULL, dir TEXT NOT NULL, transcript_json TEXT, minutes_json TEXT, brief_text TEXT)")
        conn.execute("INSERT INTO meetings (id, title, created_at, dir) VALUES (?,?,?,?)", ("20261109-064245-old", "Old meeting", "2026-11-09", str(folder)))
    st = Storage(settings)
    st.sync_from_disk()
    m = st.load_minutes("20261109-064245-old")
    assert not validation_errors("minutes", m)
    assert m["legacy"] and m["action_items"][0]["owner"] == "Sami"
    assert "legacy_unverified" in m["action_items"][0]["flags"]
    assert json.loads((folder / "minutes.json").read_text()) == v1, "the original file is never rewritten"
    assert st.get_summary("20261109-064245-old")["legacy"]


def test_regenerating_a_v1_meeting_keeps_the_original_files(settings):
    test_legacy_v1_meeting_is_migrated_without_loss(settings)
    mid = "20261109-064245-old"
    st = Storage(settings)
    folder = st.meeting_dir(mid)
    before = {n: (folder / n).read_bytes() for n in ("minutes.json", "transcript.json", "meta.json")}
    pipe = Pipeline(st, settings)
    minutes = pipe.minutes(mid)
    assert minutes["schema_version"] == 2 and not minutes.get("legacy")
    assert (folder / "minutes.json").read_bytes() != before["minutes.json"]
    for name, data in before.items():
        if (folder / name).read_bytes() != data:  # every rewritten v1 file has its original kept
            assert (folder / "v1" / name).read_bytes() == data, f"{name} from Katib v1 must be preserved"
    pipe.minutes(mid)  # a second run never overwrites the preserved originals
    assert (folder / "v1" / "minutes.json").read_bytes() == before["minutes.json"]
