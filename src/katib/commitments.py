"""Rule-based detection of commitment, decision and question lines.

Used twice: (1) before the model runs, to list every candidate line the model must
review, so an action cannot silently disappear; (2) as the extraction itself when no
model is available (``fallback.py``). Patterns cover English, French and Tunisian
Darija written in Latin letters.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .textnorm import fold

SENTENCE_SPLIT = re.compile(r"(?<=[.!?؟])\s+")

FIRST_PERSON = re.compile(
    r"\b(i'?ll|i will|i'm going to|i am going to|i'm gonna|i am gonna|let me|i can do|i'?ll do|"
    r"je vais|j'vais|je m'en occupe|je m'en charge|je (?:te|vous|lui) (?:l')?envoie|je ferai|je peux m'en|"
    r"bch n[a-z0-9]+|bech n[a-z0-9]+|ena bch|ena nemchi|taw n[a-z0-9]+|nchouf|nchoufou)\b"
)
NAMED_SUBJECT = re.compile(
    r"\b([A-Z][\w'-]+)\s+(?:will|'ll|is going to|is gonna|has to|needs to|should|must|va|doit|devra|bch|bech)\b"
)
ROLE_SUBJECT = re.compile(
    r"\b(?:the|le|la|l')\s*(treasurer|president|secretary|coach|manager|chair|dean|trésorier|tresorier|président|"
    r"president|secrétaire|secretaire|responsable|prof|professor|professeur)\s+(?:will|'ll|is going to|va|doit|devra)\b",
    re.IGNORECASE,
)
REQUEST = re.compile(
    r"\b(can you|could you|would you|will you|please|peux-tu|peux tu|tu peux|pouvez-vous|vous pouvez|"
    r"est-ce que tu peux|tnajem|tnajjem|najjem|t3ml|ta3mel)\b"
)
COLLECTIVE = re.compile(
    r"\b(we need to|we have to|we must|we should|we'?ll|we will|we are going to|we're going to|we're gonna|"
    r"we are gonna|il faut|on doit|on va|nous allons|lazem n[a-z0-9]*|lezem n[a-z0-9]*|yelzem)\b"
)
PROPOSAL = re.compile(r"\b(let'?s|on va|on part sur|je propose|i propose|i suggest|nkhalliw|yalla)\b")
EXPLICIT_DECISION = re.compile(
    r"\b(we decided|we have decided|we agreed|it'?s decided|decided to|on a décidé|on a decide|c'est décidé|"
    r"c'est decide|c'est validé|c'est valide|validé|approved|final decision|will be (?:expelled|excluded|"
    r"cancelled|canceled|postponed|moved|approved|removed)|sera (?:exclu|annulé|annule|reporté|reporte|validé))\b"
)
# These patterns are matched on folded text (lower case, no accents).
AGREEMENT = re.compile(
    r"\b(i agree|agreed|agree|okay|ok|works for me|that works|sounds good|fine|yes|yeah|yep|sure|no problem|"
    r"d'accord|ca marche|ca me va|pas de probleme|aucun probleme|pas de souci|entendu|"
    r"oui|bien sur|parfait|behi|mrigel|ey|eyy|walla|c'est bon|deal)\b"
)
DISAGREE = re.compile(
    r"\b(too close|too late|no(?! (?:problem|worries|issue|objection))|non(?! plus)|not ok|pas d'accord|"
    r"je ne suis pas d'accord|i disagree|mouch behi|mech behi)\b"
)
HYPOTHESIS = re.compile(
    r"\b(i was thinking|i think we could|maybe|perhaps|what if|might|je pensais|peut-etre|peut etre|"
    r"on pourrait|ca depend|ynajem|momken)\b"
)
QUESTION_WORDS = re.compile(
    r"\b(do we|did we|are we|is there|have we|should we|who|when|where|what|which|how|est-ce qu|qui|quand|"
    r"où|ou est|comment|pourquoi|chnowa|chnia|kifech|3lech|wa9tech|wakteh|chkoun|win)\b"
)
ARABIC_QUESTION = re.compile(r"(؟|\b(هل|متى|كيف|لماذا|شنوة|شنوا|شكون|وقتاش|علاش|كيفاش|وين|قداش)\b)")
# Something already done is a report, not a task to follow ("c'est fait", "I already sent it").
DONE = re.compile(
    r"\b(it'?s (?:already )?done|(?:is|are|was|were|got) already (?:done|sent|booked|paid|finished|ready)|i(?:'ve| have) already|i already|we(?:'ve| have) already|we already|"
    r"c'est (?:deja )?(?:fait|regle|envoye|reserve|paye|fini|termine)|j'ai deja|on a deja|nous avons deja|deja fait|deja envoye|"
    r"3malt(?:ha|hom|ou)?|kammalt(?:ha|hom|ou)?|kamalt(?:ha|hom|ou)?)\b"
)
UNRESOLVED = re.compile(
    r"\b(not yet|we still need|still need to|to be decided|tbd|no idea|we don't know|pas encore|on ne sait pas|"
    r"on sait pas|aucune idée|à décider|a decider|maandich|ma3andich|mazal|mazelna)\b"
)

# Opening an agenda point is not a decision, even when the others say "okay".
AGENDA = re.compile(
    r"\b(?:let'?s|we(?:'ll| will| can)?|i(?:'ll| will)) (?:start|begin)(?: (?:with|by)\b|\s*[.!?,]|$)"
    r"|\blet'?s (?:continue|go on|move on|carry on)(?: to\b|\s*[.!?,]|$)|\blet'?s (?:see|talk)\b"
    r"|\bon (?:commence|demarre)(?: (?:par|avec)\b|\s*[.!?,]|$)|\bon (?:continue|enchaine|reprend)(?:\s*[.!?,]|$)"
    r"|\bon passe (?:a la suite|au (?:point|sujet)|a l'autre)"
)
# "Sure, I'll do it": accepts what was just asked and says nothing else.
_ACCEPTANCE_WORDS = set(
    "i ll will can do it that this sure yes yeah yep ok okay fine of course no problem right alright great handle take care on "
    "je vais le la l les m en occupe charge ferai fais faire peux oui d accord pas probleme souci bien ca y c est bon bien sur "
    "taw na3mlou na3mlha behi ey".split()
)

NAME_STOPWORDS = {
    "i", "we", "you", "it", "this", "that", "the", "he", "she", "they", "let", "lets", "okay", "ok", "yes",
    "no", "good", "so", "and", "but", "now", "then", "je", "on", "il", "elle", "nous", "vous", "ils", "elles",
    "ce", "ça", "ca", "oui", "non", "bon", "donc", "alors", "mais", "et", "there", "who", "what", "which",
    "everyone", "everybody", "nobody", "someone", "great", "sure", "well", "also", "one", "here", "today",
    "tomorrow", "please", "thanks", "merci", "agreed", "not", "do", "does", "did", "can", "could", "will",
}


@dataclass
class Candidate:
    segment_id: int
    kind: str  # action | decision | question
    strength: str  # strong | medium
    sentence: str
    reason: str
    support_segment_ids: list[int] = field(default_factory=list)


def sentences(text: str) -> list[str]:
    return [s.strip() for s in SENTENCE_SPLIT.split(text.strip()) if s.strip()]


def named_subjects(sentence: str) -> list[str]:
    names = []
    for m in NAMED_SUBJECT.finditer(sentence):
        if fold(m.group(1)) not in NAME_STOPWORDS:
            names.append(m.group(1))
    return names


def is_bare_acceptance(text: str) -> bool:
    """True for "Sure, I'll do it" / "Oui, je m'en occupe": a commitment without its content."""
    f = fold(text)
    return bool(FIRST_PERSON.search(f)) and all(w in _ACCEPTANCE_WORDS for w in re.findall(r"[^\W_]+", f))


def is_agenda(text: str) -> bool:
    """True for "let's start with the budget": it announces a point, it decides nothing."""
    return bool(AGENDA.search(fold(text)))


def classify_sentence(sentence: str) -> tuple[str, str, str] | None:
    """Return (kind, strength, reason) for one sentence, or None."""
    f = fold(sentence)
    if DONE.search(f) and not FIRST_PERSON.search(f):
        return None
    if FIRST_PERSON.search(f):
        return ("action", "strong", "first-person commitment")
    if named_subjects(sentence) or ROLE_SUBJECT.search(sentence):
        return ("action", "strong", "named person commits")
    if REQUEST.search(f) and "?" in sentence and not QUESTION_WORDS.search(f.split("you")[0] if "you" in f else ""):
        return ("action", "strong", "request addressed to someone")
    if EXPLICIT_DECISION.search(f):
        return ("decision", "strong", "explicit decision")
    if PROPOSAL.search(f):
        return ("decision", "medium", "proposal")
    if COLLECTIVE.search(f):
        return ("action", "medium", "collective obligation")
    if ("?" in sentence and QUESTION_WORDS.search(f)) or "؟" in sentence:
        return ("question", "medium", "question")
    return None


VOCATIVE = re.compile(r"(?:^|[,\s])([A-Z][\w'-]+)\s*[.!,]?\s*$")
DEADLINE_FRAGMENT = re.compile(
    r"^(by|before|until|no later than|avant|pour|d'ici|jusqu'au|9bal|qbal|9ble|maximum)\b", re.IGNORECASE
)


def vocative_name(sentence: str) -> str | None:
    """'Great, Sami.' -> 'Sami' (a short sentence that only calls someone)."""
    words = sentence.split()
    if not words or len(words) > 3:
        return None
    m = VOCATIVE.search(sentence.strip())
    if m and fold(m.group(1)) not in NAME_STOPWORDS:
        return m.group(1)
    return None


def _with_context(sents: list[str], i: int, kind: str) -> str:
    """Keep the words that complete a commitment when ASR split it into sentences.

    * a vocative just before a request ("Great, Sami. Can you book …?") names the addressee;
    * a bare deadline just after ("I'll confirm the AV. By November 22nd.") belongs to it.
    """
    quote = sents[i]
    if kind == "action" and i > 0 and REQUEST.search(fold(quote)) and vocative_name(sents[i - 1]):
        quote = f"{sents[i - 1]} {quote}"
    if kind == "action" and i + 1 < len(sents):
        nxt = sents[i + 1]
        if len(nxt.split()) <= 6 and DEADLINE_FRAGMENT.search(nxt.strip()):
            quote = f"{quote} {nxt}"
    return quote


def detect(segments: list[dict]) -> list[Candidate]:
    """Candidate lines over a whole transcript, in order."""
    out: list[Candidate] = []
    for idx, seg in enumerate(segments):
        text = seg.get("text") or ""
        sents = sentences(text)
        for si, sent in enumerate(sents):
            res = classify_sentence(sent)
            if res is None:
                # "We still need to decide on a backup date." is an open question
                if UNRESOLVED.search(fold(sent)) and re.search(r"\b(decide|décider|decider|choose|choisir)\b", fold(sent)):
                    out.append(Candidate(seg["id"], "question", "medium", sent, "unresolved issue"))
                continue
            kind, strength, reason = res
            cand = Candidate(seg["id"], kind, strength, _with_context(sents, si, kind), reason)
            following = segments[idx + 1 : idx + 3]
            if kind == "decision" and reason == "proposal":
                if HYPOTHESIS.search(fold(sent)) or is_agenda(sent):
                    continue
                support = []
                for nxt in following:
                    fn = fold(nxt.get("text") or "")
                    if DISAGREE.search(fn) or PROPOSAL.search(fn):
                        break
                    if AGREEMENT.search(fn):
                        support.append(nxt["id"])
                        break
                if support:
                    cand.strength = "strong"
                    cand.reason = "proposal followed by agreement"
                    cand.support_segment_ids = support[:1]
            if kind == "question":
                if any(UNRESOLVED.search(fold(s.get("text") or "")) for s in following):
                    cand.reason = "question left unresolved"
                    cand.strength = "strong"
                    cand.support_segment_ids = [following[0]["id"]] if following else []
            out.append(cand)
    return out


def format_candidates(cands: list[Candidate]) -> str:
    if not cands:
        return "(none)"
    seen: set[int] = set()
    lines = []
    for c in cands:
        if c.segment_id in seen:
            continue
        seen.add(c.segment_id)
        lines.append(f"- S{c.segment_id}: {c.reason} — \"{c.sentence}\"")
    return "\n".join(lines)
