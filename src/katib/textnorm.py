"""Text normalisation used to compare model quotes with the transcript.

Tokens are lower-cased, accent-folded and stripped of punctuation; English and French
number words become digits ("twenty-eighth" -> "28", "three hundred" -> "300",
"vingt-deux" -> "22", "20th" -> "20"). Each token keeps the character span of the
original text so a match can be mapped back to the verbatim transcript words.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_UNITS = {
    # English
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    # French
    "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "sept": 7, "huit": 8,
    "neuf": 9, "dix": 10, "onze": 11, "douze": 12, "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16,
    "vingt": 20, "vingts": 20, "trente": 30, "quarante": 40, "cinquante": 50, "soixante": 60,
}
_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
    "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14,
    "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
    "twentieth": 20, "thirtieth": 30,
    "premier": 1, "premiere": 1, "deuxieme": 2, "troisieme": 3, "quatrieme": 4, "cinquieme": 5,
    "sixieme": 6, "septieme": 7, "huitieme": 8, "neuvieme": 9, "dixieme": 10,
}
_SCALES = {"hundred": 100, "cent": 100, "cents": 100, "thousand": 1000, "mille": 1000}
_JOINERS = {"and", "et"}
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7, "aout": 8,
    "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12,
}
# Words that are numbers only in some contexts; "second" is kept as ordinal only after a month.
_AMBIGUOUS = {"second", "one", "un", "une"}

_TOKEN_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
_DIGIT_SUFFIX_RE = re.compile(r"^(\d+)(?:st|nd|rd|th|er|e|eme|ème)$")


def fold(text: str) -> str:
    """Lower-case, strip accents and Arabic diacritics, unify apostrophes."""
    text = unicodedata.normalize("NFKD", text.replace("’", "'").replace("`", "'"))
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", text).lower()


@dataclass(frozen=True)
class Token:
    norm: str
    start: int
    end: int


def _number_value(word: str) -> tuple[str, int] | None:
    """Classify a folded word: ('unit'|'scale'|'ordinal', value) or None."""
    if word in _ORDINALS:
        return ("ordinal", _ORDINALS[word])
    if word in _SCALES:
        return ("scale", _SCALES[word])
    if word in _UNITS:
        return ("unit", _UNITS[word])
    return None


def _raw_tokens(text: str) -> list[tuple[str, int, int]]:
    out = []
    for m in _TOKEN_RE.finditer(text):
        word = fold(m.group(0)).replace("'", "")
        # split hyphen-free compound pieces already handled by the regex; keep spans
        out.append((word, m.start(), m.end()))
    return out


def tokens(text: str) -> list[Token]:
    """Normalised tokens with character spans into ``text``."""
    raw = []
    # Split hyphenated words (twenty-eighth, vingt-deux, G-Pen) into parts with sub-spans.
    for word, start, end in _raw_tokens(text.replace("-", " ")):
        if not word:
            continue
        raw.append((word, start, end))

    result: list[Token] = []
    i = 0
    while i < len(raw):
        word, start, end = raw[i]
        m = _DIGIT_SUFFIX_RE.match(word)
        if m:
            result.append(Token(m.group(1), start, end))
            i += 1
            continue
        if word.isdigit():
            result.append(Token(word, start, end))
            i += 1
            continue
        info = _number_value(word)
        after_month = i > 0 and raw[i - 1][0] in MONTHS
        if info is None or (word in _AMBIGUOUS and not after_month and not _next_is_number(raw, i)):
            result.append(Token(word, start, end))
            i += 1
            continue
        # accumulate a number phrase
        total, current, j, last_end = 0, 0, i, end
        consumed_any = False
        while j < len(raw):
            w = raw[j][0]
            inf = _number_value(w)
            if inf is None:
                if w in _JOINERS and consumed_any and j + 1 < len(raw) and _number_value(raw[j + 1][0]):
                    j += 1
                    continue
                break
            kind, val = inf
            if kind == "scale":
                current = max(current, 1) * val
                if val >= 1000:
                    total += current
                    current = 0
            elif kind == "ordinal":
                current += val
                consumed_any = True
                last_end = raw[j][2]
                j += 1
                break
            else:
                # French "quatre vingt(s)" = 80
                if w in ("vingt", "vingts") and current in (4,):
                    current = 80
                else:
                    current += val
            consumed_any = True
            last_end = raw[j][2]
            j += 1
        result.append(Token(str(total + current), start, last_end))
        i = j
    return result


def _next_is_number(raw: list[tuple[str, int, int]], i: int) -> bool:
    if i + 1 >= len(raw):
        return False
    nxt = raw[i + 1][0]
    return nxt in _SCALES or (nxt in _UNITS and raw[i][0] not in ("one", "un", "une"))


def norm_list(text: str) -> list[str]:
    return [t.norm for t in tokens(text)]


def normalized(text: str) -> str:
    return " ".join(norm_list(text))


_STOP = {
    # en
    "the", "a", "an", "and", "or", "to", "of", "in", "on", "at", "for", "by", "is", "it", "that", "this",
    "we", "i", "you", "he", "she", "they", "be", "will", "ll", "can", "with", "so", "yes", "ok", "okay",
    "do", "does", "did", "have", "has", "if", "not", "but", "me", "my", "our", "us", "your", "s", "are",
    # fr
    "le", "la", "les", "un", "une", "des", "de", "du", "et", "ou", "a", "au", "aux", "en", "pour", "par",
    "est", "il", "elle", "on", "nous", "vous", "je", "tu", "ce", "ca", "que", "qui", "pas", "ne", "se", "sur",
    "dans", "avec", "oui", "d", "l", "j", "c", "qu", "n", "m", "t",
}


def content_tokens(text: str) -> set[str]:
    return {t for t in norm_list(text) if t not in _STOP and len(t) > 1}


_DIGIT_RUN = re.compile(r"\d+")


def numbers_in(text: str) -> set[str]:
    """Numbers a text states, including digits glued to letters ("18h", "18h30", "6pm"),
    so that a time converted by a model ("at 6" -> "18h") is seen as a new number."""
    out: set[str] = set()
    for t in norm_list(text):
        if t.isdigit():
            if len(t) > 1 and not t.strip("0"):
                continue  # the "00" of "18:00"
            out.add(str(int(t)))
        elif any(c.isdigit() for c in t):
            out |= {str(int(d)) for d in _DIGIT_RUN.findall(t) if int(d) != 0}
    return out
