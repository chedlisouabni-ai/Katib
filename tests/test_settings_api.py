"""Whisper model choice, glossary editing and UI catalog coverage (offline, nothing downloaded)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from katib import glossary, jobs, whisper_models
from katib.pipeline import Pipeline
from katib.web import create_app

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def app(settings):
    return create_app(settings, start_worker=False)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def fake_install(settings, name: str, size: int = 1000) -> None:
    d = whisper_models.folder(settings, name)
    d.mkdir(parents=True, exist_ok=True)
    (d / "model.bin").write_bytes(b"\0" * size)


# ------------------------------------------------------------------ whisper_models
def test_listing_shows_sizes_before_download(settings):
    data = whisper_models.listing(settings)
    assert data["default"] == settings.asr.model
    names = [m["name"] for m in data["models"]]
    assert names[:4] == ["large-v3", "large-v3-turbo", "small", "base"]
    profiles = {m["name"]: m["profile"] for m in data["models"]}
    assert profiles == {"large-v3": "quality", "large-v3-turbo": "balanced", "small": "speed", "base": "low_memory"}
    assert all(m["size_mb"] > 0 and m["installed"] is False for m in data["models"])


def test_listing_marks_installed_and_custom_models(settings):
    fake_install(settings, "small")
    fake_install(settings, "my-finetune", size=2_000_000)
    rows = {m["name"]: m for m in whisper_models.listing(settings)["models"]}
    assert rows["small"]["installed"] is True
    assert rows["base"]["installed"] is False
    assert rows["my-finetune"]["profile"] == "custom" and rows["my-finetune"]["size_mb"] == 2


def test_usable_only_default_or_installed(settings):
    assert whisper_models.usable(settings, settings.asr.model)  # default: even if not on disk yet
    assert not whisper_models.usable(settings, "small")
    assert not whisper_models.usable(settings, "")
    assert not whisper_models.usable(settings, None)
    fake_install(settings, "small")
    assert whisper_models.usable(settings, "small")


def test_pipeline_uses_the_meeting_model_only_when_installed(settings):
    pipe = Pipeline(settings)
    assert pipe.asr_settings({}).asr.model == settings.asr.model
    assert pipe.asr_settings({"asr_model": "small"}).asr.model == settings.asr.model  # not installed
    fake_install(settings, "small")
    assert pipe.asr_settings({"asr_model": "small"}).asr.model == "small"
    assert settings.asr.model != "small"  # the global settings are untouched


def test_download_job_plan():
    assert jobs.plan_for("download_model", {"model": "small"}, None, None) == ["download"]


# ------------------------------------------------------------------ web endpoints
def test_models_endpoint(client):
    data = client.get("/api/models/whisper").json()
    assert data["default"] == "large-v3-turbo"
    assert {m["name"] for m in data["models"]} >= {"large-v3", "large-v3-turbo", "small", "base"}
    assert "loaded" in data


def test_download_rejects_unknown_model(client):
    r = client.post("/api/models/whisper/not-a-model/download", headers={"X-Katib-Lang": "en"})
    assert r.status_code == 400
    assert r.json()["code"].startswith("err.unknown_model")


def test_download_job_is_queued_once_per_model(app, client):
    first = client.post("/api/models/whisper/small/download").json()
    second = client.post("/api/models/whisper/small/download").json()
    assert first["kind"] == "download_model"
    assert first["id"] == second["id"]  # no second download of the same model
    assert app.state.runner.snapshot(first["id"])["status"] == "queued"  # worker not started: nothing fetched


@pytest.mark.parametrize(
    ("model", "code"),
    [("not-a-model", "err.unknown_model"), ("small", "err.model_not_installed")],
)
def test_upload_validates_the_model(client, wav_file, model, code):
    with open(wav_file(3.0), "rb") as fh:
        r = client.post(
            "/api/meetings",
            files={"file": ("m.wav", fh, "audio/wav")},
            data={"title": "x", "asr_model": model},
            headers={"X-Katib-Lang": "fr"},
        )
    assert r.status_code == 400
    body = r.json()
    assert body["code"].startswith(code)
    assert model in body["detail"]


def test_upload_stores_an_installed_model(settings, client, wav_file):
    fake_install(settings, "small")
    with open(wav_file(3.0), "rb") as fh:
        r = client.post("/api/meetings", files={"file": ("m.wav", fh, "audio/wav")}, data={"title": "x", "asr_model": "small", "auto_minutes": "false"})
    assert r.status_code == 200, r.text
    mid = r.json()["meeting"]["id"]
    assert client.get(f"/api/meetings/{mid}").json()["meta"]["asr_model"] == "small"


def test_glossary_round_trip_keeps_comments_and_backup(settings, client):
    assert client.get("/api/glossary").json() == {"text": "", "entries": 0}
    first = "# Noms propres\nAfif\ncap = plafonner\n"
    r = client.put("/api/glossary", json={"text": first}).json()
    assert r["entries"] == 2 and r["text"] == first
    second = "# Noms propres\r\nAfif\r\nKatib   \r\n"
    r = client.put("/api/glossary", json={"text": second}).json()
    assert r["text"] == "# Noms propres\nAfif\nKatib\n"
    bak = glossary.path(settings.paths.data_dir).with_suffix(".txt.bak")
    assert bak.read_text(encoding="utf-8") == first  # previous version kept


# ------------------------------------------------------------------ web catalog
def test_every_key_used_by_the_web_app_exists_in_both_catalogs():
    src = ROOT / "web" / "src"
    if not src.exists():
        pytest.skip("web sources not present")
    used: set[str] = set()
    for f in src.rglob("*.js*"):
        used |= set(re.findall(r"""\bt\(\s*["'`]([a-z_]+\.[a-z0-9_.]+)["'`]""", f.read_text(encoding="utf-8")))
    assert len(used) > 100
    for lang in ("en", "fr"):
        catalog = json.loads((ROOT / "src" / "katib" / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
        missing = sorted(k for k in used if k not in catalog)
        assert not missing, f"{lang}: {missing}"
