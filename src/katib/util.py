"""Small shared helpers: atomic JSON files, timestamps, slugs, logging, and the few
differences between Windows and Linux (commands shown to the user, console encoding)."""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import tempfile
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("katib")

IS_WINDOWS = sys.platform == "win32"


def script_cmd(name: str) -> str:
    """How to run one of the setup scripts on this system (bootstrap, start_ollama, build_web)."""
    if IS_WINDOWS:
        return f"powershell -ExecutionPolicy Bypass -File scripts\\{name}.ps1"
    return f"bash scripts/{name}.sh"


def venv_cmd(command: str) -> str:
    """A command run from the project's .venv, e.g. venv_cmd("python scripts/download_whisper.py")."""
    exe, _, rest = command.partition(" ")
    if IS_WINDOWS:
        return f".venv\\Scripts\\{exe} {rest.replace('/', chr(92))}".strip()
    return f".venv/bin/{exe} {rest}".strip()


def utf8_console() -> None:
    """Never crash on accents, Arabic or ✓ when the Windows console (or a redirected output)
    uses a legacy code page: switch stdout/stderr to UTF-8 and replace what cannot be shown."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            if IS_WINDOWS:
                reconfigure(encoding="utf-8", errors="replace")
            else:
                reconfigure(errors="replace")
        except Exception:  # noqa: BLE001 - a wrapped or closed stream keeps its settings
            pass


def replace_file(src: str | os.PathLike, dst: str | os.PathLike, attempts: int = 20) -> None:
    """os.replace, retried briefly on Windows where an antivirus, the search indexer or a reader
    can hold the target open for a moment (PermissionError). Linux never needs the retry."""
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.05 * (i + 1))


def rename_folder(source: Path, target: Path, attempts: int = 12) -> None:
    """Rename a folder, waiting a moment on Windows while the player or an antivirus still
    holds one of its files."""
    for i in range(attempts):
        try:
            os.rename(source, target)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.05 * (i + 1))


class FileLock:
    """Exclusive lock on a file, released by the system when the process ends, however it ends
    (no stale lock after a crash)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._fh = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = self.path.open("a+b")
        try:
            if IS_WINDOWS:
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None


def log_to_file(folder: Path) -> Path:
    """Also write the log to ``data/logs/katib.log`` (1 MB, 3 older files kept), so that a
    problem can be looked at after the window was closed. No meeting content is logged."""
    from logging.handlers import RotatingFileHandler

    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "katib.log"
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8", delay=True)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    return path


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpcore", "faster_whisper", "phonemizer", "urllib3", "fontTools"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def fmt_ts(seconds: float | None) -> str:
    """Format seconds as mm:ss (or h:mm:ss past one hour)."""
    if seconds is None:
        return "--:--"
    # Floor, like a media player: [00:25] seeks to just before words spoken at 25.7 s.
    total = max(0, int(float(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_duration(seconds: float | None, lang: str = "fr") -> str:
    if not seconds:
        return "0 s"
    total = int(round(seconds))
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h} h {m:02d} min"
    if m:
        return f"{m} min {s:02d} s" if lang == "fr" else f"{m} min {s} sec"
    return f"{s} s" if lang == "fr" else f"{s} sec"


def slugify(text: str, max_len: int = 48) -> str:
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", norm).strip("-").lower()
    return (slug[:max_len].rstrip("-")) or "meeting"


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except json.JSONDecodeError as exc:
        log.warning("corrupt JSON in %s: %s", path, exc)
        return default


def write_json(path: Path, data: Any) -> None:
    """Write JSON atomically (temp file + rename) so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        replace_file(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        replace_file(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
