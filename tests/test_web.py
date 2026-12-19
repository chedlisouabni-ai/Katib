"""FastAPI endpoints (TestClient, no worker thread: jobs are run synchronously)."""

import numpy as np
import pytest
from fastapi.testclient import TestClient

from katib import web
from katib.web import create_app

from .test_pipeline import SCRIPT


@pytest.fixture
def app(settings):
    return create_app(settings, start_worker=False)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def run_job(app, job_id):
    app.state.runner.run_sync(job_id)
    return app.state.runner.snapshot(job_id)


def test_health_reports_local_components(client):
    h = client.get("/api/health").json()
    assert h["llm"]["enabled"] is False
    assert h["asr"]["model"] == "large-v3-turbo"
    assert "fr" in h["defaults"]["output_languages"]


def test_upload_process_and_read_back(app, client, fake_whisper, wav_file):
    fake_whisper(SCRIPT)
    with open(wav_file(12.0), "rb") as fh:
        r = client.post(
            "/api/meetings",
            files={"file": ("reunion.wav", fh, "audio/wav")},
            data={"title": "Réunion web", "language": "auto", "output_language": "fr", "auto_minutes": "true"},
        )
    assert r.status_code == 200, r.text
    body = r.json()
    mid, job_id = body["meeting"]["id"], body["job"]["id"]
    snap = run_job(app, job_id)
    assert snap["status"] == "done", snap
    detail = client.get(f"/api/meetings/{mid}").json()
    assert detail["transcript"]["segments"] and detail["minutes"]["status"] == "draft"
    assert detail["minutes_md"].startswith("#")
    assert detail["has_audio"]
    assert client.get(f"/api/meetings/{mid}/audio").status_code == 200
    listing = client.get("/api/meetings").json()["meetings"]
    assert any(m["id"] == mid for m in listing)


def test_bad_upload_format(client):
    r = client.post("/api/meetings", files={"file": ("x.txt", b"hello", "text/plain")}, data={"title": "x"})
    assert r.status_code == 400


def _transcript_meeting(app, demo_transcript):
    from katib.pipeline import Pipeline

    pipe = Pipeline(app.state.storage, app.state.settings)
    mid = pipe.create_from_transcript(demo_transcript, title="Démo", started_at="2026-11-09", output_language="fr")
    pipe.minutes(mid)
    return mid


def test_edit_item_review_and_exports(app, client, demo_transcript):
    mid = _transcript_meeting(app, demo_transcript)
    minutes = client.get(f"/api/meetings/{mid}").json()["minutes"]
    item = minutes["action_items"][0]
    r = client.patch(f"/api/meetings/{mid}/items/{item['id']}", json={"owner": "Amina", "due": "2026-11-30"})
    assert r.status_code == 200
    wrong = minutes["decisions"][-1]["id"]
    assert client.delete(f"/api/meetings/{mid}/items/{wrong}").json()["removed"] == wrong
    after = client.get(f"/api/meetings/{mid}").json()
    assert all(d["id"] != wrong for d in after["minutes"]["decisions"])
    assert any(r["id"] == wrong for r in after["meta"]["removed_items"]), "rejected items stay traceable"
    assert client.post(f"/api/meetings/{mid}/review", json={"reviewed": True}).json()["status"] == "reviewed"
    for fmt in ("md", "txt", "whatsapp", "json", "docx", "pdf"):
        resp = client.get(f"/api/meetings/{mid}/export/{fmt}")
        assert resp.status_code == 200, (fmt, resp.text)
        assert len(resp.content) > 100
    assert client.get(f"/api/meetings/{mid}/export/xyz").status_code == 400
    assert client.get(f"/api/meetings/{mid}/export/ogg").status_code == 400, "no brief audio yet"


def test_ask_search_rename_delete(app, client, demo_transcript):
    mid = _transcript_meeting(app, demo_transcript)
    ans = client.post(f"/api/meetings/{mid}/ask", json={"question": "What is the capital of Australia?"}).json()
    assert ans["found"] is False and ans["method"] == "refused"
    ans = client.post(f"/api/meetings/{mid}/ask", json={"question": "Who books the venue?"}).json()
    assert ans["citations"]
    res = client.get("/api/search", params={"q": "catering"}).json()["results"]
    assert res and res[0]["meeting_id"] == mid
    assert client.post(f"/api/meetings/{mid}/speakers", json={"mapping": {"Sami": "Sami B."}}).status_code == 200
    assert client.get(f"/api/meetings/{mid}").json()["transcript"]["segments"][1]["speaker"] == "Sami B."
    assert client.patch(f"/api/meetings/{mid}", json={"title": "Nouveau titre"}).json()["title"] == "Nouveau titre"
    assert client.delete(f"/api/meetings/{mid}").status_code == 200
    assert client.get(f"/api/meetings/{mid}").status_code == 404


def test_job_websocket_streams_progress(app, client, demo_transcript):
    mid = _transcript_meeting(app, demo_transcript)
    job = client.post(f"/api/meetings/{mid}/jobs", json={"kind": "brief"}).json()
    run_job(app, job["id"])
    with client.websocket_connect(f"/api/jobs/{job['id']}/ws") as ws:
        msg = ws.receive_json()
    assert msg["status"] == "done"


def test_live_websocket_records_and_queues_processing(app, client, monkeypatch, fake_whisper):
    def fake_decoder(settings, language=None):
        def decode(window):
            n = len(window) / 16000.0
            return [(0.1, min(n, 0.5), "hello"), (0.6, min(n, 1.0), "everyone")] if n > 1.0 else []

        return decode

    monkeypatch.setattr(web, "whisper_decoder", fake_decoder)
    fake_whisper(SCRIPT)
    pcm = (np.sin(np.arange(16000) / 5) * 8000).astype(np.int16).tobytes()
    captions = []
    with client.websocket_connect("/api/live?title=Direct&language=auto&auto_minutes=false") as ws:
        for _ in range(4):
            ws.send_bytes(pcm)
            captions.append(ws.receive_json())
        ws.send_text('{"type": "stop"}')
        while True:
            msg = ws.receive_json()
            if msg["type"] == "saved":
                break
    assert any(c.get("type") == "caption" for c in captions)
    snap = run_job(app, msg["job_id"])
    assert snap["status"] == "done"
    tr = client.get(f"/api/meetings/{msg['meeting_id']}").json()["transcript"]
    assert tr and tr["segments"]
