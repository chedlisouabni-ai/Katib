"""Nothing the user recorded, corrected or deleted is lost: interruptions, versions, trash,
live recording, duplicates, cancellation, preferences."""

from __future__ import annotations

import json
import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from katib import asr, hallucinations, live, pipeline, web
from katib.jobs import JobRunner
from katib.pipeline import Pipeline, carry_names
from katib.storage import Storage, StorageError
from katib.util import FileLock, write_json

SCRIPT = [(0.0, 2.0, "Bonjour à tous, on commence la réunion.", "fr"), (2.5, 5.5, "Je vais envoyer le devis à Nour demain.", "fr")]
PCM = (np.sin(np.arange(16000) / 5) * 8000).astype(np.int16).tobytes()


@pytest.fixture
def app(settings):
    return web.create_app(settings, start_worker=False)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def ready_meeting(app, transcript) -> str:
    pipe = Pipeline(app.state.storage, app.state.settings)
    mid = pipe.create_from_transcript(transcript, title="Été à Sfax", started_at="2026-11-09")
    pipe.process(mid)
    return mid


def upload(client, path, **data):
    with path.open("rb") as fh:
        return client.post("/api/meetings", files={"file": (path.name, fh, "audio/wav")}, data=data)


# ------------------------------------------------------------- interruptions
def test_status_is_repaired_at_startup(storage, settings, demo_transcript):
    pipe = Pipeline(storage, settings)
    done = pipe.create_from_transcript(demo_transcript, title="A")
    empty = storage.create_meeting("B")
    storage.update_meta(done, status="processing")
    storage.update_meta(empty, status="transcribing")
    storage.create_job("process", done)
    runner = JobRunner(storage, lambda: pipe)
    runner.start()
    runner.stop()
    assert storage.get_summary(done)["status"] == "transcribed"
    assert storage.get_summary(empty)["status"] == "interrupted"
    assert storage.load_meta(empty)["last_error"] == "err.interrupted"


def test_running_job_stops_when_asked(storage, settings, fake_whisper, wav_file, monkeypatch):
    pipe = Pipeline(storage, settings)
    mid = pipe.create_from_audio(wav_file(6.0), title="Longue")
    started, go = threading.Event(), threading.Event()

    def slow(self, meeting_id, progress=None, **kw):
        for i in range(50):
            progress(i / 50, f"transcription:{i}/50")
            started.set()
            go.wait(5)
        raise AssertionError("the job went on after the stop")

    monkeypatch.setattr(Pipeline, "transcribe", slow)
    runner = JobRunner(storage, lambda: Pipeline(storage, settings))
    runner.start()
    job = runner.submit("process", mid)
    waiting = runner.submit("process", storage.create_meeting("Suivante"))
    assert started.wait(5)
    assert runner.cancel(waiting.id)["status"] == "cancelled", "a waiting job stops at once"
    assert runner.cancel(job.id)["message"] == "cancelling"
    go.set()
    for _ in range(100):
        if runner.snapshot(job.id)["status"] == "cancelled":
            break
        time.sleep(0.05)
    runner.stop()
    assert storage.get_job(job.id).status == "cancelled"
    assert storage.get_summary(mid)["status"] == "interrupted"
    assert storage.artifact(mid, "audio.wav").exists()


def test_a_failing_job_does_not_stop_the_worker(storage, settings, demo_transcript, monkeypatch):
    pipe = Pipeline(storage, settings)
    mid = pipe.create_from_transcript(demo_transcript, title="A")
    runner = JobRunner(storage, lambda: pipe)
    broken = runner.submit("process", None)
    monkeypatch.setattr(runner, "_tracker", lambda job, orig=runner._tracker: orig(job) if job.id != broken.id else 1 / 0)
    runner.start()
    good = runner.submit("process", mid)
    for _ in range(100):
        if storage.get_job(good.id).status == "done":
            break
        time.sleep(0.05)
    runner.stop()
    assert storage.get_job(good.id).status == "done"


