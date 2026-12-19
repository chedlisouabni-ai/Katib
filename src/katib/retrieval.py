"""BM25 retrieval over transcript segments, and grounded question answering.

Retrieval scores each segment with BM25 (k1=1.5, b=0.75) using accent-folded tokens
(numbers normalised), plus the neighbouring segment as context. The answer step sends
the top passages to the model, then code checks that every cited id was among the
passages and that the numbers in the answer appear in the cited passages. Otherwise
the answer is refused: "I couldn't find that in this meeting."
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

from .chunking import format_segment
from .config import OUTPUT_LANGUAGE_NAMES, Settings
from .llm import LLMError, OllamaClient
from .prompts import load_prompt
from .textnorm import _STOP, norm_list, numbers_in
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
MIN_SCORE = 0.5


def _terms(text: str) -> list[str]:
    return [t for t in norm_list(text) if t not in _STOP and len(t) > 1]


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
    {"aujourd", "today", "lyoum"},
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
    terms = _terms(question)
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


def answer_question(
    question: str,
    transcript: dict,
    settings: Settings,
    client: OllamaClient | None,
    lang: str | None = None,
    k: int = 6,
) -> Answer:
    lang = lang or settings.app.output_language
    segments = [s for s in transcript.get("segments", []) if (s.get("text") or "").strip()]
    hits = search_segments(segments, question, k=k)
    hits = [h for h in hits if h.score >= MIN_SCORE]
    if not hits:
        return Answer(False, REFUSAL[lang], [], [], "refused")
    # passages in chronological order, with one neighbour each for context
    ids = set()
    pos = {s["id"]: i for i, s in enumerate(segments)}
    for h in hits:
        i = pos[h.segment["id"]]
        ids.update(segments[j]["id"] for j in (i - 1, i, i + 1) if 0 <= j < len(segments))
    passages = [s for s in segments if s["id"] in ids]
    passage_dicts = [_citation(s) for s in passages]

    if client is None or not settings.llm.enabled:
        return Answer(False, NO_MODEL[lang], [_citation(h.segment) for h in hits[:3]], passage_dicts, "retrieval_only")
    allowed = {s["id"] for s in passages}
    by_id = {s["id"]: s for s in passages}

    def validator(data: dict) -> list[str]:
        errs = []
        if data["found"]:
            if not data["segment_ids"]:
                errs.append("found=true requires at least one segment id")
            bad = [s for s in data["segment_ids"] if s not in allowed]
            if bad:
                errs.append(f"segment ids {bad} are not among the passages")
            cited_text = " ".join(by_id[s].get("text") or "" for s in data["segment_ids"] if s in by_id)
            extra = numbers_in(data["answer"]) - numbers_in(cited_text)
            if extra:
                errs.append(f"the answer contains numbers that are not in the cited passages: {sorted(extra)}")
            if not data["answer"].strip():
                errs.append("found=true requires an answer")
        return errs

    try:
        result = client.generate(
            load_prompt("qa_grounded"),
            {"question": question, "passages": "\n".join(format_segment(s) for s in passages), "output_language_name": OUTPUT_LANGUAGE_NAMES[lang]},
            validator=validator,
        )
    except LLMError as exc:
        return Answer(False, NO_MODEL[lang], [_citation(h.segment) for h in hits[:3]], passage_dicts, "retrieval_only", [str(exc)])
    data = result.data
    if not data["found"]:
        return Answer(False, REFUSAL[lang], [], passage_dicts, "refused")
    cites = [_citation(by_id[s]) for s in sorted(set(data["segment_ids"]), key=lambda x: pos[x])]
    return Answer(True, data["answer"].strip(), cites, passage_dicts, "llm")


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
