"""Meeting storage: one folder per meeting (source of truth) + a SQLite index.

The folder holds transcript.json, notes.json, minutes.json/.md, brief.txt/.wav,
meta.json and audio.wav. SQLite indexes meetings, transcript segments (for search)
and background jobs. ``sync_from_disk`` rebuilds the index from the folders, so
meetings produced by older Katib versions show up without conversion.

Paths stored on disk are always relative to the meeting folder.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .config import Settings, get_settings
from .i18n import t
from .schema import validation_errors
from .util import log, now_iso, read_json, slugify, write_json, write_text

DB_VERSION = 2
ARTIFACTS = (
    "audio.wav",
    "transcript.json",
    "notes.json",
    "minutes.json",
    "minutes.md",
    "brief.txt",
    "brief.wav",
    "meta.json",
)
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
_TEST_RE = re.compile(r"(^|[^a-z])(test|probe|smoke|e2e|latency|check|demo-run)([^a-z]|$)", re.IGNORECASE)

LEGACY_COLUMNS = {
    "id": "TEXT PRIMARY KEY",
    "title": "TEXT NOT NULL",
    "started_at": "TEXT",
    "duration_s": "REAL",
    "language": "TEXT",
    "created_at": "TEXT NOT NULL",
    "dir": "TEXT NOT NULL",
    "transcript_json": "TEXT",
    "minutes_json": "TEXT",
    "brief_text": "TEXT",
}
NEW_COLUMNS = {
    "updated_at": "TEXT",
    "status": "TEXT",
    "is_test": "INTEGER DEFAULT 0",
    "output_language": "TEXT",
    "languages": "TEXT",
    "speakers": "TEXT",
    "n_decisions": "INTEGER DEFAULT 0",
    "n_actions": "INTEGER DEFAULT 0",
    "n_questions": "INTEGER DEFAULT 0",
    "has_audio": "INTEGER DEFAULT 0",
    "has_minutes": "INTEGER DEFAULT 0",
    "has_brief": "INTEGER DEFAULT 0",
    "legacy": "INTEGER DEFAULT 0",
    "method": "TEXT",
    "folder_mtime": "REAL",
}


class MeetingNotFound(KeyError):
    pass


def looks_like_test(meeting_id: str, title: str) -> bool:
    return bool(_TEST_RE.search(title or "") or _TEST_RE.search(meeting_id or ""))


@dataclass
class Job:
    id: str
    kind: str
    meeting_id: str | None
    status: str
    progress: float
    stage: str
    message: str
    error: str | None
    created_at: str
    updated_at: str
    params: dict
    result: dict
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


class Storage:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self.paths = self.settings.paths
        self.paths.ensure()
        self._lock = threading.RLock()
        self._migrate()

    # ------------------------------------------------------------------ db
    @contextmanager
    def db(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.paths.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _migrate(self) -> None:
        with self._lock, self.db() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meetings'").fetchone()
            if not exists:
                cols = {**LEGACY_COLUMNS, **NEW_COLUMNS}
                conn.execute(f"CREATE TABLE meetings ({', '.join(f'{k} {v}' for k, v in cols.items())})")
            else:
                have = {r["name"] for r in conn.execute("PRAGMA table_info(meetings)")}
                for name, decl in NEW_COLUMNS.items():
                    if name not in have:
                        conn.execute(f"ALTER TABLE meetings ADD COLUMN {name} {decl}")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS segments (
                    meeting_id TEXT NOT NULL,
                    seg_id INTEGER NOT NULL,
                    t_start REAL NOT NULL,
                    t_end REAL NOT NULL,
                    speaker TEXT,
                    lang TEXT,
                    text TEXT NOT NULL,
                    PRIMARY KEY (meeting_id, seg_id)
                );
                CREATE INDEX IF NOT EXISTS idx_segments_meeting ON segments(meeting_id);
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    meeting_id TEXT,
                    status TEXT NOT NULL,
                    progress REAL NOT NULL DEFAULT 0,
                    stage TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL DEFAULT '',
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    params TEXT NOT NULL DEFAULT '{}',
                    result TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_jobs_meeting ON jobs(meeting_id);
                """
            )
            job_cols = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
            if "detail" not in job_cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN detail TEXT NOT NULL DEFAULT '{}'")
            if version < DB_VERSION:
                conn.execute(f"PRAGMA user_version={DB_VERSION}")

    # ------------------------------------------------------------- folders
    def meeting_dir(self, meeting_id: str) -> Path:
        if not _ID_RE.match(meeting_id or ""):
            raise MeetingNotFound(meeting_id)
        return self.paths.meetings_dir / meeting_id

    def artifact(self, meeting_id: str, name: str) -> Path:
        """Path of a known artifact inside the meeting folder (no traversal possible)."""
        if name not in ARTIFACTS and not re.match(r"^(export|brief|answer)[A-Za-z0-9._-]*$", name):
            raise ValueError(f"unknown artifact {name!r}")
        return self.meeting_dir(meeting_id) / name

    def exists(self, meeting_id: str) -> bool:
        try:
            return (self.meeting_dir(meeting_id) / "meta.json").exists() or (
                self.meeting_dir(meeting_id) / "transcript.json"
            ).exists()
        except MeetingNotFound:
            return False

    def require(self, meeting_id: str) -> Path:
        if not self.exists(meeting_id):
            raise MeetingNotFound(meeting_id)
        return self.meeting_dir(meeting_id)

    def new_meeting_id(self, title: str) -> str:
        base = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{slugify(title)}"
        candidate, n = base, 2
        while self.meeting_dir(candidate).exists():
            candidate = f"{base}-{n}"
            n += 1
        return candidate

    def create_meeting(
        self,
        title: str,
        *,
        started_at: str | None = None,
        language: str = "auto",
        output_language: str | None = None,
        glossary: str | None = None,
        agenda: str | None = None,
        source: str | None = None,
        meeting_id: str | None = None,
        is_test: bool | None = None,
    ) -> str:
        title = (title or "").strip() or t("default.meeting_title")
        mid = meeting_id or self.new_meeting_id(title)
        folder = self.meeting_dir(mid)
        folder.mkdir(parents=True, exist_ok=False)
        meta = {
            "schema_version": 2,
            "meeting_id": mid,
            "title": title,
            "language": language,
            "output_language": output_language or self.settings.app.output_language,
            "started_at": started_at or now_iso(),
            "created_at": now_iso(),
            "duration_s": None,
            "participants": [],
            "glossary": glossary or None,
            "agenda": agenda or None,
            "source": source,
            "is_test": looks_like_test(mid, title) if is_test is None else bool(is_test),
            "status": "created",
            "warnings": [],
            "models": {},
            "files": {},
        }
        write_json(folder / "meta.json", meta)
        self.index_meeting(mid)
        return mid

    # ----------------------------------------------------------- artifacts
    def load_meta(self, meeting_id: str) -> dict:
        folder = self.require(meeting_id)
        meta = read_json(folder / "meta.json", default=None) or {}
        meta.setdefault("meeting_id", meeting_id)
        meta.setdefault("title", meeting_id)
        meta.setdefault("participants", [])
        meta.setdefault("warnings", [])
        meta.setdefault("models", {})
        if "is_test" not in meta:
            meta["is_test"] = looks_like_test(meeting_id, meta.get("title", ""))
        # Older versions stored absolute paths (brief_path); never trust them.
        meta.pop("brief_path", None)
        return meta

    def save_meta(self, meeting_id: str, meta: dict) -> None:
        meta = {k: v for k, v in meta.items() if k != "brief_path"}
        meta["updated_at"] = now_iso()
        self.keep_original(meeting_id, "meta.json")
        write_json(self.meeting_dir(meeting_id) / "meta.json", meta)
        self.index_meeting(meeting_id)

    def update_meta(self, meeting_id: str, **changes: Any) -> dict:
        with self._lock:
            meta = self.load_meta(meeting_id)
            meta.update(changes)
            self.save_meta(meeting_id, meta)
            return meta

    def load_transcript(self, meeting_id: str) -> dict | None:
        return read_json(self.require(meeting_id) / "transcript.json")

    def save_transcript(self, meeting_id: str, transcript: dict) -> None:
        errors = validation_errors("transcript", transcript)
        if errors:
            raise ValueError("invalid transcript: " + "; ".join(errors[:3]))
        self.keep_original(meeting_id, "transcript.json")
        write_json(self.meeting_dir(meeting_id) / "transcript.json", transcript)
        self.index_meeting(meeting_id)

    # ----------------------------------------------------- legacy safety
    LEGACY_BACKUP = "v1"

    def is_legacy_folder(self, meeting_id: str) -> bool:
        """True for a meeting created by Katib v1 (its files predate schema_version 2)."""
        folder = self.meeting_dir(meeting_id)
        if (folder / self.LEGACY_BACKUP).exists():
            return True
        for name in ("minutes.json", "transcript.json", "notes.json"):
            data = read_json(folder / name) if (folder / name).exists() else None
            if isinstance(data, dict):
                return data.get("schema_version") != 2
        return False

    def keep_original(self, meeting_id: str, name: str) -> None:
        """Before Katib 2 rewrites a file of a v1 meeting, copy the original to ``v1/<name>``
        once. Nothing written by the previous version is ever lost."""
        folder = self.meeting_dir(meeting_id)
        src = folder / name
        dst = folder / self.LEGACY_BACKUP / name
        if not src.exists() or dst.exists():
            return
        if name == "meta.json":
            meta = read_json(src) or {}
            if meta.get("schema_version") == 2:
                return
        elif not self.is_legacy_folder(meeting_id):
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    def load_notes(self, meeting_id: str) -> dict | None:
        return read_json(self.require(meeting_id) / "notes.json")

    def save_notes(self, meeting_id: str, notes: dict) -> None:
        self.keep_original(meeting_id, "notes.json")
        write_json(self.meeting_dir(meeting_id) / "notes.json", notes)

    def load_minutes(self, meeting_id: str) -> dict | None:
        """Minutes in the v2 shape. Minutes written by Katib v1 are converted for display
        and flagged ``legacy`` (their owners and timestamps were never verified)."""
        raw = read_json(self.require(meeting_id) / "minutes.json")
        if raw is None:
            return None
        if raw.get("schema_version") == 2:
            return raw
        transcript = self.load_transcript(meeting_id) or {"segments": []}
        return normalize_legacy_minutes(raw, transcript)

    def save_minutes(self, meeting_id: str, minutes: dict, markdown: str) -> None:
        folder = self.meeting_dir(meeting_id)
        self.keep_original(meeting_id, "minutes.md")
        self.keep_original(meeting_id, "minutes.json")
        write_json(folder / "minutes.json", minutes)
        write_text(folder / "minutes.md", markdown)
        self.index_meeting(meeting_id)

    def load_brief_text(self, meeting_id: str) -> str | None:
        path = self.require(meeting_id) / "brief.txt"
        return path.read_text(encoding="utf-8") if path.exists() else None

    def save_brief_text(self, meeting_id: str, text: str) -> None:
        self.keep_original(meeting_id, "brief.txt")
        write_text(self.meeting_dir(meeting_id) / "brief.txt", text.strip() + "\n")
        self.index_meeting(meeting_id)

    # ------------------------------------------------------------- editing
    def rename_meeting(self, meeting_id: str, title: str) -> dict:
        title = title.strip()
        if not title:
            raise ValueError("title must not be empty")
        meta = self.update_meta(meeting_id, title=title)
        minutes_path = self.meeting_dir(meeting_id) / "minutes.json"
        raw = read_json(minutes_path)
        if raw and raw.get("schema_version") == 2:
            raw["title"] = title
            from .render import render_minutes_markdown

            self.save_minutes(meeting_id, raw, render_minutes_markdown(raw))
        return meta

    def rename_speakers(self, meeting_id: str, mapping: dict[str, str]) -> dict:
        """Rename speaker labels everywhere (transcript, participants, notes, minutes).
        ``mapping`` maps the current label (e.g. "Pers A") to the new name."""
        mapping = {k.strip(): v.strip() for k, v in mapping.items() if k and v and k.strip() != v.strip()}
        if not mapping:
            return self.load_meta(meeting_id)
        with self._lock:
            transcript = self.load_transcript(meeting_id)
            if transcript:
                for seg in transcript.get("segments", []):
                    if seg.get("speaker") in mapping:
                        seg["speaker"] = mapping[seg["speaker"]]
                self.save_transcript(meeting_id, transcript)
            meta = self.load_meta(meeting_id)
            for p in meta.get("participants", []):
                if p.get("name") in mapping:
                    p["name"] = mapping[p["name"]]
            self.save_meta(meeting_id, meta)

            def rename_items(doc: dict, keys: tuple[str, ...]) -> None:
                for key in keys:
                    for item in doc.get(key, []) or []:
                        for field in ("owner", "requested_by", "recipient"):
                            if item.get(field) in mapping:
                                item[field] = mapping[item[field]]
                        ev = item.get("evidence") or {}
                        if ev.get("speaker") in mapping:
                            ev["speaker"] = mapping[ev["speaker"]]
                        item["mentioned"] = [mapping.get(m, m) for m in item.get("mentioned", []) or []]

            notes = read_json(self.meeting_dir(meeting_id) / "notes.json")
            if notes and notes.get("schema_version") == 2:
                rename_items(notes, ("decisions", "actions", "questions"))
                self.save_notes(meeting_id, notes)
            raw = read_json(self.meeting_dir(meeting_id) / "minutes.json")
            if raw and raw.get("schema_version") == 2:
                rename_items(raw, ("decisions", "action_items", "open_questions"))
                for p in raw.get("participants", []):
                    if p.get("name") in mapping:
                        p["name"] = mapping[p["name"]]
                from .render import render_minutes_markdown

                self.save_minutes(meeting_id, raw, render_minutes_markdown(raw))
            return meta

    def delete_meeting(self, meeting_id: str) -> Path:
        """Move the folder to data/trash (recoverable) and drop it from the index."""
        folder = self.require(meeting_id)
        self.paths.trash_dir.mkdir(parents=True, exist_ok=True)
        target = self.paths.trash_dir / f"{meeting_id}--{datetime.now().strftime('%Y%m%d%H%M%S')}"
        shutil.move(str(folder), str(target))
        with self._lock, self.db() as conn:
            conn.execute("DELETE FROM segments WHERE meeting_id=?", (meeting_id,))
            conn.execute("DELETE FROM meetings WHERE id=?", (meeting_id,))
        return target

    # --------------------------------------------------------------- index
    def index_meeting(self, meeting_id: str) -> None:
        folder = self.meeting_dir(meeting_id)
        if not folder.exists():
            return
        meta = read_json(folder / "meta.json", default={}) or {}
        transcript = read_json(folder / "transcript.json")
        minutes_raw = read_json(folder / "minutes.json")
        title = meta.get("title") or meeting_id
        segments = (transcript or {}).get("segments", [])
        speakers = sorted({s.get("speaker") for s in segments if s.get("speaker")})
        langs = (transcript or {}).get("languages") or {}
        if not langs and transcript and transcript.get("language"):
            langs = {transcript["language"]: 1.0}
        n_dec = n_act = n_q = 0
        method = None
        legacy = 0
        if minutes_raw:
            n_dec = len(minutes_raw.get("decisions") or [])
            n_act = len(minutes_raw.get("action_items") or [])
            n_q = len(minutes_raw.get("open_questions") or [])
            method = minutes_raw.get("method")
            legacy = 0 if minutes_raw.get("schema_version") == 2 else 1
        status = meta.get("status")
        if not status or status == "created":
            status = "ready" if minutes_raw else ("transcribed" if transcript else (status or "created"))
        duration = meta.get("duration_s") or (transcript or {}).get("duration_s")
        is_test = meta.get("is_test")
        if is_test is None:
            is_test = looks_like_test(meeting_id, title)
        row = {
            "id": meeting_id,
            "title": title,
            "started_at": meta.get("started_at") or (transcript or {}).get("started_at"),
            "duration_s": duration,
            "language": (transcript or {}).get("language") or meta.get("language"),
            "created_at": meta.get("created_at") or meta.get("started_at") or now_iso(),
            "dir": meeting_id,
            "brief_text": (folder / "brief.txt").read_text(encoding="utf-8") if (folder / "brief.txt").exists() else None,
            "updated_at": now_iso(),
            "status": status,
            "is_test": int(bool(is_test)),
            "output_language": meta.get("output_language"),
            "languages": json.dumps(langs),
            "speakers": json.dumps(speakers, ensure_ascii=False),
            "n_decisions": n_dec,
            "n_actions": n_act,
            "n_questions": n_q,
            "has_audio": int((folder / "audio.wav").exists()),
            "has_minutes": int(minutes_raw is not None),
            "has_brief": int((folder / "brief.wav").exists()),
            "legacy": legacy,
            "method": method,
            "folder_mtime": _folder_mtime(folder),
        }
        cols = ", ".join(row)
        placeholders = ", ".join("?" for _ in row)
        updates = ", ".join(f"{k}=excluded.{k}" for k in row if k != "id")
        with self._lock, self.db() as conn:
            conn.execute(
                f"INSERT INTO meetings ({cols}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {updates}",
                tuple(row.values()),
            )
            conn.execute("DELETE FROM segments WHERE meeting_id=?", (meeting_id,))
            conn.executemany(
                "INSERT INTO segments (meeting_id, seg_id, t_start, t_end, speaker, lang, text) VALUES (?,?,?,?,?,?,?)",
                [
                    (meeting_id, int(s["id"]), float(s.get("t_start", s.get("start")) or 0.0), float(s.get("t_end", s.get("end")) or 0.0), s.get("speaker"), s.get("lang"), s.get("text", ""))
                    for s in segments
                    if isinstance(s, dict) and "id" in s
                ],
            )

    def sync_from_disk(self) -> dict[str, int]:
        """Index every meeting folder; drop index rows whose folder disappeared."""
        added = updated = removed = 0
        folders = {p.name: p for p in self.paths.meetings_dir.iterdir() if p.is_dir() and _ID_RE.match(p.name)} if self.paths.meetings_dir.exists() else {}
        with self.db() as conn:
            known = {r["id"]: r["folder_mtime"] for r in conn.execute("SELECT id, folder_mtime FROM meetings")}
        for mid, folder in sorted(folders.items()):
            if not ((folder / "meta.json").exists() or (folder / "transcript.json").exists()):
                continue
            mtime = _folder_mtime(folder)
            if mid not in known:
                self.index_meeting(mid)
                added += 1
            elif known[mid] is None or abs((known[mid] or 0) - mtime) > 1e-6:
                self.index_meeting(mid)
                updated += 1
        stale = set(known) - set(folders)
        if stale:
            with self._lock, self.db() as conn:
                for mid in stale:
                    conn.execute("DELETE FROM segments WHERE meeting_id=?", (mid,))
                    conn.execute("DELETE FROM meetings WHERE id=?", (mid,))
                    removed += 1
        return {"added": added, "updated": updated, "removed": removed, "total": len(folders)}

    def list_meetings(self, *, include_tests: bool = True, query: str | None = None, limit: int = 500) -> list[dict]:
        sql = "SELECT * FROM meetings"
        args: list[Any] = []
        clauses = []
        if not include_tests:
            clauses.append("COALESCE(is_test,0)=0")
        if query:
            clauses.append("(title LIKE ? OR id IN (SELECT meeting_id FROM segments WHERE text LIKE ?))")
            args += [f"%{query}%", f"%{query}%"]
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY COALESCE(started_at, created_at) DESC LIMIT ?"
        args.append(limit)
        with self.db() as conn:
            return [_row_to_summary(r) for r in conn.execute(sql, args)]

    def get_summary(self, meeting_id: str) -> dict:
        with self.db() as conn:
            row = conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
        if row is None:
            self.require(meeting_id)
            self.index_meeting(meeting_id)
            with self.db() as conn:
                row = conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
        return _row_to_summary(row)

    def all_segments(self, meeting_ids: list[str] | None = None) -> list[dict]:
        sql = "SELECT s.*, m.title FROM segments s JOIN meetings m ON m.id = s.meeting_id"
        args: list[Any] = []
        if meeting_ids:
            sql += f" WHERE s.meeting_id IN ({','.join('?' for _ in meeting_ids)})"
            args = list(meeting_ids)
        with self.db() as conn:
            return [dict(r) for r in conn.execute(sql, args)]

    # ---------------------------------------------------------------- jobs
    def create_job(self, kind: str, meeting_id: str | None, params: dict | None = None) -> Job:
        job_id = uuid.uuid4().hex[:12]
        now = now_iso()
        with self._lock, self.db() as conn:
            conn.execute(
                "INSERT INTO jobs (id, kind, meeting_id, status, progress, stage, message, created_at, updated_at, params) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (job_id, kind, meeting_id, "queued", 0.0, "queued", "", now, now, json.dumps(params or {}, ensure_ascii=False)),
            )
        return self.get_job(job_id)

    def update_job(self, job_id: str, **fields: Any) -> None:
        allowed = {"status", "progress", "stage", "message", "error", "result", "meeting_id", "detail"}
        sets, args = [], []
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError(key)
            if key in ("result", "detail"):
                value = json.dumps(value, ensure_ascii=False)
            sets.append(f"{key}=?")
            args.append(value)
        sets.append("updated_at=?")
        args.append(now_iso())
        args.append(job_id)
        with self._lock, self.db() as conn:
            conn.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id=?", args)

    def get_job(self, job_id: str) -> Job:
        with self.db() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise KeyError(job_id)
        return _row_to_job(row)

    def list_jobs(self, meeting_id: str | None = None, active_only: bool = False, limit: int = 50) -> list[Job]:
        sql = "SELECT * FROM jobs"
        clauses, args = [], []
        if meeting_id:
            clauses.append("meeting_id=?")
            args.append(meeting_id)
        if active_only:
            clauses.append("status IN ('queued','running')")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        with self.db() as conn:
            return [_row_to_job(r) for r in conn.execute(sql, args)]

    def mark_interrupted_jobs(self) -> int:
        with self._lock, self.db() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status='error', error='err.interrupted', updated_at=? WHERE status IN ('queued','running')",
                (now_iso(),),
            )
            return cur.rowcount