# ------------------------------------------------------------- versions, edits
def test_reprocessing_keeps_the_corrected_version(app, client, demo_transcript):
    mid = ready_meeting(app, demo_transcript)
    item = client.get(f"/api/meetings/{mid}").json()["minutes"]["action_items"][0]
    client.patch(f"/api/meetings/{mid}/items/{item['id']}", json={"text": "Texte corrigé à la main"})
    app.state.runner.run_sync(client.post(f"/api/meetings/{mid}/jobs", json={"kind": "process"}).json()["id"])
    detail = client.get(f"/api/meetings/{mid}").json()
    assert "Texte corrigé" not in json.dumps(detail["minutes"], ensure_ascii=False)
    edited = [v for v in detail["versions"] if v["edited"]]
    assert len(edited) == 1
    assert client.post(f"/api/meetings/{mid}/versions/{edited[0]['id']}/restore").status_code == 200
    detail = client.get(f"/api/meetings/{mid}").json()
    assert detail["minutes"]["action_items"][0]["text"] == "Texte corrigé à la main"
    assert client.post(f"/api/meetings/{mid}/versions/..%2F..%2Fx/restore").status_code in (400, 404, 405)


def test_corrected_versions_are_never_pruned(app, client, demo_transcript):
    mid = ready_meeting(app, demo_transcript)
    storage = app.state.storage
    client.post(f"/api/meetings/{mid}/review", json={"reviewed": True})
    storage.save_version(mid, "reprocess")
    client.post(f"/api/meetings/{mid}/review", json={"reviewed": False})
    for _ in range(8):
        storage.save_version(mid, "reprocess")
    versions = storage.list_versions(mid)
    assert sum(v["reviewed"] for v in versions) == 1 and len(versions) == 6


def test_edit_updates_the_brief_text_and_flags_its_audio(app, client, demo_transcript):
    mid = ready_meeting(app, demo_transcript)
    app.state.storage.artifact(mid, "brief.wav").write_bytes(b"RIFF")
    detail = client.get(f"/api/meetings/{mid}").json()
    assert not detail["brief_unverified"]
    action = detail["minutes"]["action_items"][0]
    client.patch(f"/api/meetings/{mid}/items/{action['id']}", json={"text": "Louer un camion", "owner": "Karim"})
    detail = client.get(f"/api/meetings/{mid}").json()
    assert "Louer un camion" in detail["brief_text"] and detail["brief_audio_stale"]


def test_removed_item_comes_back(app, client, demo_transcript):
    mid = ready_meeting(app, demo_transcript)
    before = client.get(f"/api/meetings/{mid}").json()["minutes"]["action_items"]
    client.delete(f"/api/meetings/{mid}/items/{before[1]['id']}")
    assert len(client.get(f"/api/meetings/{mid}").json()["minutes"]["action_items"]) == len(before) - 1
    assert client.post(f"/api/meetings/{mid}/items/{before[1]['id']}/restore").status_code == 200
    assert client.get(f"/api/meetings/{mid}").json()["minutes"]["action_items"] == before
    assert client.post(f"/api/meetings/{mid}/items/{before[1]['id']}/restore").status_code == 400


def test_old_brief_is_reported_as_unverified(app, client, demo_transcript):
    mid = ready_meeting(app, demo_transcript)
    app.state.storage.update_meta(mid, brief_version=None)
    assert client.get(f"/api/meetings/{mid}").json()["brief_unverified"] is True


def test_empty_title_and_text_are_refused_politely(app, client, demo_transcript):
    mid = ready_meeting(app, demo_transcript)
    r = client.patch(f"/api/meetings/{mid}", json={"title": "   "}, headers={"X-Katib-Lang": "fr"})
    assert r.status_code == 400 and "vide" in r.json()["detail"]
    item = client.get(f"/api/meetings/{mid}").json()["minutes"]["action_items"][0]["id"]
    assert client.patch(f"/api/meetings/{mid}/items/{item}", json={"text": " "}).status_code == 400


