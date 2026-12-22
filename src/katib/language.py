"""Text-based language tagging per segment: English, French, Tunisian Arabic (Darija,
code ``aeb``) in Latin or Arabic script, and Modern Standard Arabic.

Whisper gives an audio-based guess per segment; this module checks the words actually
written, which catches Darija written in Latin letters ("bch n3awedhom") that Whisper
labels as French or English, and Darija in Arabic script that Whisper labels "ar".
"""

from __future__ import annotations

import re
from collections import Counter

from .textnorm import fold

_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
_LATIN_RE = re.compile(r"[A-Za-zÀ-ÿ]")
_WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)*", re.UNICODE)
# Arabizi: a Latin word containing 2/3/5/7/9 between letters (3andi, n3awedhom, 7aja, 9a3ed).
_ARABIZI_RE = re.compile(r"^(?=.*[a-z])(?=.*[235679])[a-z235679']{2,}$")

DARIJA_LATIN = {
    "bch", "bech", "lazem", "lezem", "yelzem", "barcha", "behi", "behy", "mrigel", "chnowa", "chniya", "chnia",
    "chnoua", "inchallah", "insha", "nchallah", "ghodwa", "ghodoua", "lyoum", "elyoum", "taw", "tawa", "mta3",
    "mte3", "maandich", "ma3andich", "andi", "3andi", "yezzi", "yezi", "khater", "5ater", "kifech", "kifeh",
    "wakteh", "3lech", "alech", "fama", "famma", "mouch", "mech", "mich", "ena", "enti", "enty", "houa",
    "hiya", "barakallah", "baraka", "yaatik", "ya3tik", "sahbi", "sa7bi", "mela", "ahla", "aslema", "nheb",
    "n7eb", "ta3", "walla", "wala", "7aja", "haja", "yesser", "yasser", "zeda", "zada", "chwaya", "chwaye",
    "kima", "kifkif", "hedha", "hedhi", "hethi", "heka", "hakka", "bel", "lel", "fel", "mel", "chkoun",
    "chkon", "win", "wa9tech", "nchouf", "nchoufou", "n3awed", "n3awedhom", "mersi", "sbe7", "sba7",
    "l5ir", "lkhir", "yaatek", "rabbi", "inshallah", "hamdoulah", "hamdoullah", "sahha", "sa7a", "ey", "eyy",
}
DARIJA_ARABIC = {
    "برشا", "باش", "توا", "شنوة", "شنوا", "علاش", "كيفاش", "ياسر", "نحب", "مش", "موش", "هكا", "باهي",
    "يعيشك", "متاع", "متع", "فما", "ماعنديش", "خاطر", "زادة", "شوية", "بالزيد", "نخدم", "هاذي", "هذاكا",
    "البارح", "البارحة", "عندو", "نجم", "تنجم", "ينجم", "كيما", "هذيا", "تاو", "ماهوش", "ماكش", "عملو", "قالو",
    "وقتاش", "شكون", "وين", "توة", "برشة", "يزي", "عالل", "نعمل", "تعمل", "مسيو",
}
FRENCH = {
    "le", "la", "les", "des", "est", "et", "je", "tu", "nous", "vous", "il", "elle", "pas", "que", "qui",
    "une", "un", "pour", "avec", "dans", "sur", "mais", "donc", "c'est", "ce", "cette", "au", "aux", "du",
    "bonjour", "merci", "oui", "non", "très", "tres", "faut", "on", "sait", "semaine", "prochaine",
    "question", "première", "premiere", "pensais", "à", "a", "de", "en", "ça", "ca", "être", "avoir", "fait",
}
ENGLISH = {
    "the", "and", "is", "are", "we", "you", "i", "it", "that", "this", "to", "of", "in", "on", "for",
    "with", "be", "will", "can", "let's", "lets", "what", "do", "have", "not", "yes", "okay", "ok",
    "thanks", "good", "need", "by", "at", "our", "us", "one", "more", "thing", "so", "but", "if", "they",
    "he", "she", "was", "too", "about", "going", "gonna", "i'll", "agree", "agreed", "everyone",
}
_FR_ACCENTS = re.compile(r"[éèêàùçôîâœ]")


def script_of(text: str) -> str | None:
    ar = len(_ARABIC_RE.findall(text))
    la = len(_LATIN_RE.findall(text))
    if ar == 0 and la == 0:
        return None
    return "arabic" if ar >= la else "latin"


def language_scores(text: str) -> Counter:
    """Rough evidence counts per language for one piece of text."""
    scores: Counter = Counter()
    words = [w.lower().replace("’", "'") for w in _WORD_RE.findall(text)]
    if not words:
        return scores
    for raw in words:
        w = fold(raw)
        if _ARABIC_RE.search(raw):
            if raw in DARIJA_ARABIC:
                scores["aeb"] += 2
            else:
                scores["ar"] += 1
            continue
        if _ARABIZI_RE.match(w) and not w.isdigit() and not re.match(r"^\d+(st|nd|rd|th|er|e|eme)$", w):
            scores["aeb"] += 2
        if w in DARIJA_LATIN or raw in DARIJA_LATIN:
            scores["aeb"] += 1.5
        if raw in FRENCH or w in FRENCH:
            scores["fr"] += 1
        if raw in ENGLISH or w in ENGLISH:
            scores["en"] += 1
    if _FR_ACCENTS.search(text.lower()):
        scores["fr"] += 1
    return scores


