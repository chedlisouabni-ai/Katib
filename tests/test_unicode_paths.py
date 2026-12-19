"""Unicode path audit: Katib's whole chain in a folder named "Katib – Réunions été éà µ".

Afif's Windows user name contains "µ"; meetings can live under OneDrive or "Réunions".
Everything here runs on real files with the same names (Linux file system, UTF-8):
the Windows-only parts (espeak-ng short names, console code page) are covered in
test_windows.py.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from katib import export, library_import
from katib.config import load_settings, set_settings
from katib.pipeline import Pipeline
from katib.storage import Storage

from .test_pipeline import SCRIPT

UNICODE_DIR = "Katib – Réunions été éà µ"


@pytest.fixture
def unicode_settings(tmp_path):
    root = tmp_path / UNICODE_DIR
    env = {
        "KATIB_HOME": str(Path(__file__).resolve().parents[1]),
        "KATIB_DATA_DIR": str(root / "data µ"),
        "KATIB_CONFIG": str(root / "config été.toml"),
        "KATIB_LLM_ENABLED": "0",
        "KATIB_TTS_ENABLED": "0",
    }
    (root).mkdir(parents=True)
    (root / "config été.toml").write_text('[app]\nui_language = "fr"\n', encoding="utf-8")
    s = load_settings(environ=env)
    s.paths.ensure()
    set_settings(s)
    yield s
    set_settings(None)


def test_full_chain_in_a_unicode_folder(unicode_settings, fake_whisper, wav_file, tmp_path):
    s = unicode_settings
    assert UNICODE_DIR in str(s.paths.data_dir) and s.app.ui_language == "fr"
    fake_whisper(SCRIPT)
    storage = Storage(s)
    pipe = Pipeline(storage, s)
    src = wav_file(12.0, name="réunion été µ – bureau.wav")
    mid = pipe.create_from_audio(src, title="Réunion d'été – µ", started_at="2026-07-01")
    pipe.process(mid, speak=False)

    folder = storage.meeting_dir(mid)
    assert UNICODE_DIR in str(folder) and (folder / "transcript.json").exists() and (folder / "minutes.md").exists()
    assert storage.load_minutes(mid)["action_items"]
    assert any(m["id"] == mid for m in storage.list_meetings())
    assert storage.sync_from_disk()["total"] == 1  # SQLite index in the Unicode folder

    out_dir = tmp_path / UNICODE_DIR / "exports été"
    out_dir.mkdir()
    minutes = storage.load_minutes(mid)
    md = out_dir / "compte rendu été µ.md"
    md.write_text(export.export_text(minutes, "md"), encoding="utf-8")
    assert "Sami" in md.read_text(encoding="utf-8")
    pytest.importorskip("docx")
    pytest.importorskip("fpdf")
    assert export.export_docx(minutes, out_dir / "compte rendu été µ.docx").stat().st_size > 1000
    assert export.export_pdf(minutes, out_dir / "compte rendu été µ.pdf").read_bytes()[:4] == b"%PDF"


def test_import_from_and_into_unicode_folders(unicode_settings, tmp_path, fake_whisper, wav_file):
    s = unicode_settings
    fake_whisper(SCRIPT)
    old = Storage(load_settings(environ={
        "KATIB_HOME": str(Path(__file__).resolve().parents[1]),
        "KATIB_DATA_DIR": str(tmp_path / "Ancienne bibliothèque µ" / "katib" / "data"),
        "KATIB_CONFIG": str(tmp_path / "absent.toml"),
        "KATIB_LLM_ENABLED": "0",
        "KATIB_TTS_ENABLED": "0",
    }))
    old.paths.ensure()
    mid = Pipeline(old, old.settings).create_from_audio(wav_file(4.0, name="été.wav"), title="Vieille réunion µ")
    report = library_import.apply(Storage(s), old.paths.data_dir)
    assert [c["id"] for c in report["copied"]] == [mid]
    data = json.loads(Path(report["report"]).read_text(encoding="utf-8"))
    assert "Ancienne bibliothèque µ" in data["copied"][0]["from"]
