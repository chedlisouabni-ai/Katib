"""One catalog of user-visible texts for the web UI and the command line.

The catalogs are ``src/katib/locales/<lang>.json`` (flat keys such as
``stage.transcription``). The React app imports the same files, so a text exists in one
place. English is the default UI language and the fallback for a missing key; the UI
language is independent of the language of the minutes.

``t("stage.transcription", "fr")`` → "Transcription". Parameters use ``{name}``.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path

LOCALES_DIR = Path(__file__).resolve().parent / "locales"
UI_LANGUAGES = ("en", "fr")
DEFAULT = "en"


@lru_cache(maxsize=8)
def catalog(lang: str) -> dict[str, str]:
    path = LOCALES_DIR / f"{lang}.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


_configured: str | None = None
_forced: str | None = None


def set_ui_language(lang: str | None, *, force: bool = False) -> None:
    """UI language of this process: [app] ui_language, or --lang (force=True, wins over the environment)."""
    global _configured, _forced
    if force:
        _forced = lang
    else:
        _configured = lang


def ui_language(explicit: str | None = None) -> str:
    """Language of the interface: explicit value, --lang, KATIB_UI_LANGUAGE, [app] ui_language, English."""
    for cand in (explicit, _forced, os.environ.get("KATIB_UI_LANGUAGE"), _configured):
        if cand:
            short = cand.strip().lower()[:2]
            if short in UI_LANGUAGES:
                return short
    return DEFAULT


def t(key: str, lang: str | None = None, **params: object) -> str:
    lang = ui_language(lang)
    text = catalog(lang).get(key) or catalog(DEFAULT).get(key) or key
    if params or "{{" in text:
        values = {k: render(v, lang) if isinstance(v, str) else v for k, v in params.items()}
        try:
            return text.format(**values)
        except (KeyError, IndexError, ValueError):
            return text
    return text


# ---------------------------------------------------------------- stored messages
# Warnings and job errors are saved in meeting files and in the database, then shown
# later in whatever language the reader chose. They are stored as a catalog key plus
# JSON parameters ("warn.chunk_failed {"n": 2, "error": "timeout"}") and turned into
# text when displayed. Free text (older meetings, third-party errors) is shown as is.
_CODED = re.compile(r"^((?:warn|err|info)\.[a-z0-9_.]+)(?: (\{.*\}))?$", re.S)


def encode(key: str, **params: object) -> str:
    """Language-neutral form of a message, to store and translate when shown."""
    clean = {k: (v if isinstance(v, (int, float)) else str(v)) for k, v in params.items()}
    return f"{key} {json.dumps(clean, ensure_ascii=False)}" if clean else key


def decode(text: str) -> tuple[str, dict] | None:
    m = _CODED.match(text or "")
    if not m or m.group(1) not in catalog(DEFAULT):
        return None
    try:
        params = json.loads(m.group(2)) if m.group(2) else {}
    except ValueError:
        return None
    return (m.group(1), params) if isinstance(params, dict) else None


def render(text: str, lang: str | None = None) -> str:
    """Text of a stored message in the reader's language (free text is returned unchanged)."""
    coded = decode(text) if isinstance(text, str) else None
    if coded is None:
        return text
    key, params = coded
    return t(key, lang, **params)


def render_all(texts: list | None, lang: str | None = None) -> list[str]:
    return [render(x, lang) for x in (texts or [])]


class LocalizedError(RuntimeError):
    """An error whose message exists in every UI language.

    ``str(exc)`` is the English text (logs, tracebacks); ``exc.code`` is the stored form
    and ``exc.localized(lang)`` the text for the reader. Passing free text instead of a
    catalog key keeps the old behaviour (message shown as is).
    """

    def __init__(self, key: str, **params: object):
        coded = None if params else decode(key)  # a stored message ("err.x {...}") is accepted too
        if coded:
            key, params = coded
        self.key = key if key in catalog(DEFAULT) else None
        self.params = params
        super().__init__(t(key, DEFAULT, **params) if self.key else key)

    @property
    def code(self) -> str:
        return encode(self.key, **self.params) if self.key else str(self)

    def localized(self, lang: str | None = None) -> str:
        return t(self.key, lang, **self.params) if self.key else str(self)


def code_of(exc: BaseException) -> str:
    """Stored form of any exception (catalog key when it has one, else its text)."""
    if isinstance(exc, LocalizedError):
        return exc.code
    return (str(exc).strip() or type(exc).__name__)[:500]


def progress_text(code: str, lang: str | None = None) -> str:
    """Human text for a pipeline progress code ("transcription:12/79")."""
    head, _, detail = (code or "").partition(":")
    label = t(f"progress.{head}", lang)
    if label == f"progress.{head}":
        label = t(f"stage.{head}", lang)
    return f"{label} {detail}".strip() if detail else label


def accept_language(header: str | None) -> str:
    """First supported language of an HTTP Accept-Language header."""
    for part in (header or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in UI_LANGUAGES:
            return code
    return DEFAULT


__all__ = [
    "UI_LANGUAGES",
    "LocalizedError",
    "accept_language",
    "catalog",
    "code_of",
    "decode",
    "encode",
    "progress_text",
    "render",
    "render_all",
    "set_ui_language",
    "t",
    "ui_language",
]
