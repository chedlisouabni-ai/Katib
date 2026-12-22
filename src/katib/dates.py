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
_TODAY = {"today", "tonight", "aujourdhui", "lyoum", "elyoum"}
_AFTER_TOMORROW = {"apres", "ba3d"}  # "après-demain", "ba3d ghodwa"
_NEXT = {"next", "prochain", "prochaine", "jey", "eljey"}
_VAGUE = {"soon", "later", "bientot", "asap", "plustard"}
_PAST = {"last", "dernier", "derniere", "passe", "passee", "previous", "precedent"}  # "last Friday" is not a deadline
_UNITS = {"day": 1, "days": 1, "jour": 1, "jours": 1, "week": 7, "weeks": 7, "semaine": 7, "semaines": 7}
_DEADLINE_WORDS = {"by", "before", "until", "avant", "pour", "dici", "jusquau", "due", "9bal", "qbal"}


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


def _next_day_of_month(ref: date, day: int) -> date | None:
    """"before the 15th" said on the 20th means the 15th of next month."""
    year, month = ref.year, ref.month
    for _ in range(3):
        try:
            candidate = date(year, month, day)
        except ValueError:
            candidate = None
        if candidate and candidate >= ref:
            return candidate
        month, year = (1, year + 1) if month == 12 else (month + 1, year)
    return None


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
        if w in _TODAY:
            return Due(ref.isoformat() if ref else None, span(i, i))
        # "ce soir", "ce matin", "this afternoon"
        if (w in ("soir", "matin") and i >= 1 and words[i - 1] == "ce") or (w in ("morning", "afternoon", "evening") and i >= 1 and words[i - 1] == "this"):
            return Due(ref.isoformat() if ref else None, span(i - 1, i))
        if w == "midi" and i >= 2 and words[i - 1] == "apres" and words[i - 2] in ("cet", "cette"):
            return Due(ref.isoformat() if ref else None, span(i - 2, i))
        # "in three days", "dans deux semaines", "d'ici 10 jours" (not "for three days")
        if w in _UNITS and i >= 2 and words[i - 1].isdigit() and words[i - 2] in ("in", "within", "dans", "dici", "sous"):
            n = int(words[i - 1])
            exact = w.startswith(("day", "jour")) or n <= 4
            return Due((ref + timedelta(days=n * _UNITS[w])).isoformat() if ref and exact and n <= 366 else None, span(i - 2, i))
        # a day of the month alone: "before the 15th", "avant le 15"
        if w.isdigit() and 1 <= int(w) <= 31 and i >= 1:
            j = i - 1
            if words[j] in ("the", "le"):
                j -= 1
                nxt = words[i + 1] if i + 1 < len(words) else ""
                between = text[toks[i].end : toks[i + 1].start] if nxt else "."
                ends = not nxt or any(c in between for c in ".,;:!?") or nxt in ("and", "et", "to", "pour", "at", "a")
                if j >= 0 and words[j] in _DEADLINE_WORDS and ends:
                    d = _next_day_of_month(ref, int(w)) if ref else None
                    return Due(d.isoformat() if d else None, span(j + 1, i))
        if w in _WEEKDAYS:
            if (i >= 1 and words[i - 1] in _PAST) or (i + 1 < len(words) and words[i + 1] in _PAST):
                continue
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
