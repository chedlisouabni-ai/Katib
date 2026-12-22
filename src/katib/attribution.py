"""Who does what: owner, requester, recipient and mentioned people of an action,
decided by code from the verbatim quote and the speaker labels.

The model's proposal is only compared with the result. An owner is kept only when the
quote justifies it explicitly:

* named subject    "Nour will draft it"            -> owner Nour
* addressed        "Sami, can you book the venue?" -> owner Sami, requested by the speaker
* first person     "I'll ask the treasurer"        -> owner = speaker label (if known);
                                                       the treasurer is only mentioned
* pronoun          "I'll tell Nour. She can send…"  -> owner Nour (one name before it)
* collective       "we need to…", "on va…"         -> no owner
Anything else -> owner unknown (None).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .commitments import NAME_STOPWORDS, REQUEST, sentences, vocative_name
from .textnorm import fold

_MODALS = r"(?:will|'ll|shall|should|must|can|could|is going to|is gonna|has to|needs to|va|vas|doit|devra|peut|bch|bech|lazem)"
_ROLES = {
    "treasurer": "treasurer", "trésorier": "treasurer", "tresorier": "treasurer", "trésorière": "treasurer",
    "president": "president", "président": "president", "présidente": "president", "presidente": "president",
    "secretary": "secretary", "secrétaire": "secretary", "secretaire": "secretary",
    "speaker": "speaker", "orateur": "speaker", "intervenant": "speaker",
    "dean": "dean", "doyen": "dean", "professor": "professor", "prof": "professor", "professeur": "professor",
    "manager": "manager", "responsable": "manager", "coach": "coach", "chair": "chair",
}
_FIRST_PERSON = re.compile(
    r"\b(i'?ll|i will|i'm going to|i am going to|i'm gonna|i am gonna|let me|i can|je vais|j'vais|je m'en occupe|"
    r"je m'en charge|je ferai|je (?:te|vous|lui) (?:l')?envoie|bch n[a-z0-9]+|bech n[a-z0-9]+|ena bch|ena nemchi|"
    r"taw n[a-z0-9]+|nchouf[a-z]*)\b"
)
_COLLECTIVE = re.compile(
    r"\b(we|we'll|we're|let's|lets|on va|on doit|nous|il faut|lazem n[a-z0-9]*|yelzem|everyone|tout le monde)\b"
)
_TO_ME = re.compile(r"\b(to me|send me|give me|à moi|a moi|me l'envoyer|m'envoyer|lil?ya|liya|3andi)\b")
_TO_NAME = re.compile(r"\b(?:to|à|a|pour|for|l)\s+([A-Z][\w'-]+)")
_PRONOUN_SUBJECT = re.compile(r"^(she|he|they|elle|il|ils|elles|houa|hiya)\s+" + _MODALS + r"\b", re.IGNORECASE)
_CAPITALIZED = re.compile(r"\b([A-Z][\w'-]{1,})\b")


@dataclass
class Attribution:
    owner: str | None
    owner_basis: str
    requested_by: str | None = None
    recipient: str | None = None
    mentioned: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    confidence_cap: str = "high"


def same_person(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    fa, fb = fold(a).strip(), fold(b).strip()
    for prefix in ("the ", "le ", "la ", "l'"):
        fa = fa.removeprefix(prefix)
        fb = fb.removeprefix(prefix)
    return fa == fb or _ROLES.get(fa, fa) == _ROLES.get(fb, fb)


def is_first_person(text: str) -> bool:
    """The text commits its own speaker ("I'll…", "je vais…", "bch n…")."""
    return bool(_FIRST_PERSON.search(fold(text)))


def is_real_speaker(label: str | None) -> bool:
    return bool(label) and fold(label) not in {"unknown", "none", "null", "?"}


def is_voice_label(label: str | None) -> bool:
    return bool(label) and bool(re.match(r"^(pers|speaker|spk|voix)\s*[a-z0-9]+$", fold(label)))


def _name_ok(word: str, known: set[str]) -> bool:
    w = fold(word)
    if w in NAME_STOPWORDS:
        return False
    if known and any(fold(k) == w for k in known):
        return True
    return True


def people_in(text: str, known: set[str]) -> list[str]:
    """Names and role nouns mentioned in ``text`` (in order, without duplicates)."""
    found: list[str] = []
    first_words = {fold(s.split()[0]).strip(",.!?") for s in sentences(text) if s.split()}
    for m in _CAPITALIZED.finditer(text):
        word = m.group(1)
        fw = fold(word)
        if fw in NAME_STOPWORDS or fw in _ROLES or fw.split("'")[0] in NAME_STOPWORDS:  # "I'll", "They're"
            continue
        is_known = any(fold(k) == fw for k in known)
        # A capitalised first word of a sentence is a name only if known or followed by a comma/modal.
        if fw in first_words and not is_known:
            after = text[m.end() : m.end() + 12]
            if not re.match(r"\s*(,|" + _MODALS + r"\b)", after):
                continue
        if _looks_like_month_or_day(fw):
            continue
        if word not in found:
            found.append(word)
    for word in re.findall(r"[\w']+", text):
        fw = fold(word)
        if fw in _ROLES:
            role = f"the {_ROLES[fw]}" if _ROLES[fw] != fw else f"the {fw}"
            if role not in found:
                found.append(role)
    return found


def _looks_like_month_or_day(w: str) -> bool:
    return w in {
        "january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
        "november", "december", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
        "av", "api", "ok", "tv", "pdf", "inshallah", "barakallah", "allah", "sha",
    }


def _subject_names(sentence: str, known: set[str]) -> list[str]:
    out = []
    for m in re.finditer(r"\b([A-Z][\w'-]+)\s*,?\s+" + _MODALS + r"\b", sentence):
        word = m.group(1)
        before = sentence[: m.start()].rstrip()
        # "Sami, can you" is addressing, handled separately
        if re.match(r"\s*,\s*(can|could|would|will) you", sentence[m.end(1) :], re.IGNORECASE):
            continue
        if before.endswith(("ask", "tell", "asks", "told", "to")):
            continue
        if _name_ok(word, known) and fold(word) not in NAME_STOPWORDS:
            out.append(word)
    for m in re.finditer(r"\b(?:the|le|la|l')\s*([\w'-]+)\s+" + _MODALS + r"\b", sentence, re.IGNORECASE):
        if fold(m.group(1)) in _ROLES:
            out.append(f"the {_ROLES[fold(m.group(1))]}")
    return out


def _addressed_names(sentence: str, known: set[str]) -> list[str]:
    out = []
    patterns = [
        r"\b([A-Z][\w'-]+)\s*[,:]?\s+(?:can|could|would|will) you\b",
        r"\b([A-Z][\w'-]+)\s*,\s*(?:please|tu peux|vous pouvez|peux-tu|est-ce que tu|tnajem|tnajjem)",
        r"\b(?:can|could|would|will) you\b[^.?!]*?,\s*([A-Z][\w'-]+)\s*\?",
        r"\b(?:ya|yé)\s+([A-Z][\w'-]+)\b",
    ]
    for pat in patterns:
        for m in re.finditer(pat, sentence):
            word = m.group(1)
            if fold(word) not in NAME_STOPWORDS:
                out.append(word)
    return out


def resolve(
    quote: str,
    speaker: str | None,
    *,
    proposed_owner: str | None = None,
    proposed_recipient: str | None = None,
    known_names: set[str] | None = None,
    previous_text: str = "",
) -> Attribution:
    known = set(known_names or set())
    sents = sentences(quote) or [quote]
    speaker_known = is_real_speaker(speaker)
    result: Attribution | None = None

    for idx, sent in enumerate(sents):
        f = fold(sent)
        subjects = _subject_names(sent, known)
        if subjects:
            result = Attribution(subjects[0], "named_subject")
            break
        addressed = _addressed_names(sent, known)
        if not addressed and idx > 0 and REQUEST.search(f):
            voc = vocative_name(sents[idx - 1])
            if voc:
                addressed = [voc]
        if addressed:
            result = Attribution(
                addressed[0], "addressed", requested_by=speaker if speaker_known else None, confidence_cap="high"
            )
            break
        pm = _PRONOUN_SUBJECT.match(sent.strip())
        if pm:
            context = " ".join(sents[:idx]) or previous_text
            names = [n for n in people_in(context, known) if not n.startswith("the ")]
            if len(names) == 1:
                result = Attribution(names[0], "pronoun_resolved", confidence_cap="medium")
            else:
                result = Attribution(None, "none", flags=["pronoun_unresolved"], confidence_cap="medium")
            break
        if _FIRST_PERSON.search(f):
            if speaker_known:
                result = Attribution(speaker, "speaker_first_person")
                if is_voice_label(speaker):
                    result.flags.append("owner_is_voice_label")
            else:
                result = Attribution(None, "none", flags=["speaker_unknown"], confidence_cap="medium")
            break
        if _COLLECTIVE.search(f):
            result = Attribution(None, "collective")
            break
    if result is None:
        result = Attribution(None, "none")

    # Recipient
    f_quote = fold(quote)
    if _TO_ME.search(f_quote):
        if speaker_known:
            result.recipient = speaker
        else:
            result.flags.append("recipient_is_unknown_speaker")
    else:
        for m in _TO_NAME.finditer(quote):
            word = m.group(1)
            if fold(word) not in NAME_STOPWORDS and not _looks_like_month_or_day(fold(word)):
                result.recipient = word
                break
    if proposed_recipient and not same_person(proposed_recipient, result.recipient):
        result.flags.append(f"recipient_rejected:{proposed_recipient}")

    # Compare with the model's owner
    if proposed_owner and not same_person(proposed_owner, result.owner):
        if result.owner is None:
            result.flags.append(f"owner_rejected:{proposed_owner}")
        else:
            result.flags.append(f"owner_corrected:{proposed_owner}")

    involved = {result.owner, result.recipient, result.requested_by}
    result.mentioned = [p for p in people_in(quote, known) if not any(same_person(p, x) for x in involved if x)]
    return result


def unsupported_people(text: str, allowed: list[str | None], quote: str, known: set[str]) -> list[str]:
    """People or roles named in the model's item text that the quote does not support
    and that are not the verified owner / recipient / requester."""
    allowed_clean = [a for a in allowed if a]
    quote_people = people_in(quote, known)
    bad = []
    for person in people_in(text, known):
        if any(same_person(person, a) for a in allowed_clean):
            continue
        if any(same_person(person, q) for q in quote_people):
            continue
        bad.append(person)
    return bad


def text_subject(text: str) -> str | None:
    """Grammatical subject at the start of an item text ("Treasurer will provide…" -> the treasurer)."""
    m = re.match(r"^\s*(?:the\s+|le\s+|la\s+|l')?([\w'-]+)\s+(?:will|va|doit|should|must|is to|est chargé|provides?|fournit|sends?|envoie)\b", text, re.IGNORECASE)
    if not m:
        return None
    word = m.group(1)
    fw = fold(word)
    if fw in _ROLES:
        return f"the {_ROLES[fw]}"
    if fw in NAME_STOPWORDS:
        return None
    return word if word[:1].isupper() else None
