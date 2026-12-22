"""Interface language: one catalog per language, English by default, French available.

Stored messages (warnings, job errors) are language-neutral and translated when read,
so a meeting processed with the interface in English reads in French after a switch.
"""

import re
import string

import pytest
from fastapi.testclient import TestClient

from katib import cli, i18n
from katib.pipeline import PipelineError
from katib.web import create_app, job_out


@pytest.fixture(autouse=True)
def _reset_language(monkeypatch):
    monkeypatch.setattr(i18n, "_forced", None)
    monkeypatch.setattr(i18n, "_configured", None)
    monkeypatch.delenv("KATIB_UI_LANGUAGE", raising=False)


def _fields(text: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(text) if f}


def test_catalogs_have_the_same_keys_and_placeholders():
    en, fr = i18n.catalog("en"), i18n.catalog("fr")
    assert set(en) == set(fr)
    for key in en:
        assert _fields(en[key]) == _fields(fr[key]), key
        assert en[key].strip() and fr[key].strip(), key


def test_english_is_the_default_and_french_is_available():
    assert i18n.ui_language() == "en"
    assert i18n.t("err.no_minutes") == "This meeting has no minutes yet."
    assert i18n.t("err.no_minutes", "fr") == "Cette réunion n'a pas encore de compte rendu."
    assert i18n.t("err.no_minutes", "de") == i18n.t("err.no_minutes", "en")  # unknown -> English


def test_language_precedence(monkeypatch):
    i18n.set_ui_language("fr")  # [app] ui_language
    assert i18n.ui_language() == "fr"
    monkeypatch.setenv("KATIB_UI_LANGUAGE", "en")
    assert i18n.ui_language() == "en"
    i18n.set_ui_language("fr", force=True)  # --lang wins over the environment
    assert i18n.ui_language() == "fr"
    assert i18n.ui_language("en") == "en"  # an explicit value wins over everything


def test_stored_message_is_translated_when_read():
    stored = i18n.encode("warn.chunk_failed", n=2, error="timeout")
    assert stored.startswith("warn.chunk_failed ")
    assert i18n.render(stored, "en") == "Window 2: the model failed (timeout); rules used instead."
    assert i18n.render(stored, "fr") == "Fenêtre 2 : le modèle a échoué (timeout) ; règles utilisées."


def test_nested_stored_message_and_free_text():
    inner = i18n.encode("err.tts_no_arabic")
    outer = i18n.encode("warn.no_audio_brief", error=inner)
    assert i18n.render(outer, "fr") == "Pas de résumé audio : Kokoro n'a pas de voix arabe : le résumé reste en texte."
    legacy = "Ollama indisponible (timeout) : extraction par règles."
    assert i18n.render(legacy, "en") == legacy  # old meetings: shown as stored
    assert i18n.render("warn.not_a_key {}", "en") == "warn.not_a_key {}"


def test_localized_error():
    exc = PipelineError("err.item_not_found", id="A9")
    assert str(exc) == "Item not found: A9"
    assert exc.localized("fr") == "Élément introuvable : A9"
    assert exc.code == 'err.item_not_found {"id": "A9"}'
    assert i18n.code_of(exc) == exc.code
    # free text keeps working
    assert str(PipelineError("something odd")) == "something odd"
    # a stored message can be raised again
    assert PipelineError(exc.code).localized("fr") == "Élément introuvable : A9"


def test_braces_in_a_message_are_kept():
    assert i18n.t("err.speaker_mapping") == 'Expected a mapping such as {"Pers A": "Sami"}.'


def test_web_errors_follow_the_interface_language(settings):
    app = create_app(settings, start_worker=False)
    with TestClient(app) as c:
        r = c.get("/api/meetings/nope")
        assert r.status_code == 404 and r.json()["detail"].startswith("Meeting not found")
        r = c.get("/api/meetings/nope", headers={"X-Katib-Lang": "fr"})
        assert r.json()["detail"].startswith("Réunion introuvable")
        r = c.post("/api/meetings", files={"file": ("x.txt", b"hello", "text/plain")}, data={"title": "x"}, headers={"X-Katib-Lang": "fr"})
        assert r.status_code == 400
        assert r.json() == {"detail": "Format non pris en charge : .txt. Utilisez WAV, MP3, M4A, OGG, WEBM, FLAC…", "code": "err.unsupported_format"}
        r = c.get("/api/jobs/missing?lang=fr")
        assert r.status_code == 404 and r.json()["detail"] == "Tâche introuvable."


def test_meeting_warnings_are_rendered_per_request(settings):
    app = create_app(settings, start_worker=False)
    storage = app.state.storage
    mid = storage.create_meeting("w")
    storage.update_meta(mid, warnings=[i18n.encode("warn.rules_only"), "texte libre"])
    with TestClient(app) as c:
        en = c.get(f"/api/meetings/{mid}").json()["warnings"]
        fr = c.get(f"/api/meetings/{mid}", headers={"X-Katib-Lang": "fr"}).json()["warnings"]
    assert en[0].startswith("Notes produced without the language model")
    assert fr[0].startswith("Notes produites sans modèle de langue")
    assert en[1] == fr[1] == "texte libre"


def test_job_progress_code_and_error():
    out = job_out({"message": "transcription:12/79", "error": "err.interrupted"}, "fr")
    assert out["code"] == "transcription:12/79"
    assert out["message"] == "Transcription 12/79"
    assert out["error"] == "Katib a été fermé pendant ce traitement. Ce qui était déjà enregistré est intact."


def test_cli_speaks_english_by_default_and_french_on_request(settings, capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert "Local meeting secretary" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["--lang", "fr", "--help"])
    assert "Secrétaire de réunion local" in capsys.readouterr().out


def test_no_french_left_in_backend_messages():
    """User-facing texts of the backend come from the catalog (minutes rendering and
    prompts are in the meeting's own language and are not interface texts)."""
    from pathlib import Path

    src = Path(i18n.__file__).parent
    pattern = re.compile(r"(raise \w+\(|warnings\.append\(|HTTPException\()\s*f?[\"'][^\"']*[éèàùç]")
    offenders = [f"{p.name}:{n}" for p in src.glob("*.py") for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if pattern.search(line)]
    assert offenders == []
