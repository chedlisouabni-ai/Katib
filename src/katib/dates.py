"""Deadline resolution done by code, never by the model.

Only words present in the evidence quote are resolved, relative to the meeting date:
"by November twentieth" -> 2026-11-20, "tomorrow" / "demain" / "ghodwa" -> meeting date + 1,
"next Wednesday" / "mercredi prochain" -> the next Wednesday after the meeting.
Vague expressions ("next week", "soon") keep their text but get no date.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .textnorm import MONTHS, tokens

_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    "lundi": 0, "mardi": 1, "mercredi": 2, "jeudi": 3, "vendredi": 4, "samedi": 5, "dimanche": 6,
    # Tunisian Arabic in Latin letters
    "thnin": 0, "ethnin": 0, "ithnin": 0, "tlath": 1, "thletha": 1, "erb3a": 2, "larb3a": 2, "arb3a": 2,
    "5mis": 3, "lkhmis": 3, "khmis": 3, "jem3a": 4, "jom3a": 4, "ljem3a": 4, "sebt": 5, "essebt": 5,
    "a7ad": 6, "la7ad": 6, "ahad": 6,
}
_TOMORROW = {"tomorrow", "demain", "ghodwa", "ghodoua", "ghadwa"}
_TODAY = {"today", "tonight", "aujourdhui", "lyoum", "elyoum", "ce", "soir"}
_AFTER_TOMORROW = {"apres", "ba3d"}  # "après-demain", "ba3d ghodwa"
_NEXT = {"next", "prochain", "prochaine", "jey", "eljey"}
_VAGUE = {"soon", "later", "bientot", "asap", "plustard"}


@dataclass(frozen=True)
class Due:
    date: str | None  # ISO date or None when the text is vague
    text: str  # verbatim words from the quote


def _infer_year(month: int, day: int, ref: date) -> date | None:
    for year in (ref.year, ref.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            return None
        # A deadline far in the past relative to the meeting means next year.
        if candidate >= ref - timedelta(days=31):
            return candidate
    return None


def _next_weekday(ref: date, weekday: int) -> date:
    delta = (weekday - ref.weekday()) % 7
    return ref + timedelta(days=delta or 7)


def resolve(text: str, meeting_date: date | None) -> Due | None:
    """Find the first deadline expression in ``text`` and resolve it.

    Returns None when ``text`` contains no deadline words at all."""
    if not text:
        return None
    toks = tokens(text)
    words = [t.norm for t in toks]
    ref = meeting_date

    def span(i: int, j: int) -> str:
        return text[toks[i].start : toks[j].end]

    for i, w in enumerate(words):
        # Month + day ("November 20") or day + month ("20 novembre", "the 20th of November")
        if w in MONTHS:
            month = MONTHS[w]
            if i + 1 < len(words) and words[i + 1].isdigit() and 1 <= int(words[i + 1]) <= 31:
                day = int(words[i + 1])
                d = _infer_year(month, day, ref) if ref else None
                return Due(d.isoformat() if d else None, span(i, i + 1))
            back = i - 1
            if back >= 0 and words[back] in ("of", "de"):
                back -= 1
            if back >= 0 and words[back].isdigit() and 1 <= int(words[back]) <= 31:
                day = int(words[back])
                d = _infer_year(month, day, ref) if ref else None
                return Due(d.isoformat() if d else None, span(back, i))
        if w in _AFTER_TOMORROW and i + 1 < len(words) and words[i + 1] in _TOMORROW:
            return Due((ref + timedelta(days=2)).isoformat() if ref else None, span(i, i + 1))
        if w in _TOMORROW:
            return Due((ref + timedelta(days=1)).isoformat() if ref else None, span(i, i))
        if w in ("today", "tonight", "aujourdhui", "lyoum", "elyoum"):
            return Due(ref.isoformat() if ref else None, span(i, i))
        if w in _WEEKDAYS:
            wd = _WEEKDAYS[w]
            j_end = i
            if i + 1 < len(words) and words[i + 1] in _NEXT:
                j_end = i + 1
            j_start = i - 1 if i >= 1 and words[i - 1] in _NEXT else i
            return Due(_next_weekday(ref, wd).isoformat() if ref else None, span(j_start, j_end))
        if w in _NEXT and i + 1 < len(words) and words[i + 1] in ("week", "month", "semaine", "mois"):
            return Due(None, span(i, i + 1))
        if w in _VAGUE:
            return Due(None, span(i, i))
    return None