def _folder_mtime(folder: Path) -> float:
    try:
        return max((p.stat().st_mtime for p in folder.iterdir() if p.is_file()), default=folder.stat().st_mtime)
    except FileNotFoundError:
        return 0.0


def _row_to_summary(row: sqlite3.Row) -> dict:
    d = dict(row)
    for key in ("transcript_json", "minutes_json", "folder_mtime"):
        d.pop(key, None)
    d["languages"] = json.loads(d.get("languages") or "{}")
    d["speakers"] = json.loads(d.get("speakers") or "[]")
    for key in ("is_test", "has_audio", "has_minutes", "has_brief", "legacy"):
        d[key] = bool(d.get(key))
    return d


def _row_to_job(row: sqlite3.Row) -> Job:
    d = dict(row)
    return Job(
        id=d["id"],
        kind=d["kind"],
        meeting_id=d["meeting_id"],
        status=d["status"],
        progress=float(d["progress"] or 0),
        stage=d["stage"] or "",
        message=d["message"] or "",
        error=d["error"],
        created_at=d["created_at"],
        updated_at=d["updated_at"],
        params=json.loads(d["params"] or "{}"),
        result=json.loads(d["result"] or "{}"),
        detail=json.loads(d.get("detail") or "{}"),
    )


# ---------------------------------------------------------------- legacy
def _segment_ids_for_span(segments: list[dict], t_start: float | None, t_end: float | None) -> list[int]:
    if not segments or t_start is None:
        return [0] if segments else [0]
    t_end = t_end if t_end is not None else t_start
    ids = [s["id"] for s in segments if s["t_end"] > t_start + 0.01 and s["t_start"] < t_end - 0.01]
    if not ids:
        best = min(segments, key=lambda s: abs(s["t_start"] - t_start))
        ids = [best["id"]]
    return ids


