"""Import meetings from another Katib library (an older install, a copy on the Desktop…).

Safety rules, in this order:

* the source is only read: nothing in it is moved, renamed, rewritten or deleted;
* the default is a preview: ``plan()`` lists what would be imported and touches nothing;
* a meeting already in the library is skipped. "Already there" is decided on the content,
  not on the name: the SHA-256 of its recording (``audio.wav`` or the first audio file),
  or of its transcript text when it has no audio;
* a name already used by another meeting gets a suffix (``-import``, ``-import-2``…):
  an existing meeting is never overwritten;
* each meeting is copied into a hidden ``.importing-…`` folder first, then renamed, so an
  interrupted import leaves no half-copied meeting in the library;
* the result is written to ``data/imports/<time>.json`` (what was copied, from where).
"""

from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from .i18n import LocalizedError
from .storage import Storage
from .util import log, read_json, rename_folder, write_json

AUDIO_EXTS = (".wav", ".mp3", ".m4a", ".ogg", ".opus", ".webm", ".flac", ".aac", ".mp4")
NOT_RECORDINGS = {"brief.wav", "answer.wav", "brief.ogg"}
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
_CHUNK = 1 << 20


class LibraryImportError(LocalizedError):
    """A coded message (``err.import_*``), rendered in the user's language."""


@dataclass
class Candidate:
    source: str
    meeting_id: str
    title: str
    started_at: str | None
    duration_s: float | None
    size_mb: float
    has_audio: bool
    has_minutes: bool
    fingerprint: str | None
    fingerprint_of: str  # audio | transcript | none
    status: str = "new"  # new | duplicate | unreadable
    duplicate_of: str | None = None
    target_id: str | None = None
    reason: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Plan:
    source: str
    meetings_dir: str
    candidates: list[Candidate] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        out = {"new": 0, "duplicate": 0, "unreadable": 0}
        for c in self.candidates:
            out[c.status] = out.get(c.status, 0) + 1
        out["total"] = len(self.candidates)
        return out

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "meetings_dir": self.meetings_dir,
            "counts": self.counts,
            "size_mb": round(sum(c.size_mb for c in self.candidates if c.status == "new"), 1),
            "candidates": [c.to_dict() for c in self.candidates],
        }


# ------------------------------------------------------------------ discovery
def _is_meeting_folder(path: Path) -> bool:
    return path.is_dir() and ((path / "meta.json").exists() or (path / "transcript.json").exists())


def meeting_folders(source: str | Path) -> list[Path]:
    """Meeting folders under ``source``: a Katib data folder (``…/data``), its ``meetings``
    folder, the project folder that contains ``data``, or a single meeting folder."""
    src = Path(source).expanduser()
    if not src.exists() or not src.is_dir():
        raise LibraryImportError("err.import_source_missing", path=str(src))
    if _is_meeting_folder(src):
        return [src]
    for root in (src / "data" / "meetings", src / "meetings", src):
        if root.is_dir():
            found = sorted(p for p in root.iterdir() if _is_meeting_folder(p) and not p.name.startswith("."))
            if found:
                return found
    return []


# --------------------------------------------------------------- fingerprints
def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _recording(folder: Path) -> Path | None:
    if (folder / "audio.wav").is_file():
        return folder / "audio.wav"
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS and p.name not in NOT_RECORDINGS)
    return files[0] if files else None


def _transcript_text(folder: Path) -> str:
    data = read_json(folder / "transcript.json") if (folder / "transcript.json").exists() else None
    if not isinstance(data, dict):
        return ""
    segments = data.get("segments") or []
    return "\n".join(" ".join(str(s.get("text", "")).split()) for s in segments if isinstance(s, dict)).strip()


def fingerprint(folder: Path) -> tuple[str | None, str]:
    """``("audio:<sha256>", "audio")``, ``("text:<sha256>", "transcript")`` or ``(None, "none")``."""
    rec = _recording(folder)
    if rec is not None:
        return "audio:" + _sha256_file(rec), "audio"
    text = _transcript_text(folder)
    if text:
        return "text:" + hashlib.sha256(text.encode("utf-8")).hexdigest(), "transcript"
    return None, "none"


def _folder_mb(folder: Path) -> float:
    total = 0
    for p in folder.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return round(total / 1e6, 1)


def library_fingerprints(storage: Storage) -> dict[str, str]:
    """Fingerprint → meeting id, for every meeting already in the library."""
    out: dict[str, str] = {}
    root = storage.paths.meetings_dir
    if not root.exists():
        return out
    for folder in sorted(root.iterdir()):
        if not _is_meeting_folder(folder) or folder.name.startswith("."):
            continue
        try:
            fp, _kind = fingerprint(folder)
        except OSError as exc:
            log.warning("fingerprint of %s failed: %s", folder, exc)
            continue
        if fp:
            out.setdefault(fp, folder.name)
    return out


# ----------------------------------------------------------------------- plan
def _describe(folder: Path) -> Candidate:
    meta = read_json(folder / "meta.json", default={}) or {}
    if not isinstance(meta, dict):
        meta = {}
    fp, kind = fingerprint(folder)
    return Candidate(
        source=str(folder),
        meeting_id=folder.name,
        title=str(meta.get("title") or folder.name),
        started_at=meta.get("started_at") or meta.get("created_at"),
        duration_s=meta.get("duration_s"),
        size_mb=_folder_mb(folder),
        has_audio=_recording(folder) is not None,
        has_minutes=(folder / "minutes.json").exists() or (folder / "minutes.md").exists(),
        fingerprint=fp,
        fingerprint_of=kind,
    )


