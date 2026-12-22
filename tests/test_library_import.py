"""Import of an older library: preview first, dedupe by content, copies only, Unicode paths."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from katib import library_import
from katib.audio import save_wav
from katib.cli import main
from katib.library_import import LibraryImportError

UNICODE_DIR = "Katib – Réunions été éà µ"


def _snapshot(root: Path) -> dict[str, str]:
    """Path → sha256 of every file under root (to prove the source is untouched)."""
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _old_meeting(meetings: Path, mid: str, title: str, *, seed: int | None, text: str = "Bonjour à tous") -> Path:
    folder = meetings / mid
    folder.mkdir(parents=True)
    (folder / "meta.json").write_text(json.dumps({"meeting_id": mid, "title": title, "started_at": "2026-11-02T10:00:00", "duration_s": 75.0}, ensure_ascii=False), encoding="utf-8")
    (folder / "transcript.json").write_text(json.dumps({"segments": [{"id": 0, "start": 0, "end": 2, "text": text}]}, ensure_ascii=False), encoding="utf-8")
    (folder / "minutes.md").write_text(f"# {title}\n", encoding="utf-8")
    if seed is not None:
        rng = np.random.default_rng(seed)
        save_wav(folder / "audio.wav", (rng.standard_normal(16000) * 0.1).astype(np.float32))
    return folder


@pytest.fixture
def old_library(tmp_path) -> Path:
    data = tmp_path / UNICODE_DIR / "katib" / "data"
    meetings = data / "meetings"
    _old_meeting(meetings, "20261102-100000-bureau-du-club", "Bureau du club – été", seed=1)
    _old_meeting(meetings, "20261103-100000-atelier", "Atelier µ", seed=2)
    _old_meeting(meetings, "20261104-090000-sans-audio", "Notes sans audio", seed=None, text="Réunion sans enregistrement")
    # the same recording saved twice under two names (copied folder)
    dup = _old_meeting(meetings, "20261105-100000-copie", "Copie", seed=None)
    (dup / "audio.wav").write_bytes((meetings / "20261103-100000-atelier" / "audio.wav").read_bytes())
    (meetings / ".cache").mkdir()
    (meetings / "notes-en-vrac").mkdir()  # not a meeting
    return data


def test_preview_changes_nothing_anywhere(storage, old_library):
    before_src = _snapshot(old_library)
    before_lib = _snapshot(storage.paths.meetings_dir)
    plan = library_import.plan(storage, old_library).to_dict()
    assert plan["counts"] == {"new": 3, "duplicate": 1, "unreadable": 0, "total": 4}
    dup = next(c for c in plan["candidates"] if c["meeting_id"].endswith("copie"))
    assert dup["status"] == "duplicate" and dup["duplicate_of"] == "20261103-100000-atelier"
    no_audio = next(c for c in plan["candidates"] if c["meeting_id"].endswith("sans-audio"))
    assert no_audio["fingerprint_of"] == "transcript"
    assert _snapshot(old_library) == before_src
    assert _snapshot(storage.paths.meetings_dir) == before_lib


def test_apply_copies_and_never_touches_the_source(storage, old_library):
    before_src = _snapshot(old_library)
    report = library_import.apply(storage, old_library)
    assert len(report["copied"]) == 3 and not report["failed"]
    assert _snapshot(old_library) == before_src  # source untouched, byte for byte
    ids = {m["id"] for m in storage.list_meetings()}
    assert {"20261102-100000-bureau-du-club", "20261103-100000-atelier", "20261104-090000-sans-audio"} <= ids
    copied = storage.meeting_dir("20261102-100000-bureau-du-club")
    assert (copied / "audio.wav").read_bytes() == (old_library / "meetings" / copied.name / "audio.wav").read_bytes()
    meta = json.loads((copied / "meta.json").read_text(encoding="utf-8"))
    assert meta["imported_from"].endswith(copied.name) and UNICODE_DIR in meta["imported_from"]
    assert Path(report["report"]).exists()
    assert not any(p.name.startswith(".importing-") for p in storage.paths.meetings_dir.iterdir())


def test_second_import_finds_everything_already_there(storage, old_library):
    library_import.apply(storage, old_library)
    plan = library_import.plan(storage, old_library)
    assert plan.counts["new"] == 0 and plan.counts["duplicate"] == 4
    report = library_import.apply(storage, old_library)
    assert report["copied"] == []


def test_name_clash_with_other_content_gets_a_new_name(storage, old_library):
    taken = storage.paths.meetings_dir / "20261102-100000-bureau-du-club"
    taken.mkdir(parents=True)
    (taken / "meta.json").write_text(json.dumps({"title": "Autre réunion"}), encoding="utf-8")
    (taken / "transcript.json").write_text(json.dumps({"segments": [{"id": 0, "text": "autre chose"}]}), encoding="utf-8")
    before = _snapshot(taken)
    report = library_import.apply(storage, old_library)
    new_ids = {c["id"] for c in report["copied"]}
    assert "20261102-100000-bureau-du-club-import" in new_ids
    assert _snapshot(taken) == before  # the existing meeting is not overwritten
    meta = json.loads((storage.meeting_dir("20261102-100000-bureau-du-club-import") / "meta.json").read_text(encoding="utf-8"))
    assert meta["meeting_id"] == "20261102-100000-bureau-du-club-import"
    assert meta["original_meeting_id"] == "20261102-100000-bureau-du-club"


def test_project_folder_or_meetings_folder_are_accepted(storage, old_library):
    project = old_library.parent
    assert len(library_import.meeting_folders(project)) == 4
    assert len(library_import.meeting_folders(old_library / "meetings")) == 4
    one = old_library / "meetings" / "20261103-100000-atelier"
    assert library_import.meeting_folders(one) == [one]


def test_refuses_the_current_library_and_missing_folders(storage, tmp_path):
    with pytest.raises(LibraryImportError):
        library_import.plan(storage, storage.paths.data_dir)
    with pytest.raises(LibraryImportError):
        library_import.plan(storage, storage.paths.meetings_dir)
    with pytest.raises(LibraryImportError):
        library_import.plan(storage, tmp_path / "absent")


def test_cli_preview_then_apply(settings, old_library, capsys):
    assert main(["--lang", "en", "import-library", str(old_library)]) == 0
    out = capsys.readouterr().out
    assert "Preview only" in out and "3 new, 1 already there" in out
    assert not (settings.paths.meetings_dir / "20261103-100000-atelier").exists()
    assert main(["--lang", "fr", "import-library", str(old_library), "--apply"]) == 0
    out = capsys.readouterr().out
    assert "3 réunion(s) copiée(s)" in out
    assert (settings.paths.meetings_dir / "20261103-100000-atelier" / "audio.wav").exists()


def test_default_source_is_found_on_the_desktop(tmp_path):
    (tmp_path / "Desktop" / "katib" / "data" / "meetings").mkdir(parents=True)
    assert library_import.default_sources(tmp_path) == [str(tmp_path / "Desktop" / "katib" / "data")]
    assert library_import.default_sources(tmp_path / "nobody") == []


def test_web_preview_then_import_job(settings, old_library):
    from fastapi.testclient import TestClient

    from katib.web import create_app

    app = create_app(settings, start_worker=False)
    with TestClient(app) as client:
        before = _snapshot(old_library)
        r = client.post("/api/library/import/preview", json={"path": f'"{old_library}"'}, headers={"X-Katib-Lang": "fr"})
        assert r.status_code == 200 and r.json()["counts"]["new"] == 3
        bad = client.post("/api/library/import/preview", json={"path": str(settings.paths.data_dir)}, headers={"X-Katib-Lang": "fr"})
        assert bad.status_code == 400 and "bibliothèque actuelle" in bad.json()["detail"]
        job = client.post("/api/library/import", json={"path": str(old_library)}).json()
        again = client.post("/api/library/import", json={"path": str(old_library)}).json()
        assert job["kind"] == "import_library" and again["id"] == job["id"]  # one import at a time
        app.state.runner._execute(job["id"])
        done = app.state.runner.snapshot(job["id"])
        assert done["status"] == "done" and len(done["result"]["copied"]) == 3
        assert _snapshot(old_library) == before
        listed = client.get("/api/meetings").json()["meetings"]
        assert {"20261103-100000-atelier", "20261104-090000-sans-audio"} <= {m["id"] for m in listed}


def test_import_waits_for_an_antivirus_that_holds_a_copied_file(storage, old_library, monkeypatch):
    """Seen on Windows: renaming a folder just copied fails for a moment (PermissionError)."""
    from katib import util

    real, refused = util.os.rename, []

    def busy(src, dst):
        if len(refused) < 3:
            refused.append(src)
            raise PermissionError(13, "in use", str(src))
        real(src, dst)

    monkeypatch.setattr(util.os, "rename", busy)
    report = library_import.apply(storage, old_library)
    assert len(refused) == 3 and len(report["copied"]) == 3 and report["failed"] == []