def normalize_legacy_minutes(raw: dict, transcript: dict) -> dict:
    """Convert Katib v1 minutes to the v2 shape for display. Nothing is re-verified:
    every item is flagged ``legacy_unverified`` so the UI can offer regeneration."""
    segments = transcript.get("segments", [])

    def evidence(ev: dict | None) -> dict:
        ev = ev or {}
        t0 = float(ev.get("t_start") or 0.0)
        t1 = float(ev.get("t_end") or t0)
        return {
            "quote": ev.get("quote") or "",
            "segment_ids": _segment_ids_for_span(segments, t0, t1),
            "t_start": t0,
            "t_end": t1,
            "speaker": None,
        }

    decisions = [
        {"id": f"D{i}", "text": d.get("text", ""), "evidence": evidence(d.get("evidence")), "confidence": d.get("confidence", "medium"), "flags": ["legacy_unverified"], "source": "llm"}
        for i, d in enumerate(raw.get("decisions") or [], 1)
    ]
    actions = [
        {
            "id": f"A{i}",
            "text": a.get("task") or a.get("text") or "",
            "evidence": evidence(a.get("evidence")),
            "confidence": a.get("confidence", "medium"),
            "flags": ["legacy_unverified"],
            "source": "llm",
            "owner": a.get("owner"),
            "owner_basis": "none",
            "requested_by": None,
            "recipient": None,
            "mentioned": [],
            "due": a.get("due") if isinstance(a.get("due"), str) and re.match(r"^\d{4}-\d{2}-\d{2}$", a.get("due") or "") else None,
            "due_text": None,
            "status": "open",
        }
        for i, a in enumerate(raw.get("action_items") or [], 1)
    ]
    questions = [
        {"id": f"Q{i}", "text": q.get("text", ""), "evidence": evidence(q.get("evidence")), "confidence": "medium", "flags": ["legacy_unverified"], "source": "llm"}
        for i, q in enumerate(raw.get("open_questions") or [], 1)
    ]
    topics = [
        {"title": t.get("title", ""), "summary": t.get("summary", ""), "t_start": float(t.get("t_start") or 0), "t_end": float(t.get("t_end") or 0), "segment_ids": []}
        for t in raw.get("topics") or []
    ]
    return {
        "schema_version": 2,
        "meeting_id": raw.get("meeting_id", ""),
        "title": raw.get("title", ""),
        "started_at": raw.get("started_at"),
        "duration_s": raw.get("duration_s"),
        "spoken_languages": [raw.get("language")] if raw.get("language") else [],
        "output_language": "en",
        "participants": raw.get("participants") or [],
        "agenda": None,
        "summary": raw.get("summary", ""),
        "topics": topics,
        "decisions": decisions,
        "action_items": actions,
        "open_questions": questions,
        "status": "draft",
        "method": "llm",
        "warnings": ["warn.legacy_minutes"],
        "legacy": True,
        "edited": False,
    }


_storage: Storage | None = None
_storage_lock = threading.Lock()


def get_storage() -> Storage:
    global _storage
    with _storage_lock:
        if _storage is None or _storage.settings is not get_settings():
            _storage = Storage(get_settings())
        return _storage


def reset_storage() -> None:
    global _storage
    with _storage_lock:
        _storage = None


__all__ = ["Storage", "Job", "MeetingNotFound", "get_storage", "reset_storage", "normalize_legacy_minutes", "looks_like_test", "log"]