# ------------------------------------------------------------- trash, search
def test_trash_and_restore(app, client, demo_transcript):
    mid = ready_meeting(app, demo_transcript)
    client.delete(f"/api/meetings/{mid}")
    trash = client.get("/api/trash").json()["meetings"]
    assert [t["title"] for t in trash] == ["Été à Sfax"]
    assert client.post(f"/api/trash/{trash[0]['name']}/restore").json()["id"] == mid
    assert client.get(f"/api/meetings/{mid}").json()["minutes"]
    assert client.get("/api/trash").json()["meetings"] == []
    assert client.post("/api/trash/..%2Fmeetings/restore").status_code in (400, 404, 405)


def test_delete_is_all_or_nothing_when_a_file_is_open(storage, settings, demo_transcript, monkeypatch):
    mid = Pipeline(storage, settings).create_from_transcript(demo_transcript, title="Ouverte")
    monkeypatch.setattr("katib.storage.os.rename", lambda a, b: (_ for _ in ()).throw(PermissionError("in use")))
    monkeypatch.setattr("katib.storage.time.sleep", lambda s: None)
    with pytest.raises(StorageError):
        storage.delete_meeting(mid)
    assert storage.load_transcript(mid) and storage.get_summary(mid)


def test_a_meeting_being_processed_cannot_be_deleted_or_edited(app, client, demo_transcript):
    mid = ready_meeting(app, demo_transcript)
    app.state.storage.create_job("process", mid)
    assert client.delete(f"/api/meetings/{mid}").status_code == 409
    assert client.patch(f"/api/meetings/{mid}/items/A1", json={"text": "x"}).status_code == 409
    assert client.get(f"/api/meetings/{mid}").json()["active_job"]["status"] == "queued"


@pytest.mark.parametrize("query", ["ete", "ÉTÉ", "sfax été", "catering"])
def test_library_search_ignores_case_and_accents(app, client, demo_transcript, query):
    mid = ready_meeting(app, demo_transcript)
    found = client.get("/api/meetings", params={"q": query}).json()["meetings"]
    assert [m["id"] for m in found] == [mid]
    assert client.get("/api/meetings", params={"q": "%"}).json()["meetings"] == []


def test_search_points_to_the_sentence(app, client, demo_transcript):
    ready_meeting(app, demo_transcript)
    m = client.get("/api/meetings", params={"q": "catering"}).json()["meetings"][0]
    assert "catering" in m["match"]["text"].lower() and m["match"]["t_start"] > 0


def test_library_of_an_older_version_is_reindexed(storage, settings, demo_transcript):
    mid = Pipeline(storage, settings).create_from_transcript(demo_transcript, title="Ancienne réunion")
    with storage.db() as conn:
        conn.execute("UPDATE meetings SET search_text=NULL")
        conn.execute("UPDATE segments SET folded=NULL")
        conn.execute("PRAGMA user_version=2")
    again = Storage(settings)
    again.sync_from_disk()
    assert [m["id"] for m in again.list_meetings(query="reunion")] == [mid]


# ------------------------------------------------------------- import
def test_same_file_twice_asks_first(app, client, wav_file):
    path = wav_file(3.0, "réunion d'équipe.wav")
    first = upload(client, path)
    assert first.status_code == 200 and first.json()["meeting"]["title"] == "réunion d'équipe"
    again = upload(client, path)
    assert again.status_code == 409 and again.json()["meeting"]["id"] == first.json()["meeting"]["id"]
    assert upload(client, path, force="true").status_code == 200
    assert len(client.get("/api/meetings").json()["meetings"]) == 2


def test_unreadable_file_leaves_nothing_behind(app, client, tmp_path):
    bad = tmp_path / "cassé.mp3"
    bad.write_bytes(b"this is not audio" * 100)
    r = client.post("/api/meetings", files={"file": (bad.name, bad.read_bytes(), "audio/mpeg")}, headers={"X-Katib-Lang": "fr"})
    assert r.status_code == 400 and "endommagé" in r.json()["detail"]
    assert client.get("/api/meetings").json()["meetings"] == []
    assert list(app.state.settings.paths.meetings_dir.iterdir()) == []
    assert not list((app.state.settings.paths.data_dir / "tmp").iterdir())