def detect(text: str, audio_hint: str | None = None) -> tuple[str | None, list[str]]:
    """Return (primary language, other languages present) for a segment.

    ``audio_hint`` is Whisper's guess for the segment audio. Darija evidence in the
    words wins over an "ar" hint (Whisper has no Tunisian label)."""
    scores = language_scores(text)
    if not scores:
        return (("aeb" if audio_hint == "ar" and script_of(text) == "arabic" else audio_hint), [])
    if script_of(text) == "arabic":
        # Arabic script: Darija if any Darija marker, else MSA (or Whisper's hint).
        if scores["aeb"] >= 2 or (audio_hint == "ar" and scores["aeb"] > 0):
            primary = "aeb"
        else:
            primary = "ar"
        others = [lang for lang in ("en", "fr") if scores[lang] >= 1]
        return primary, others
    ranked = [lang for lang, val in scores.most_common() if val > 0]
    primary = ranked[0] if ranked else audio_hint
    # Darija words inside an English/French sentence: keep the sentence language as
    # primary unless Darija clearly dominates.
    if primary == "aeb" and (scores["en"] + scores["fr"]) > scores["aeb"]:
        primary = "en" if scores["en"] >= scores["fr"] else "fr"
    if primary in ("en", "fr") and audio_hint in ("en", "fr") and scores[audio_hint] >= scores[primary] * 0.8:
        primary = audio_hint
    others = [lang for lang in ("en", "fr", "aeb") if lang != primary and scores[lang] >= 1.5]
    return primary, others


def dominant(segments: list[dict]) -> tuple[str | None, dict[str, float]]:
    """Dominant language and share of speaking time per language."""
    durations: Counter = Counter()
    for seg in segments:
        lang = seg.get("lang")
        if lang:
            durations[lang] += max(0.1, float(seg["t_end"]) - float(seg["t_start"]))
    total = sum(durations.values())
    if not total:
        return None, {}
    shares = {lang: round(d / total, 3) for lang, d in durations.most_common()}
    return next(iter(shares)), shares


# Arabic script -> Latin "arabizi" as written by Tunisians (3 = ع, 7 = ح, 5 = خ, 9 = ق).
_TRANSLIT = {
    "ا": "a", "أ": "a", "إ": "i", "آ": "a", "ء": "'", "ؤ": "ou", "ئ": "i", "ب": "b", "ت": "t", "ث": "th",
    "ج": "j", "ح": "7", "خ": "5", "د": "d", "ذ": "dh", "ر": "r", "ز": "z", "س": "s", "ش": "ch", "ص": "s",
    "ض": "dh", "ط": "t", "ظ": "dh", "ع": "3", "غ": "gh", "ف": "f", "ق": "9", "ك": "k", "ل": "l", "م": "m",
    "ن": "n", "ه": "h", "ة": "a", "و": "ou", "ي": "i", "ى": "a", "پ": "p", "ڤ": "v", "گ": "g", "،": ",",
    "؟": "?", "؛": ";",
}
_WORD_FIXES = {
    "باش": "bech", "برشا": "barcha", "برشة": "barcha", "متاع": "mta3", "متع": "mte3", "توا": "taw",
    "توة": "taw", "شنوة": "chnowa", "علاش": "3lech", "كيفاش": "kifech", "ياسر": "yasser", "مش": "mech",
    "موش": "mouch", "هكا": "heka", "باهي": "behi", "فما": "famma", "خاطر": "5ater", "زادة": "zeda",
    "شوية": "chwaya", "وين": "win", "شكون": "chkoun", "يزي": "yezzi", "انا": "ena", "انت": "enti",
    "اما": "ama", "كان": "ken", "ايه": "ey", "لا": "le", "والله": "walla", "الحمد": "el7amd", "لله": "lillah",
}
_VOWEL_GLIDE = {"ou": "w", "i": "y"}


def transliterate_arabic(text: str) -> str:
    """Write Arabic-script Darija in Latin letters. Latin words are kept as they are."""

    def word(match: re.Match) -> str:
        w = match.group(0)
        if w in _WORD_FIXES:
            return _WORD_FIXES[w]
        out = []
        for i, ch in enumerate(w):
            t = _TRANSLIT.get(ch)
            if t is None:
                if "\u064b" <= ch <= "\u065f":  # harakat
                    continue
                out.append(ch)
                continue
            # و / ي at word start or after a long vowel behave as consonants w / y
            if ch in ("و", "ي") and (i == 0 or w[i - 1] in "اوي"):
                t = _VOWEL_GLIDE[t]
            if ch == "ل" and i == 1 and w[0] == "ا":
                out[-1] = "e"
            out.append(t)
        return "".join(out)

    return re.sub(r"[\u0600-\u06FF]+", word, text)
