"""Glossary: names and terms the meeting uses, and how to translate some of them.

One entry per line (or separated by ``;`` / ``,`` in a meeting's own glossary field)::

    Nour                 a name: helps Whisper, and "Nur" in the transcript becomes "Nour"
    Amina
    cap = plafonner      a translation the minutes must use

The global glossary lives in ``data/glossary.txt`` (edited from the settings page); a
meeting can add its own entries. Name corrections are controlled: only capitalised
words that are very close to a known name are changed, the original text is kept in
``text_raw`` and every change is listed in ``corrections``.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

FILE_NAME = "glossary.txt"
NAME_SIMILARITY = 0.85


@dataclass(frozen=True)
class Entry:
    term: str
    translation: str | None = None

    @property
    def is_name(self) -> bool:
        return self.translation is None and self.term[:1].isupper() and " " not in self.term.strip()


def parse(text: str | None) -> list[Entry]:
    out: list[Entry] = []
    seen: set[str] = set()
    for raw in re.split(r"[\n;,]", text or ""):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        term, _, translation = (x.strip() for x in line.partition("="))
        if not term or term.lower() in seen:
            continue
        seen.add(term.lower())
        out.append(Entry(term, translation or None))
    return out


def path(data_dir: Path) -> Path:
    return Path(data_dir) / FILE_NAME


def load_global(data_dir: Path) -> str:
    p = path(data_dir)
    return p.read_text(encoding="utf-8-sig") if p.exists() else ""


def save_global(data_dir: Path, text: str) -> list[Entry]:
    """Save the user's text as written (comments and order kept); returns its entries.
    The previous version is kept next to it as glossary.txt.bak."""
    entries = parse(text)
    p = path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        p.with_suffix(".txt.bak").write_bytes(p.read_bytes())
    body = "\n".join(line.rstrip() for line in (text or "").replace("\r\n", "\n").split("\n")).strip()
    p.write_text(body + ("\n" if body else ""), encoding="utf-8")
    return entries


def merged(data_dir: Path, meeting_glossary: str | None) -> list[Entry]:
    """Global entries, then the meeting's own (a meeting entry wins on the same term)."""
    own = parse(meeting_glossary)
    terms = {e.term.lower() for e in own}
    return [e for e in parse(load_global(data_dir)) if e.term.lower() not in terms] + own


def whisper_prompt(entries: list[Entry], limit: int = 220) -> str | None:
    """Spellings for Whisper's initial prompt (names and source terms)."""
    words = ", ".join(e.term for e in entries)
    return words[:limit] or None


def prompt_block(entries: list[Entry]) -> str:
    if not entries:
        return "(none)"
    return "; ".join(f"{e.term} = {e.translation}" if e.translation else e.term for e in entries)


def names(entries: list[Entry]) -> set[str]:
    return {e.term for e in entries if e.is_name}


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))


def correct_names(text: str, entries: list[Entry]) -> tuple[str, list[dict]]:
    """Replace capitalised words that are near-misses of a known name ("Nur" -> "Nour").
    Returns (text, corrections). Exact names, short words and common words are left alone."""
    known = sorted(names(entries))
    if not known or not text:
        return text, []
    corrections: list[dict] = []

    def fix(m: re.Match) -> str:
        word = m.group(0)
        if len(word) < 3 or any(word == k for k in known):
            return word
        fw = _fold(word)
        best, score = None, 0.0
        for k in known:
            r = SequenceMatcher(None, fw, _fold(k)).ratio()
            if r > score:
                best, score = k, r
        if best and score >= NAME_SIMILARITY and abs(len(best) - len(word)) <= 2 and fw[:1] == _fold(best)[:1]:
            corrections.append({"from": word, "to": best, "score": round(score, 2)})
            return best
        return word

    fixed = re.sub(r"\b[A-ZÀ-ÖØ-Þ][\w'-]*", fix, text)
    return fixed, corrections


__all__ = ["Entry", "correct_names", "load_global", "merged", "names", "parse", "prompt_block", "save_global", "whisper_prompt"]