# ------------------------------------------------------------- live
@pytest.fixture
def quiet_captions(monkeypatch):
    monkeypatch.setattr(web, "whisper_decoder", lambda settings, language=None: lambda window: [])


@pytest.fixture
def server(app):
    """A real server: the test client cancels a WebSocket when it leaves, a browser does not."""
    import socket

    import uvicorn

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    while not srv.started:
        time.sleep(0.02)
    yield f"127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(10)


def test_closing_the_page_keeps_the_recording(app, client, server, quiet_captions):
    from websockets.sync.client import connect

    with connect(f"ws://{server}/api/live?language=fr&auto_minutes=true&output_language=fr&lang=fr") as ws:
        for _ in range(3):
            ws.send(PCM)
    for _ in range(100):
        meetings = client.get("/api/meetings").json()["meetings"]
        if meetings and app.state.storage.list_jobs(meetings[0]["id"]):
            break
        time.sleep(0.05)
    assert meetings[0]["duration_s"] == pytest.approx(3.0) and meetings[0]["has_audio"]
    assert meetings[0]["title"].startswith("Enregistrement du ")
    assert app.state.storage.list_jobs(meetings[0]["id"])[0].params["minutes"] is True
    assert not list(live.live_dir(app.state.settings.paths.data_dir).iterdir())


def test_cancelled_recording_is_discarded(app, client, quiet_captions):
    with client.websocket_connect("/api/live") as ws:
        ws.send_bytes(PCM * 2)
        ws.send_text('{"type": "cancel"}')
        with pytest.raises(Exception):
            ws.receive_json()
    assert client.get("/api/meetings").json()["meetings"] == []


def test_recording_survives_a_crash_of_the_server(settings):
    rec = live.LiveRecording(settings.paths.data_dir, {"title": "Conseil", "output_language": "fr"})
    rec.write(PCM * 2)
    empty = live.LiveRecording(settings.paths.data_dir, {})
    for r in (rec, empty):  # the process is killed here: Windows closes its files, nothing else happens
        r._fh.close()
    app = web.create_app(settings, start_worker=False)
    with TestClient(app) as c:
        meetings = c.get("/api/meetings").json()["meetings"]
        assert [m["title"] for m in meetings] == ["Conseil"]
        assert meetings[0]["status"] == "interrupted" and meetings[0]["duration_s"] == pytest.approx(2.0)
        assert c.get(f"/api/meetings/{meetings[0]['id']}").json()["last_error"]
    assert not rec.folder.exists() and not empty.folder.exists()


def test_captions_pause_while_a_meeting_is_transcribed(app, client, monkeypatch):
    calls = []

    def decoder(settings, language=None):
        def decode(window):
            calls.append(len(window))
            if len(calls) < 3:
                raise live.CaptionsBusy()
            return [(0.1, 0.5, "bonjour")]

        return decode

    monkeypatch.setattr(web, "whisper_decoder", decoder)
    kinds = []
    with client.websocket_connect("/api/live") as ws:
        for _ in range(2):
            ws.send_bytes(PCM)
            time.sleep(0.1)
        kinds.append(ws.receive_json())
        ws.send_bytes(PCM)
        kinds += [ws.receive_json(), ws.receive_json()]
        ws.send_text('{"type": "cancel"}')
    assert kinds[0] == {"type": "captions", "state": "paused"}
    assert kinds[1] == {"type": "captions", "state": "on"} and kinds[2]["type"] == "caption"


def test_live_buffer_stays_small():
    session = live.LiveTranscriber(lambda a: [], window_s=12, step_s=1)
    second = np.zeros(16000, dtype=np.float32)
    for _ in range(600):
        session.feed(second)
    assert session.duration == 600 and len(session._buffer) < 20 * 16000
    session.finish()


