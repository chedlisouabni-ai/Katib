"""Text Whisper writes when nobody speaks.

On silence, noise or music, Whisper repeats phrases seen under thousands of subtitled
videos ("Sous-titres réalisés par la communauté d'Amara.org", "Thanks for watching",
"المترجم للقناة"), or loops on one phrase. These segments are removed from the
transcript, and what was removed is recorded so the reader can check.
"""

from __future__ import annotations

import re

from .textnorm import fold

# Credits of subtitled videos: never something said in a meeting.
_CREDITS = re.compile(
    r"sous-?titr(?:es|age)\b.{0,60}(?:amara|communaute|radio-?canada|st'? ?\d{3})|soustitreur|"
    r"subtitles? by\b.{0,40}(?:amara|community)|amara\.org|transcription by castingwords|"
    r"ترجمة نانسي|نانسي قنقر|المترجم للقناة|اشتركوا في القناة|لا تنسوا الاشتراك|"
    r"untertitel (?:im auftrag|der amara)|legendas pela comunidade"
)
# Polite endings of videos: possible in a meeting, so removed only when Whisper itself was
# unsure or the passage sounded like silence.
_ENDINGS = re.compile(
    r"^(?:merci d'avoir regarde(?: cette video| la video)?|merci de votre attention|a la prochaine|abonnez-vous.*|"
    r"thank(?:s| you)(?: so much| very much)? for watching.*|(?:please )?(?:like and )?subscribe.*|see you (?:next time|in the next video)|"
    r"thank you|thanks|you|bye|merci|شكرا(?: للمشاهدة| لكم)?|شكرا على المشاهدة)$"
)
UNSURE_PROB = 0.5
SILENCE_PROB = 0.6


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[.!?…,;:\"«»♪*\[\]()]+", " ", fold(text))).strip()


def _loop(text: str) -> bool:
    """One short phrase repeated over and over inside a segment."""
    words = _plain(text).split()
    if len(words) < 12:
        return False
    for size in range(1, 7):
        head = words[:size]
        repeats = sum(1 for i in range(0, len(words) - size + 1, size) if words[i : i + size] == head)
        if repeats >= 5 and repeats * size >= 0.8 * len(words):
            return True
    return False


def reason(text: str, mean_prob: float | None = None, no_speech: float | None = None) -> str | None:
    """Why this segment is not speech, or None."""
    plain = _plain(text)
    if not plain or not re.search(r"\w", plain):
        return "no_words"
    if _CREDITS.search(plain) and len(plain.split()) <= 20:
        return "subtitle_credit"
    unsure = (mean_prob is not None and mean_prob < UNSURE_PROB) or (no_speech is not None and no_speech > SILENCE_PROB)
    if unsure and _ENDINGS.match(plain):
        return "video_ending"
    if _loop(text):
        return "repetition"
    return None


def clean(segments: list[dict], prob) -> tuple[list[dict], list[dict]]:
    """(segments kept, segments dropped with their reason). ``prob(words)`` gives the mean
    word probability. A phrase repeated in 4 consecutive segments or more is kept once."""
    kept: list[dict] = []
    dropped: list[dict] = []

    def drop(seg: dict, why: str) -> None:
        dropped.append({"t_start": seg["t_start"], "t_end": seg["t_end"], "text": seg["text"], "reason": why})

    i = 0
    while i < len(segments):
        seg = segments[i]
        why = reason(seg["text"], prob(seg.get("words") or []), seg.get("no_speech"))
        if why:
            drop(seg, why)
            i += 1
            continue
        j = i + 1
        plain = _plain(seg["text"])
        while j < len(segments) and _plain(segments[j]["text"]) == plain:
            j += 1
        kept.append(seg)
        if j - i >= 4:
            for extra in segments[i + 1 : j]:
                drop(extra, "repetition")
            i = j
        else:
            i += 1
    return kept, dropped
