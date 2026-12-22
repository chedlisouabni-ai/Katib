"""Choices made in Settings and kept from one start to the next.

Stored in ``data/preferences.json`` and applied on top of ``config.toml`` and the
environment: what the user chose in the window wins. Only the keys below are accepted;
an unreadable file is ignored (the defaults apply) and never prevents Katib from starting.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import SUPPORTED_OUTPUT_LANGUAGES, SUPPORTED_SPOKEN_LANGUAGES, ConfigError, Settings
from .i18n import LocalizedError
from .util import log, read_json, write_json

FILE = "preferences.json"
# preference -> (settings section, field) ; None: used by the import form only
KEYS: dict[str, tuple[str, str] | None] = {
    "language": ("app", "language"),
    "output_language": ("app", "output_language"),
    "asr_model": ("asr", "model"),
    "diarize": ("diarize", "enabled"),
    "voice": ("tts", "voice"),
    "voice_fr": ("tts", "voice_fr"),
    "speed": ("tts", "speed"),
    "tts": ("tts", "enabled"),
    "auto_minutes": None,
}


def path(data_dir: Path) -> Path:
    return Path(data_dir) / FILE


def _valid(key: str, value: Any, settings: Settings) -> bool:
    if key == "language":
        return value in SUPPORTED_SPOKEN_LANGUAGES
    if key == "output_language":
        return value in SUPPORTED_OUTPUT_LANGUAGES
    if key in ("diarize", "auto_minutes", "tts"):
        return isinstance(value, bool)
    if key == "speed":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and 0.7 <= value <= 1.4
    if key in ("voice", "voice_fr"):
        from .tts import VOICES

        return value in {v["id"] for v in VOICES if (v["lang"] == "fr") == (key == "voice_fr")}
    if key == "asr_model":
        from . import whisper_models

        return isinstance(value, str) and whisper_models.usable(settings, value)
    return False


def load(settings: Settings) -> dict[str, Any]:
    """Saved choices that are still valid (a model removed from the disk is ignored)."""
    raw = read_json(path(settings.paths.data_dir), default={})
    if not isinstance(raw, dict):
        return {}
    good = {k: v for k, v in raw.items() if k in KEYS and _valid(k, v, settings)}
    if len(good) != len(raw):
        log.warning("preferences ignored: %s", ", ".join(sorted(set(raw) - set(good))))
    return good


def apply(settings: Settings, prefs: dict[str, Any]) -> Settings:
    sections: dict[str, dict[str, Any]] = {}
    for key, value in prefs.items():
        target = KEYS.get(key)
        if target:
            sections.setdefault(target[0], {})[target[1]] = float(value) if key == "speed" else value
    try:
        return settings.with_overrides(**sections)
    except ConfigError as exc:
        log.warning("preferences not applied: %s", exc)
        return settings


def save(settings: Settings, changes: dict[str, Any]) -> dict[str, Any]:
    """Merge ``changes`` into the saved choices. ``None`` removes a choice (back to the default)."""
    current = load(settings)
    for key, value in changes.items():
        if key not in KEYS:
            raise LocalizedError("err.preference", name=key)
        if value is None:
            current.pop(key, None)
        elif _valid(key, value, settings):
            current[key] = value
        else:
            raise LocalizedError("err.preference", name=key)
    write_json(path(settings.paths.data_dir), current)
    return current