# ------------------------------------------------------------- other sites
def test_other_sites_cannot_reach_katib(client):
    assert client.get("/api/meetings", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/meetings", headers={"Host": "evil.example"}).status_code == 403
    assert client.get("/api/meetings", headers={"Host": "127.0.0.1:7860", "Origin": "http://127.0.0.1:7860"}).status_code == 200
    with pytest.raises(Exception):
        with client.websocket_connect("/api/live", headers={"Origin": "https://evil.example"}):
            pass


# ------------------------------------------------------------- voices
def test_voices_are_separated_when_the_model_arrives_later(storage, settings, demo_transcript, wav_file, monkeypatch):
    """Process a meeting, install the voice model, press "Process again": the voices must come."""
    for seg in demo_transcript["segments"]:
        seg["speaker"] = None
    pipe = Pipeline(storage, settings)
    mid = pipe.create_from_transcript(demo_transcript, title="A")
    pipe.import_audio(mid, wav_file(80.0))
    storage.update_meta(mid, warnings=["info.voice_model_missing"])
    pipe.process(mid)
    assert not any(s["speaker"] for s in storage.load_transcript(mid)["segments"])

    def fake_diarize(samples, segs, threshold, max_speakers, **kw):
        out = [dict(s, speaker=f"Pers {'AB'[i % 2]}", speaker_id=f"spk{i % 2 + 1}") for i, s in enumerate(segs)]
        return out, [{"id": "spk1", "name": "Pers A"}, {"id": "spk2", "name": "Pers B"}]

    monkeypatch.setattr(pipeline, "diarize", fake_diarize)
    monkeypatch.setattr(pipeline, "resolve_method", lambda m, d: "neural")
    pipe.process(mid)
    assert {s["speaker"] for s in storage.load_transcript(mid)["segments"]} == {"Pers A", "Pers B"}
    assert storage.load_meta(mid)["warnings"] == []
    storage.rename_speakers(mid, {"Pers A": "Sami"})
    pipe.process(mid, redo="voices")
    assert {s["speaker"] for s in storage.load_transcript(mid)["segments"]} == {"Sami", "Pers B"}, "a name given by hand is kept"


def test_names_follow_the_voice_not_the_label():
    old = [{"t_start": 0, "t_end": 5, "speaker": "Nour"}, {"t_start": 5, "t_end": 9, "speaker": "Pers B"}]
    new = [{"t_start": 0, "t_end": 5, "speaker": "Pers B"}, {"t_start": 5, "t_end": 9, "speaker": "Pers A"}]
    assert carry_names(old, new) == {"Pers B": "Nour"}


def test_renaming_a_voice_also_changes_the_sentences(app, client, demo_transcript):
    mid = ready_meeting(app, demo_transcript)
    storage = app.state.storage
    minutes = storage.load_minutes(mid)
    minutes["summary"] = "Pers A propose une date, Pers AB approuve."
    storage.save_minutes(mid, minutes, "x")
    client.post(f"/api/meetings/{mid}/speakers", json={"mapping": {"Pers A": "Lina"}})
    assert storage.load_minutes(mid)["summary"] == "Lina propose une date, Pers AB approuve."


# ------------------------------------------------------------- text invented on silence
@pytest.mark.parametrize(
    ("text", "prob", "expected"),
    [
        ("Sous-titres réalisés para la communauté d'Amara.org", 0.95, "subtitle_credit"),
        ("Sous-titrage Société Radio-Canada", 0.9, "subtitle_credit"),
        ("المترجم للقناة", 0.9, "subtitle_credit"),
        ("Thanks for watching!", 0.3, "video_ending"),
        ("Thank you.", 0.9, None),
        ("Merci d'avoir regardé le dossier avant la réunion.", 0.3, None),
        ("oui oui oui oui oui oui oui oui oui oui oui oui oui", 0.9, "repetition"),
        ("On a réalisé les sous-titres de la vidéo hier.", 0.9, None),
        ("...", 0.9, "no_words"),
    ],
)
def test_whisper_inventions(text, prob, expected):
    assert hallucinations.reason(text, prob) == expected


def test_inventions_are_removed_and_reported(settings, fake_whisper):
    fake_whisper([*SCRIPT, (6.0, 9.0, "المترجم للقناة", "ar")])
    tr = asr.transcribe(np.zeros(16000 * 10, dtype=np.float32), settings=settings)
    assert len(tr["segments"]) == 2 and tr["dropped"][0]["reason"] == "subtitle_credit"
    assert any(w.startswith("info.not_speech") for w in tr["warnings"])


def test_clear_segments_skip_the_audio_language_check(settings, fake_whisper):
    fake_whisper(SCRIPT)
    tr = asr.transcribe(np.zeros(16000 * 6, dtype=np.float32), settings=settings)
    assert tr["timings"]["language_checked"] == 0 and [s["lang"] for s in tr["segments"]] == ["fr", "fr"]
    assert asr.clear_language("Le budget est OK", 0.5) is None
    assert asr.clear_language("behi, lazem nchoufou le budget", 0.95) is None


def test_transliterated_darija_keeps_its_word_times(settings, fake_whisper):
    fake_whisper([(0.0, 3.0, "باش نعمل اجتماع غدوة", "ar")])
    seg = asr.transcribe(np.zeros(16000 * 4, dtype=np.float32), settings=settings)["segments"][0]
    assert seg["text_original"] and " ".join(w["w"] for w in seg["words"]) == seg["text"]
    assert seg["words"][1]["s"] == pytest.approx(0.75)


# ------------------------------------------------------------- preferences, lock
def test_preferences_apply_now_and_after_a_restart(app, client, settings):
    r = client.put("/api/preferences", json={"output_language": "en", "diarize": False, "auto_minutes": False})
    assert r.status_code == 200
    health = client.get("/api/health").json()
    assert health["defaults"]["output_language"] == "en" and health["preferences"]["auto_minutes"] is False
    again = web.create_app(settings, start_worker=False)
    assert again.state.settings.app.output_language == "en" and again.state.settings.diarize.enabled is False
    assert client.put("/api/preferences", json={"output_language": "xx"}).status_code == 400
    assert client.put("/api/preferences", json={"nope": 1}).status_code == 400
    client.put("/api/preferences", json={"output_language": None})
    assert client.get("/api/health").json()["defaults"]["output_language"] == settings.app.output_language


def test_broken_preferences_file_does_not_block_the_start(settings):
    (settings.paths.data_dir / "preferences.json").write_text("{oops", encoding="utf-8")
    web.create_app(settings, start_worker=False)
    write_json(settings.paths.data_dir / "preferences.json", {"asr_model": "removed-model", "language": "fr"})
    app = web.create_app(settings, start_worker=False)
    assert app.state.settings.asr.model == settings.asr.model and app.state.settings.app.language == "fr"


def test_only_one_server_per_data_folder(tmp_path):
    first, second = FileLock(tmp_path / "server.lock"), FileLock(tmp_path / "server.lock")
    assert first.acquire() and not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


# ------------------------------------------------------------- voices at scale, estimates
def test_grouping_an_hour_of_segments_is_quick():
    from katib.diarize import cluster

    rng = np.random.default_rng(1)
    centres = rng.normal(size=(4, 64))
    embs = np.array([centres[i % 4] + rng.normal(scale=0.4, size=64) for i in range(800)])
    t = time.perf_counter()
    labels = cluster(embs, np.ones(800), 0.45, 8)
    assert len(set(labels)) == 4 and time.perf_counter() - t < 10
    assert all(labels[i] == labels[i % 4] for i in range(800))


def test_a_person_who_speaks_little_is_not_given_to_someone_else():
    from katib.diarize import cluster

    a, b = np.eye(8)[0], np.eye(8)[1]
    embs = np.array([a] * 40 + [b] * 3)
    weights = np.array([5.0] * 40 + [3.0] * 3)  # 9 s out of 209 s
    assert len(set(cluster(embs, weights, 0.45, 8))) == 2
    assert len(set(cluster(embs[:41], np.array([5.0] * 40 + [1.0]), 0.45, 8))) == 1, "a stray second is not a person"


def test_estimates_have_a_fixed_part(tmp_path):
    from katib import perf

    for audio_s in (30, 60, 120, 240):
        perf.record(tmp_path, {"audio_s": audio_s, "stages_s": {"tts": 15.0, "transcription": 2 + audio_s * 0.1}})
    est = perf.estimate_stages(tmp_path, 10)
    assert est["tts"] == pytest.approx(15.0) and est["transcription"] == pytest.approx(3.0, abs=0.2)


def test_quick_clicks_create_a_single_job(settings, storage):
    from concurrent.futures import ThreadPoolExecutor

    mid = storage.create_meeting(title="Clicks")
    runner = JobRunner(storage, lambda: None)  # not started: the jobs stay queued
    with ThreadPoolExecutor(12) as pool:
        ids = {j.id for j in pool.map(lambda _i: runner.submit("process", mid, {}), range(24))}
    assert len(ids) == 1 and len(storage.list_jobs(mid)) == 1


def test_minutes_can_be_corrected_while_the_audio_is_recorded(settings, client, app, monkeypatch):
    """The page says "minutes saved, audio in preparation": the reader starts correcting then."""
    import dataclasses

    from katib import tts

    storage, runner = app.state.storage, app.state.runner
    pipe = Pipeline(storage, dataclasses.replace(settings, tts=dataclasses.replace(settings.tts, enabled=True)))
    segs = [{"id": 0, "t_start": 0, "t_end": 4, "text": "Sami will send the budget tomorrow.", "speaker": None}]
    mid = pipe.create_from_transcript({"segments": segs, "language": "en", "duration_s": 4}, title="Edit", output_language="en")
    pipe.minutes(mid)
    item = storage.load_minutes(mid)["action_items"][0]["id"]
    seen = {}

    def slow_voice(text, _lang, out, _settings):
        seen["spoken"] = text
        job = storage.create_job("process", mid, {})
        storage.update_job(job.id, status="running", stage="writing")
        seen["writing"] = client.patch(f"/api/meetings/{mid}/items/{item}", json={"text": "Never saved"}).status_code
        storage.update_job(job.id, stage="tts")
        seen["tts"] = client.patch(f"/api/meetings/{mid}/items/{item}", json={"text": "Send the final budget"}).status_code
        seen["trash"] = client.delete(f"/api/meetings/{mid}").status_code
        storage.update_job(job.id, status="done", stage="done")
        out.write_bytes(b"RIFF")
        return out

    monkeypatch.setattr(tts, "synthesize", slow_voice)
    pipe.brief(mid)
    assert (seen["writing"], seen["tts"], seen["trash"]) == (409, 200, 409)
    assert "final budget" in storage.load_brief_text(mid) and "final budget" not in seen["spoken"]
    assert storage.load_meta(mid)["brief_audio_stale"] is True  # the audio says the old text
    assert not runner.rewrites(mid)


def test_corrections_made_at_the_same_moment_are_all_kept(settings, client, app):
    from concurrent.futures import ThreadPoolExecutor

    pipe = Pipeline(app.state.storage, settings)
    segs = [{"id": i, "t_start": i * 5, "t_end": i * 5 + 4, "text": f"{who} will send the {what} tomorrow.", "speaker": None} for i, (who, what) in enumerate([("Sami", "budget"), ("Karim", "contract"), ("Lina", "poster"), ("Omar", "invoice")])]
    mid = pipe.create_from_transcript({"segments": segs, "language": "en", "duration_s": 20}, title="Many", output_language="en")
    ids = [a["id"] for a in pipe.minutes(mid)["action_items"]]
    assert len(ids) == 4
    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(lambda i: client.patch(f"/api/meetings/{mid}/items/{i}", json={"text": f"Task {i}"}).status_code, ids))
    assert codes == [200] * 4
    assert {a["text"] for a in app.state.storage.load_minutes(mid)["action_items"]} == {f"Task {i}" for i in ids}


def test_recovered_recording_is_not_saved_twice_when_windows_keeps_the_file(settings, monkeypatch):
    rec = live.LiveRecording(settings.paths.data_dir, {"title": "Conseil"})
    rec.write(PCM * 2)
    rec._fh.close()
    monkeypatch.setattr(live.shutil, "rmtree", lambda *_a, **_k: None)  # an antivirus holds the file
    for _start in range(2):
        with TestClient(web.create_app(settings, start_worker=False)) as c:
            assert len(c.get("/api/meetings").json()["meetings"]) == 1