def _free_id(wanted: str, taken: set[str]) -> str:
    base = wanted if _ID_RE.match(wanted) else re.sub(r"[^A-Za-z0-9._-]+", "-", wanted).strip("-.")[:100] or "meeting"
    if base not in taken:
        return base
    candidate, n = f"{base}-import", 2
    while candidate in taken:
        candidate = f"{base}-import-{n}"
        n += 1
    return candidate


def plan(storage: Storage, source: str | Path) -> Plan:
    """What an import from ``source`` would do. Reads only; changes nothing anywhere."""
    src = Path(source).expanduser()
    library = storage.paths.meetings_dir.resolve()
    try:
        resolved = src.resolve()
    except OSError:
        resolved = src
    if resolved == library or library in resolved.parents or resolved == storage.paths.data_dir.resolve():
        raise LibraryImportError("err.import_same_library", path=str(src))
    result = Plan(source=str(src), meetings_dir=str(storage.paths.meetings_dir))
    known = library_fingerprints(storage)
    taken = {p.name for p in storage.paths.meetings_dir.iterdir()} if storage.paths.meetings_dir.exists() else set()
    seen: dict[str, str] = {}
    for folder in meeting_folders(src):
        try:
            cand = _describe(folder)
        except OSError as exc:
            result.candidates.append(
                Candidate(str(folder), folder.name, folder.name, None, None, 0.0, False, False, None, "none", status="unreadable", reason=str(exc))
            )
            continue
        if cand.fingerprint and cand.fingerprint in known:
            cand.status, cand.duplicate_of = "duplicate", known[cand.fingerprint]
        elif cand.fingerprint and cand.fingerprint in seen:
            cand.status, cand.duplicate_of = "duplicate", seen[cand.fingerprint]
        else:
            cand.target_id = _free_id(cand.meeting_id, taken)
            taken.add(cand.target_id)
            if cand.fingerprint:
                seen[cand.fingerprint] = cand.target_id
        result.candidates.append(cand)
    return result


# ---------------------------------------------------------------------- apply
def apply(storage: Storage, source: str | Path, progress: Callable[[float, str], None] | None = None) -> dict:
    """Copy the new meetings of ``source`` into the library. The source is never changed."""
    p = plan(storage, source)
    todo = [c for c in p.candidates if c.status == "new"]
    copied: list[dict] = []
    failed: list[dict] = []
    for i, cand in enumerate(todo):
        if progress:
            progress(i / max(len(todo), 1), f"importing:{cand.title}")
        target = storage.paths.meetings_dir / str(cand.target_id)
        staging = storage.paths.meetings_dir / f".importing-{cand.target_id}"
        try:
            if staging.exists():
                shutil.rmtree(staging)  # our own leftover from an interrupted import
            shutil.copytree(cand.source, staging, copy_function=shutil.copy2)
            if target.exists():  # appeared meanwhile: never overwrite
                raise FileExistsError(str(target))
            _record_origin(staging, cand)
            rename_folder(staging, target)
            copied.append({"from": cand.source, "to": str(target), "id": cand.target_id, "title": cand.title})
        except OSError as exc:
            log.warning("import of %s failed: %s", cand.source, exc)
            shutil.rmtree(staging, ignore_errors=True)
            failed.append({"from": cand.source, "error": str(exc)})
    not_indexed = []
    for item in copied:
        try:
            storage.index_meeting(item["id"])
        except Exception as exc:  # noqa: BLE001 - the files are copied; only the search index lacks it
            log.warning("index of %s failed: %s", item["id"], exc)
            not_indexed.append({"id": item["id"], "error": str(exc)})
    report = {
        "source": p.source,
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "copied": copied,
        "skipped_duplicates": [{"from": c.source, "same_as": c.duplicate_of} for c in p.candidates if c.status == "duplicate"],
        "unreadable": [{"from": c.source, "error": c.reason} for c in p.candidates if c.status == "unreadable"],
        "failed": failed,
        "not_indexed": not_indexed,
    }
    log_dir = storage.paths.data_dir / "imports"
    log_dir.mkdir(parents=True, exist_ok=True)
    report_path = log_dir / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    write_json(report_path, report)
    report["report"] = str(report_path)
    if progress:
        progress(1.0, "")
    return report


def _record_origin(folder: Path, cand: Candidate) -> None:
    """Note in the copied meta.json where the meeting came from (the source keeps its own)."""
    meta_path = folder / "meta.json"
    meta = read_json(meta_path, default=None) if meta_path.exists() else None
    if not isinstance(meta, dict):
        return
    meta["imported_from"] = cand.source
    if cand.target_id and meta.get("meeting_id") not in (None, cand.target_id):
        meta["original_meeting_id"] = meta.get("meeting_id")
        meta["meeting_id"] = cand.target_id
    write_json(meta_path, meta)


def default_sources(home: Path | None = None) -> list[str]:
    """Usual places of an older library on this computer that exist (nothing is read)."""
    home = home or Path.home()
    out: list[str] = []
    for base in (home / "Desktop", home / "OneDrive" / "Desktop", home / "Bureau", home / "Documents", home):
        cand = base / "katib" / "data"
        if (cand / "meetings").is_dir():
            out.append(str(cand))
    return out

