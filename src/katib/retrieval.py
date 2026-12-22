"""BM25 retrieval over transcript segments, and grounded question answering.

Retrieval scores each segment with BM25 (k1=1.5, b=0.75) using accent-folded tokens
(numbers normalised), plus the neighbouring segment as context. The answer step sends
the passages to the model: the whole transcript when it is short, else the best passages
plus the evidence of the verified minutes items the question is about. Code then checks
that every cited id was among the passages and that the numbers and people named in the
answer appear in the cited passages. Otherwise the answer is refused ("I couldn't find
that in this meeting.") or replaced by the closest passages.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

from . import language, support
from .attribution import NAME_STOPWORDS, people_in, same_person
from .chunking import format_segment
from .commitments import sentences as split_sentences
from .config import OUTPUT_LANGUAGE_NAMES, Settings
from .i18n import encode
from .llm import LLMError, LLMUnavailable, OllamaClient, effective_num_ctx
from .prompts import load_prompt
from .textnorm import _STOP, fold, norm_list, numbers_in
from .util import fmt_ts

REFUSAL = {
    "fr": "Je n'ai pas trouvé cette information dans cette réunion.",
    "en": "I couldn't find that in this meeting.",
    "ar": "لم أجد هذه المعلومة في هذا الاجتماع.",
}
NO_MODEL = {
    "fr": "Le modèle local n'est pas disponible : voici les passages les plus proches de votre question.",
    "en": "The local model is not available: here are the passages closest to your question.",
    "ar": "النموذج المحلي غير متاح: هذه أقرب المقاطع إلى سؤالك.",
}
UNVERIFIED = {
    "fr": "Je n'ai pas pu vérifier une réponse sûre à cette question. Voici les passages les plus proches.",
    "en": "I couldn't verify a reliable answer to this question. Here are the closest passages.",
    "ar": "لم أتمكن من التحقق من إجابة موثوقة. هذه أقرب المقاطع.",
}
MIN_SCORE = 0.5
_QUESTION_WORDS = {
    "qui", "quoi", "quand", "comment", "pourquoi", "combien", "quel", "quelle", "quels", "quelles", "est", "sont", "ont", "ete",
    "who", "what", "when", "where", "why", "how", "which", "was", "were", "did", "does", "has", "been", "there", "any",
    "fait", "faire", "dit", "said", "say", "tell", "dis",
}


_ELISION = re.compile(r"\b(?:[ldjmtsnc]|qu|jusqu|lorsqu|puisqu)['’](?=\w)", re.I)


def _terms(text: str) -> list[str]:
    """Words of a text, plus the stem of the long ones so that "reporter", "reporté" and
    "report" meet; an exact match still counts twice (word and stem)."""
    words = [t for t in norm_list(_ELISION.sub(" ", text or "")) if t not in _STOP and len(t) > 1]
    return words + [f"~{t[:5]}" for t in words if len(t) >= 6 and not t.isdigit()] + [f"~{t}" for t in words if len(t) == 5 and not t.isdigit()]


# Meetings mix English, French and darija while questions come in any of them. BM25 is
# lexical, so a small bilingual table lets "Qui réserve la salle ?" find "book the venue".
# Each group lists equivalent (accent-folded) words; the expansion is added to the query only.
_CROSS_LINGUAL = [
    {"salle", "lieu", "venue", "room", "blasa"},
    {"reserver", "reserve", "book", "booking", "booked"},
    {"budget", "budget", "flous", "argent", "money"},
    {"traiteur", "catering", "repas", "menu", "food"},
    {"annonce", "announcement", "communique"},
    {"brouillon", "draft"},
    {"date", "jour", "day", "nhar"},
    {"reunion", "meeting", "jalsa"},
    {"atelier", "workshop"},
    {"tresorier", "treasurer"},
    {"solde", "balance"},
    {"materiel", "equipment", "equipement", "av"},
    {"confirmer", "confirm", "confirme"},
    {"envoyer", "send", "envoie", "nab3th", "yab3ath"},
    {"demain", "tomorrow", "ghodwa"},
    {"aujourdhui", "today", "lyoum"},
    {"semaine", "week", "jom3a"},
    {"mercredi", "wednesday", "larb3a"},
    {"decision", "decide", "decided", "decide", "9arrar", "qarrar"},
    {"plafond", "cap", "maximum", "max"},
    {"secours", "repli", "backup"},
    {"exclure", "exclu", "expel", "expelled", "exclude", "excluded"},
    {"poursuivre", "sue", "proces"},
    {"dinars", "dinar", "dt"},
    {"novembre", "november"},
    {"decembre", "december"},
]
_EXPANSION: dict[str, set[str]] = {}
for _group in _CROSS_LINGUAL:
    for _word in _group:
        _EXPANSION.setdefault(_word, set()).update(_group - {_word})


def _query_terms(question: str) -> list[str]:
    terms = [t for t in _terms(question) if t not in _QUESTION_WORDS]
    extra = [w for t in terms for w in sorted(_EXPANSION.get(t, ())) if w not in terms]
    return terms + extra


@dataclass
class Hit:
    segment: dict
    score: float
    meeting_id: str | None = None
    title: str | None = None


@dataclass
class BM25:
    docs: list[list[str]]
    k1: float = 1.5
    b: float = 0.75
    idf: dict[str, float] = field(default_factory=dict)
    avgdl: float = 0.0
    tfs: list[Counter] = field(default_factory=list)

    def __post_init__(self) -> None:
        n = len(self.docs)
        self.tfs = [Counter(d) for d in self.docs]
        self.avgdl = sum(len(d) for d in self.docs) / n if n else 0.0
        df: Counter = Counter()
        for d in self.docs:
            df.update(set(d))
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def score(self, query: list[str], i: int) -> float:
        tf = self.tfs[i]
        dl = len(self.docs[i])
        s = 0.0
        for t in query:
            if t not in tf:
                continue
            f = tf[t]
            s += self.idf.get(t, 0.0) * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1)))
        return s


def search_segments(segments: list[dict], query: str, k: int = 6) -> list[Hit]:
    q = _query_terms(query)
    if not q or not segments:
        return []
    # each document = segment + its neighbours (short segments carry little context)
    docs = []
    for i, seg in enumerate(segments):
        same = seg.get("meeting_id")
        ctx = [
            segments[j].get("text") or ""
            for j in (i - 1, i, i + 1)
            if 0 <= j < len(segments) and segments[j].get("meeting_id") == same
        ]
        docs.append(_terms(seg.get("text") or "") * 2 + _terms(" ".join(ctx)))
    bm = BM25(docs)
    scored = [(bm.score(q, i), i) for i in range(len(segments))]
    scored = [x for x in scored if x[0] > 0]
    scored.sort(reverse=True)
    return [Hit(segments[i], round(s, 3), segments[i].get("meeting_id"), segments[i].get("title")) for s, i in scored[:k]]


@dataclass
class Answer:
    found: bool
    answer: str
    citations: list[dict]
    passages: list[dict]
    method: str  # llm | retrieval_only | refused
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _citation(seg: dict) -> dict:
    return {"segment_id": seg["id"], "t_start": seg["t_start"], "t_end": seg["t_end"], "speaker": seg.get("speaker"), "text": seg.get("text"), "ts": fmt_ts(seg["t_start"])}


# What the question is about: the verified items of that kind are given to the model with
# the passages they come from, so a question that shares no word with the transcript
# ("What was decided?") still reaches the right lines.
_INTENTS = {
    "decisions": re.compile(r"\b(deci\w*|convenu\w*|valid\w*|accord|agree\w*|approved?|9arrar\w*|qarrar\w*)\b|قرار|قررنا"),
    "action_items": re.compile(
        r"\b(qui (?:doit|fait|va|s'occupe|est charge)|action\w*|tache\w*|todo|to do|to-do|responsable\w*|faire|charge\w*|occupe\w*|echeance\w*|"
        r"who (?:will|is|does|has|should|must)|task\w*|owner\w*|deadline\w*|due|responsible|assigned|next steps?|prochaines? etapes?|suite)\b|مهام|مسؤول"
    ),
    "open_questions": re.compile(r"\b(question\w*|en suspens|non resolu\w*|unresolved|still open|open issue\w*|pas encore|reste a)\b|أسئلة"),
}
_BROAD = re.compile(
    r"\b(de quoi (?:parle|s'agit|ont|a-t-on|on|il|est)|resum\w*|en bref|sujets?|themes?|points? (?:cles?|importants?|principaux|abordes?)|essentiel|"
    r"what (?:is|was|are|were) (?:this|the|it) .{0,20}about|what (?:did|do) (?:they|we|people) (?:talk|discuss|say)|summar\w*|overview|main (?:points?|topics?|ideas?)|"
    r"key points?|topics?|discussed|talked about|3lech tehki|chnowa (?:9alou|7kaw))\b|ملخص|موضوع"
)


def question_language(question: str, default: str) -> str:
    """Answer in the language of the question when it is clearly English or French."""
    if language.script_of(question) == "arabic":
        return "ar"
    scores = language.language_scores(question)
    en, fr = scores["en"], scores["fr"]
    if scores["aeb"] > max(en, fr) or en == fr:
        return default
    return "en" if en > fr else "fr"


_OPENERS = set(
    """la le les un une des l aucun aucune chaque plusieurs certains certaines tous toutes tout toute environ selon pendant pour avant apres dans sur
    avec sans entre depuis lors durant cette ces cet son sa ses leur leurs notre votre personne rien oui non sinon ensuite enfin aussi donc
    each every some many several most all both about around according during before after with without between since then also finally nothing nobody
    this these those his her their our your yes there apparently probably maybe reunion meeting equipe team""".split()
)
_OPENING_NAME = re.compile(r"^\W*([A-ZÀ-Ý][a-zà-ÿ]{2,})\s+(?:a|va|est|is|has|[a-zà-ÿ]{2,}(?:e|t|ra|ed|es|ks|ds|ts|ns|ls))\b")


def _opening_names(answer: str) -> list[str]:
    """"Karim réserve la salle": a capital at the start of a sentence says nothing by itself,
    so the word counts as a name when a verb form follows it."""
    out = []
    for sent in split_sentences(answer):
        m = _OPENING_NAME.match(sent)
        if m and fold(m.group(1)) not in _OPENERS | NAME_STOPWORDS:
            out.append(m.group(1))
    return out


def _covered(question: str, text: str) -> float | None:
    """Share of the words of a question found in a text (same word, same stem or known
    translation). None when the question has no word of its own to look for ("What was
    decided?", "Give me the main points")."""
    folded = fold(question)
    if _BROAD.search(folded):
        return None
    asked = folded
    for pattern in _INTENTS.values():  # "who will", "deadline": what kind of item, not which one
        asked = pattern.sub(" ", asked)
    words = [w for w in dict.fromkeys(_terms(asked)) if not w.startswith("~") and w not in _QUESTION_WORDS and not w.isdigit()]
    if not words:
        return None
    said = set(_terms(text))
    found = [w for w in words if said & ({w, f"~{w[:5]}"} | {v for e in _EXPANSION.get(w, ()) for v in (e, f"~{e[:5]}")})]
    return len(found) / len(words)


def _items(minutes: dict | None) -> list[tuple[str, dict]]:
    out = []
    for kind in ("decisions", "action_items", "open_questions", "key_points"):
        out += [(kind, it) for it in (minutes or {}).get(kind) or [] if it.get("evidence")]
    return out


def _fact_line(kind: str, item: dict) -> str:
    label = {"decisions": "decision", "action_items": "action", "open_questions": "open question", "key_points": "key point"}[kind]
    extra = ""
    if kind == "action_items":
        extra = f" | owner: {item.get('owner') or 'not stated'} | due: {item.get('due') or item.get('due_text') or 'not stated'}"
    if item.get("confidence") == "low":
        extra += " | uncertain"
    ids = ", ".join(f"S{s}" for s in item["evidence"].get("segment_ids") or [])
    return f"- {label}: {item.get('text')}{extra} | {ids}"


def _passage_budget(settings: Settings) -> int:
    """Characters of transcript one question may send: what the context holds next to the
    instructions and the answer, and no more than keeps the answer quick."""
    return max(2500, min(6500, int((effective_num_ctx(settings.llm) - 1500) * 2.6)))


def _select(question: str, segments: list[dict], hits: list[Hit], minutes: dict | None, budget: int) -> tuple[list[dict], list[str]]:
    """(passages in order, fact lines) for one question."""

    def size(s: dict) -> int:
        return len(s.get("text") or "") + 30

    folded = fold(question)
    broad = bool(_BROAD.search(folded))
    wanted = {kind for kind, pattern in _INTENTS.items() if pattern.search(folded)}
    items = _items(minutes)
    hit_ids = {h.segment["id"] for h in hits}
    relevant = [
        (kind, it)
        for kind, it in items
        if broad or kind in wanted or hit_ids & set(it["evidence"].get("segment_ids") or []) or not hits
    ]
    facts: list[str] = []
    used = 0
    for kind, it in relevant:
        line = _fact_line(kind, it)
        if used + len(line) > 2000:
            break
        facts.append(line)
        used += len(line)
    if sum(size(s) for s in segments) <= budget - used:
        return segments, facts

    pos = {s["id"]: i for i, s in enumerate(segments)}
    order: list[int] = []  # positions, most useful first
    evidence = [pos[s] for _, it in relevant for s in it["evidence"].get("segment_ids") or [] if s in pos]
    ranked = [pos[h.segment["id"]] for h in hits]
    order += ranked[:4] + (evidence if broad or wanted or not hits else []) + ranked[4:]
    order += [j for i in ranked for j in (i + 1, i - 1) if 0 <= j < len(segments)]
    order += evidence
    if broad:
        order += [pos[t["segment_ids"][0]] for t in (minutes or {}).get("topics") or [] if t.get("segment_ids") and t["segment_ids"][0] in pos]
    chosen: set[int] = set()
    for i in order:
        if i in chosen:
            continue
        if used + size(segments[i]) > budget:
            continue
        chosen.add(i)
        used += size(segments[i])
    return [segments[i] for i in sorted(chosen)], facts


def answer_question(
    question: str,
    transcript: dict,
    settings: Settings,
    client: OllamaClient | None,
    lang: str | None = None,
    k: int = 8,
    minutes: dict | None = None,
) -> Answer:
    lang = lang or settings.app.output_language
    segments = [s for s in transcript.get("segments", []) if (s.get("text") or "").strip()]
    if not segments:
        return Answer(False, REFUSAL[lang], [], [], "refused")
    hits = [h for h in search_segments(segments, question, k=k) if h.score >= MIN_SCORE]
    use_model = client is not None and settings.llm.enabled
    if not use_model:
        closest = [_citation(h.segment) for h in hits[:3]]
        return Answer(False, NO_MODEL[lang] if closest else REFUSAL[lang], closest, closest, "retrieval_only" if closest else "refused")
    passages, facts = _select(question, segments, hits, minutes, _passage_budget(settings))
    if not passages:
        return Answer(False, REFUSAL[lang], [], [], "refused")
    pos = {s["id"]: i for i, s in enumerate(segments)}
    by_id = {s["id"]: s for s in passages}
    passage_dicts = [_citation(s) for s in passages] if len(passages) < len(segments) else []
    closest = [_citation(h.segment) for h in hits[:3]]
    items = _items(minutes)

    def said_in(ids: list[int]) -> str:
        """Everything the cited lines establish: words, speaker names, and the owner and
        deadline of the verified items that rest on them."""
        text = [f"{by_id[s].get('speaker') or ''} {by_id[s].get('text') or ''}" for s in ids if s in by_id]
        for _, it in items:
            if set(ids) & set(it["evidence"].get("segment_ids") or []):
                text += [str(it.get(f) or "") for f in ("owner", "recipient", "requested_by", "due_text")]
                if it.get("due"):
                    y, m, d = it["due"].split("-")
                    text.append(f"{y} {int(m)} {int(d)}")
        return " ".join(text)

    def missing(answer: str, ids: list[int]) -> tuple[set[str], list[str]]:
        said = said_in(ids)
        numbers = numbers_in(answer) - numbers_in(said) - numbers_in(question)
        context = fold(said + " " + question)
        people = [
            p
            for p in dict.fromkeys(people_in(answer, set()) + _opening_names(answer))
            if fold(p.removeprefix("the "))[:7] not in context and fold(p) not in NAME_STOPWORDS and not any(same_person(p, w) for w in said.split())
        ]
        return numbers, people

    def complete(data: dict) -> dict:
        """Cite the line a number or a name comes from when the model forgot to."""
        ids = [s for s in data["segment_ids"] if s in by_id]
        numbers, people = missing(data["answer"], ids)
        for want in [*numbers, *people]:
            near = sorted(by_id, key=lambda s: min((abs(pos[s] - pos[i]) for i in ids), default=0))
            source = next((s for s in near if (want in numbers_in(said_in([s])) if want in numbers else fold(want) in fold(said_in([s])))), None)
            if source is not None and source not in ids:
                ids.append(source)
        data["segment_ids"] = ids
        return data

    def validator(data: dict) -> list[str]:
        if not data["found"]:
            return []
        if not data["answer"].strip():
            return ["found=true requires an answer"]
        errs = []
        complete(data)
        if not data["segment_ids"]:
            errs.append("found=true requires at least one segment id taken from the passages")
        numbers, people = missing(data["answer"], data["segment_ids"])
        if numbers:
            errs.append(f"the answer contains numbers that are not in the cited passages: {sorted(numbers)}")
        if people:
            errs.append(f"the answer names people who are not in the cited passages: {people}")
        return errs

    try:
        result = client.generate(
            load_prompt("qa_grounded"),
            {
                "question": question,
                "facts": "\n".join(facts) or "(none)",
                "passages": "\n".join(format_segment(s) for s in passages),
                "output_language_name": OUTPUT_LANGUAGE_NAMES[lang],
            },
            validator=validator,
        )
    except LLMUnavailable as exc:
        return Answer(False, NO_MODEL[lang], closest, passage_dicts, "retrieval_only", [encode("warn.answer_model", error=exc)])
    except LLMError:
        return Answer(False, UNVERIFIED[lang] if closest else REFUSAL[lang], closest, passage_dicts, "retrieval_only" if closest else "refused")
    data = result.data
    if not data["found"]:
        return Answer(False, REFUSAL[lang], [], passage_dicts, "refused")
    ids = sorted(set(data["segment_ids"]), key=lambda x: pos[x])
    answer = data["answer"].strip()
    warnings = []
    # A true sentence of the meeting is still a wrong answer when it is about something else.
    same_language = {by_id[s].get("lang") for s in ids} <= {lang}
    about = _covered(question, f"{said_in(ids)} {answer}")
    if about and same_language and _covered(question, said_in(ids)) == 0:
        about = 0.1  # only the answer repeats the question, the cited lines never mention it
    if about == 0:
        cited = [_citation(by_id[s]) for s in ids]
        return Answer(False, UNVERIFIED[lang], cited, passage_dicts, "retrieval_only")
    if about is not None and about < 0.5:
        warnings.append("warn.answer_partial")
    elif same_language and support.unsupported_words(answer, said_in(ids) + " " + question + " " + " ".join(facts)):
        warnings.append("warn.answer_check")  # the cited lines do not use these words: the reader should check
    return Answer(True, answer, [_citation(by_id[s]) for s in ids], passage_dicts, "llm", warnings)


def search_meetings(all_segments: list[dict], query: str, k: int = 20) -> list[dict]:
    """Search across meetings (segments carry meeting_id and title)."""
    hits = search_segments(all_segments, query, k=k)
    return [
        {
            "meeting_id": h.segment.get("meeting_id"),
            "title": h.segment.get("title"),
            "segment_id": h.segment.get("seg_id", h.segment.get("id")),
            "t_start": h.segment["t_start"],
            "ts": fmt_ts(h.segment["t_start"]),
            "speaker": h.segment.get("speaker"),
            "text": h.segment.get("text"),
            "score": h.score,
        }
        for h in hits
        if h.score >= MIN_SCORE
    ]
