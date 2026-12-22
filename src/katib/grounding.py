"""Code-side verification of everything the model (or the rules) extracted.

For each candidate item:

1. find its quote in the transcript (exact token match, then a strict fuzzy match);
   the stored quote becomes the verbatim transcript words, never the model's copy;
2. take timestamps from the transcript segments (and words when available) that
   contain the quote — the model's timestamps are never used;
3. for actions, recompute owner / requester / recipient from the quote and speaker
   labels (``attribution``) and the deadline from the quote words (``dates``);
4. for decisions, check that the quote is not a mere hypothesis and look for agreement;
5. replace an item text that names people or numbers the quote does not support;
6. merge duplicates (chunk overlap, request + acceptance of the same task).

Items whose quote cannot be found are rejected with a reason. Nothing here calls a model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher
from typing import Any

from . import attribution, commitments, dates, support
from .commitments import AGREEMENT, ARABIC_QUESTION, DONE, FIRST_PERSON, HYPOTHESIS, PROPOSAL, QUESTION_WORDS, REQUEST, UNRESOLVED
from .commitments import DISAGREE as _DISAGREE
from .textnorm import Token, content_tokens, fold, numbers_in, tokens

FUZZY_THRESHOLD = 0.82
_CONF_ORDER = {"low": 0, "medium": 1, "high": 2}


@dataclass
class QuoteMatch:
    segment_ids: list[int]
    text: str  # verbatim transcript words
    t_start: float
    t_end: float
    speaker: str | None
    kind: str  # exact | fuzzy
    score: float


@dataclass
class RawItem:
    kind: str  # decision | action | question
    text: str
    quote: str
    segment_ids: list[int] = field(default_factory=list)
    owner: str | None = None
    recipient: str | None = None
    due_text: str | None = None
    confidence: str = "medium"
    source: str = "llm"
    support_segment_ids: list[int] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)


class TranscriptIndex:
    """Token index over all segments, mapping tokens back to segments and characters."""

    def __init__(self, segments: list[dict]):
        self.segments = segments
        self.by_id = {s["id"]: s for s in segments}
        self.order = {s["id"]: i for i, s in enumerate(segments)}
        self.norms: list[str] = []
        self.owner: list[int] = []  # position in segments
        self.toks: list[Token] = []
        for pos, seg in enumerate(segments):
            for tok in tokens(seg.get("text") or ""):
                self.norms.append(tok.norm)
                self.owner.append(pos)
                self.toks.append(tok)
        self._first_index: dict[str, list[int]] = {}
        for i, n in enumerate(self.norms):
            self._first_index.setdefault(n, []).append(i)

    # ----------------------------------------------------------- matching
    def find(self, quote: str, hint_ids: list[int] | None = None) -> QuoteMatch | None:
        q = [t.norm for t in tokens(quote)]
        if not q or not self.norms:
            return None
        hint_pos = [self.order[h] for h in (hint_ids or []) if h in self.order]
        center = sum(hint_pos) / len(hint_pos) if hint_pos else None

        exact = self._exact(q)
        if exact:
            best = min(exact, key=lambda i: abs(self.owner[i] - center) if center is not None else 0)
            return self._build(best, best + len(q) - 1, "exact", 1.0)
        if len(q) < 3:
            return None
        fuzzy = self._fuzzy(q, center)
        if fuzzy:
            i, j, score = fuzzy
            return self._build(i, j, "fuzzy", score)
        return None

    def _exact(self, q: list[str]) -> list[int]:
        hits = []
        for i in self._first_index.get(q[0], []):
            if self.norms[i : i + len(q)] == q:
                hits.append(i)
        return hits

    def _fuzzy(self, q: list[str], center: float | None) -> tuple[int, int, float] | None:
        qset = set(q)
        n = len(q)
        slack = max(1, n // 5)
        starts = sorted({i for i, tok in enumerate(self.norms) if tok in qset})
        best: tuple[int, int, float] | None = None
        for i in starts:
            for length in range(max(2, n - slack), n + slack + 1):
                j = i + length - 1
                if j >= len(self.norms):
                    break
                window = self.norms[i : j + 1]
                if len(qset.intersection(window)) < 0.6 * len(qset):
                    continue
                score = SequenceMatcher(None, q, window, autojunk=False).ratio()
                if score < FUZZY_THRESHOLD:
                    continue
                if (
                    best is None
                    or score > best[2] + 1e-9
                    or (abs(score - best[2]) <= 1e-9 and center is not None and abs(self.owner[i] - center) < abs(self.owner[best[0]] - center))
                ):
                    best = (i, j, score)
        if best is None:
            return None
        # trim window edges that are not in the quote
        i, j, score = best
        while i < j and self.norms[i] not in qset:
            i += 1
        while j > i and self.norms[j] not in qset:
            j -= 1
        return i, j, score

    def _build(self, i: int, j: int, kind: str, score: float) -> QuoteMatch:
        p0, p1 = self.owner[i], self.owner[j]
        pieces = []
        for pos in range(p0, p1 + 1):
            seg = self.segments[pos]
            text = seg.get("text") or ""
            start = self.toks[i].start if pos == p0 else 0
            end = self.toks[j].end if pos == p1 else len(text)
            pieces.append(text[start:end].strip())
        seg_ids = [self.segments[pos]["id"] for pos in range(p0, p1 + 1)]
        t0 = float(self.segments[p0]["t_start"])
        t1 = float(self.segments[p1]["t_end"])
        w0 = _word_time(self.segments[p0], self.toks[i].start, first=True)
        w1 = _word_time(self.segments[p1], self.toks[j].end, first=False)
        if w0 is not None and t0 - 0.01 <= w0 <= t1:
            t0 = w0
        if w1 is not None and t0 <= w1 <= t1 + 0.01:
            t1 = w1
        speakers = {self.segments[pos].get("speaker") for pos in range(p0, p1 + 1)}
        speaker = self.segments[p0].get("speaker") if len(speakers) == 1 else self.segments[p0].get("speaker")
        return QuoteMatch(seg_ids, " ".join(p for p in pieces if p), round(t0, 2), round(t1, 2), speaker, kind, round(score, 3))


def _word_time(seg: dict, char_pos: int, first: bool) -> float | None:
    """Map a character offset inside a segment to a word timestamp, if words exist."""
    words = seg.get("words") or []
    text = seg.get("text") or ""
    if not words:
        return None
    cursor = 0
    spans = []
    for w in words:
        token = (w.get("w") or "").strip()
        if not token:
            continue
        idx = text.find(token, cursor)
        if idx == -1:
            return None
        spans.append((idx, idx + len(token), float(w["s"]), float(w["e"])))
        cursor = idx + len(token)
    for start, end, s, e in spans:
        if first and end > char_pos:
            return s
        if not first and end >= char_pos:
            return e
    return spans[-1][3] if spans and not first else None


# ---------------------------------------------------------------------------
@dataclass
class GroundingContext:
    segments: list[dict]
    meeting_date: date | None
    known_names: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.index = TranscriptIndex(self.segments)


def ground_items(raw_items: list[RawItem], ctx: GroundingContext) -> tuple[list[dict], list[dict]]:
    """Return (verified items, rejected items). Verified items have no id yet."""
    verified: list[dict] = []
    rejected: list[dict] = []
    for raw in raw_items:
        if raw.kind not in ("decision", "action", "question"):
            rejected.append({"kind": raw.kind, "text": raw.text, "quote": raw.quote, "reason": "unknown item kind"})
            continue
        match = ctx.index.find(raw.quote, raw.segment_ids)
        if match is None:
            rejected.append({"kind": raw.kind, "text": raw.text, "quote": raw.quote, "reason": "quote not found in transcript"})
            continue
        item: dict[str, Any] = {
            "kind": raw.kind,
            "text": (raw.text or "").strip() or match.text,
            "evidence": {
                "quote": match.text,
                "segment_ids": match.segment_ids,
                "t_start": match.t_start,
                "t_end": match.t_end,
                "speaker": match.speaker,
                "match": match.kind,
                "score": match.score,
            },
            "confidence": raw.confidence if raw.confidence in _CONF_ORDER else "medium",
            "flags": list(raw.flags),
            "source": raw.source,
        }
        if match.kind == "fuzzy":
            item["flags"].append("quote_fuzzy_match")
            item["confidence"] = _cap(item["confidence"], "medium")
        if raw.segment_ids and not set(raw.segment_ids) & set(match.segment_ids):
            item["flags"].append("model_segment_ids_corrected")

        context_text = _context_text(ctx, match.segment_ids)
        if raw.kind == "action":
            f = fold(match.text)
            if DONE.search(f) and not FIRST_PERSON.search(f) and not REQUEST.search(f):
                rejected.append({"kind": raw.kind, "text": raw.text, "quote": match.text, "reason": "already done, not a task"})
                continue
            _verify_action(item, raw, match, ctx, context_text)
            if HYPOTHESIS.search(f) and not FIRST_PERSON.search(f):
                item["flags"].append("hypothesis")
                item["confidence"] = "low"
        elif raw.kind == "decision":
            reason = _verify_decision(item, raw, match, ctx)
            if reason:
                rejected.append({"kind": raw.kind, "text": raw.text, "quote": match.text, "reason": reason})
                continue
        else:
            answered = _answered_by(match, ctx)
            if answered:
                rejected.append({"kind": raw.kind, "text": raw.text, "quote": match.text, "reason": f"answered in S{answered}"})
                continue
            if not _asks(match, ctx):
                item["flags"].append("not_phrased_as_question")
                item["confidence"] = "low"
        _verify_text(item, match, ctx, context_text)
        verified.append(item)
    return verified, rejected


_YES_NO = re.compile(r"^\W*(yes|yeah|yep|no|nope|oui|non|si|ey|eyy|le|لا|ايه|نعم)\b")
_YES_NO_QUESTION = re.compile(r"^\W*(do|did|does|are|is|have|has|can|could|should|will|est-ce|tu as|vous avez|c'est|هل)\b")


def _asks(match: QuoteMatch, ctx: GroundingContext) -> bool:
    text = match.text + " " + " ".join(ctx.index.by_id[s].get("text") or "" for s in match.segment_ids)
    f = fold(text)
    return "?" in text or bool(ARABIC_QUESTION.search(text) or UNRESOLVED.search(f) or QUESTION_WORDS.search(f))


def _answered_by(match: QuoteMatch, ctx: GroundingContext) -> int | None:
    """Segment that plainly answers a yes/no question right after it ("Did you send it?" …
    "Yes, yesterday."), unless the matter is said to be unresolved in the next lines."""
    pos = ctx.index.order.get(match.segment_ids[-1], -1)
    following = ctx.segments[pos + 1 : pos + 3]
    if pos < 0 or not following or any(UNRESOLVED.search(fold(s.get("text") or "")) for s in following):
        return None
    first = fold(following[0].get("text") or "")
    if _YES_NO_QUESTION.search(fold(match.text)) and _YES_NO.search(first):
        return following[0]["id"]
    return None


def drop_resolved_questions(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """A question followed closely by a verified decision or action about the same thing is
    not open any more. Returns (items kept, rejected questions)."""
    outcomes = [it for it in items if it["kind"] in ("decision", "action") and it["confidence"] != "low"]
    kept, dropped = [], []
    for item in items:
        hit = None
        if item["kind"] == "question":
            last = max(item["evidence"]["segment_ids"])
            asked = content_tokens(item["evidence"]["quote"]) | content_tokens(item["text"])
            for out in outcomes:
                first = min(out["evidence"]["segment_ids"])
                said = content_tokens(out["evidence"]["quote"]) | content_tokens(out["text"])
                if 0 < first - last <= 4 and len(asked & said) >= 2 and _overlap(asked, said) >= 0.5:
                    hit = first
                    break
        if hit is None:
            kept.append(item)
        else:
            dropped.append({"kind": "question", "text": item["text"], "quote": item["evidence"]["quote"], "reason": f"answered in S{hit}"})
    return kept, dropped


def ground_key_points(raw: list[dict], ctx: GroundingContext, items: list[dict], lang: str, limit: int = 12) -> tuple[list[dict], list[dict]]:
    """Key points whose quote is in the transcript and whose text the quote supports.

    When the point is written in the language of its quote its words are compared with the
    passage; a translated point can only be checked on names and numbers (flag
    ``translated``)."""
    from . import language

    kept: list[dict] = []
    rejected: list[dict] = []
    for point in raw:
        text, quote = (point.get("text") or "").strip(), point.get("quote") or ""
        match = ctx.index.find(quote, [point["segment_id"]] if point.get("segment_id") is not None else None)
        reason = None
        flags: list[str] = []
        if match is None or not text:
            reason = "quote not found in transcript"
        else:
            around = _context_text(ctx, match.segment_ids)
            labels = {ctx.index.by_id[s].get("speaker") for s in match.segment_ids}
            quoted_langs = {ctx.index.by_id[s].get("lang") for s in match.segment_ids}
            if numbers_in(text) - numbers_in(around):
                reason = "number not in the passage"
            elif attribution.unsupported_people(text, [x for x in labels if x] + ["the speaker"], around, ctx.known_names):
                reason = "person not in the passage"
            elif quoted_langs <= {lang} and support.unsupported_words(text, around + " " + " ".join(x for x in labels if x)):
                reason = "content not in the passage"
            elif support.is_generic(text) and language.script_of(text) == "latin":
                reason = "says nothing by itself"
            elif not quoted_langs <= {lang}:
                flags.append("translated")
        if reason is None and match is not None:
            mine = content_tokens(text)
            segs = set(match.segment_ids)
            for other in items + kept:
                same_place = segs & set(other["evidence"]["segment_ids"])
                shared = _overlap(mine, content_tokens(other["text"]))
                if shared >= (0.5 if same_place else 0.8):
                    reason = "repeats another item"
                    break
        if reason or match is None:
            rejected.append({"kind": "key_point", "text": text, "quote": quote, "reason": reason or "quote not found in transcript"})
            continue
        kept.append(
            {
                "text": text,
                "evidence": {
                    "quote": match.text,
                    "segment_ids": match.segment_ids,
                    "t_start": match.t_start,
                    "t_end": match.t_end,
                    "speaker": match.speaker,
                    "match": match.kind,
                    "score": match.score,
                },
                "flags": flags,
            }
        )
    kept.sort(key=lambda p: p["evidence"]["t_start"])
    kept = kept[:limit]
    for i, point in enumerate(kept, 1):
        point["id"] = f"K{i}"
    return kept, rejected


def _cap(conf: str, cap: str) -> str:
    return conf if _CONF_ORDER.get(conf, 1) <= _CONF_ORDER[cap] else cap


def _context_text(ctx: GroundingContext, seg_ids: list[int]) -> str:
    pos = [ctx.index.order[s] for s in seg_ids if s in ctx.index.order]
    if not pos:
        return ""
    lo, hi = max(0, min(pos) - 1), min(len(ctx.segments) - 1, max(pos) + 1)
    return " ".join(ctx.segments[p].get("text") or "" for p in range(lo, hi + 1))


def _previous_text(ctx: GroundingContext, seg_id: int) -> str:
    pos = ctx.index.order.get(seg_id)
    if not pos:
        return ""
    return ctx.segments[pos - 1].get("text") or ""


def _verify_action(item: dict, raw: RawItem, match: QuoteMatch, ctx: GroundingContext, context_text: str) -> None:
    att = attribution.resolve(
        match.text,
        match.speaker,
        proposed_owner=raw.owner,
        proposed_recipient=raw.recipient,
        known_names=ctx.known_names,
        previous_text=_previous_text(ctx, match.segment_ids[0]),
    )
    item.update(
        owner=att.owner,
        owner_basis=att.owner_basis,
        requested_by=att.requested_by,
        recipient=att.recipient,
        mentioned=att.mentioned,
        status="open",
    )
    item["flags"].extend(att.flags)
    item["confidence"] = _cap(item["confidence"], att.confidence_cap)

    # Deadline: only words that are in the quote.
    due = None
    if raw.due_text:
        if fold(" ".join(t.norm for t in tokens(raw.due_text))) and _contains_tokens(match.text, raw.due_text):
            due = dates.resolve(raw.due_text, ctx.meeting_date)
        else:
            item["flags"].append(f"due_rejected:{raw.due_text}")
    if due is None:
        due = dates.resolve(match.text, ctx.meeting_date)
    item["due"] = due.date if due else None
    item["due_text"] = due.text if due else None
    if due and due.date is None:
        item["flags"].append("due_vague")


def _contains_tokens(haystack: str, needle: str) -> bool:
    h = [t.norm for t in tokens(haystack)]
    n = [t.norm for t in tokens(needle)]
    if not n:
        return False
    return any(h[i : i + len(n)] == n for i in range(len(h) - len(n) + 1))


_EXPLICIT = re.compile(r"\b(we decided|we agreed|decided|agreed|on a decide|c'est decide|valide|approved|will be)\b")


def find_agreement(ctx: GroundingContext, last_seg_id: int, lookahead: int = 2) -> list[int]:
    """Ids of a following segment that agrees, stopping at a counter-proposal or refusal."""
    pos = ctx.index.order.get(last_seg_id, -1)
    for nxt in ctx.segments[pos + 1 : pos + 1 + lookahead]:
        f = fold(nxt.get("text") or "")
        if _DISAGREE.search(f) or PROPOSAL.search(f):
            return []
        if AGREEMENT.search(f):
            return [nxt["id"]]
    return []


def _verify_decision(item: dict, raw: RawItem, match: QuoteMatch, ctx: GroundingContext) -> str | None:
    """Adjust a decision; return a rejection reason when it is not a decision at all."""
    f = fold(match.text)
    support = [s for s in raw.support_segment_ids if s in ctx.index.order] or find_agreement(ctx, match.segment_ids[-1])
    item["support_segment_ids"] = support
    explicit = bool(_EXPLICIT.search(f))
    if HYPOTHESIS.search(f) and not explicit:
        return "hypothesis, not a decision"
    if commitments.is_agenda(match.text) and not explicit:
        return "opens an agenda point, not a decision"
    if "?" in match.text and not support and not explicit:
        return "question, not a decision"
    if re.search(r"\b(let'?s|on va|we should|on pourrait|je propose)\b", f) and not support and not explicit:
        item["flags"].append("proposal_without_agreement")
        item["confidence"] = _cap(item["confidence"], "low")
    return None


def _verify_text(item: dict, match: QuoteMatch, ctx: GroundingContext, context_text: str) -> None:
    """Replace the restated text by the quote when it adds people or numbers."""
    text = item["text"]
    problems = []
    support_numbers = numbers_in(match.text) | numbers_in(context_text)
    extra_numbers = numbers_in(text) - support_numbers
    # dates resolved by code may appear in the text in another form; allow the due day/month
    if item.get("due"):
        y, m, d = item["due"].split("-")
        extra_numbers -= {str(int(d)), str(int(m)), y}
    if extra_numbers:
        problems.append("numbers:" + ",".join(sorted(extra_numbers)))
    allowed = [item.get("owner"), item.get("recipient"), item.get("requested_by"), match.speaker]
    # "The speaker will…" restates "I'll…" faithfully when the voice is not identified.
    first_person = attribution.is_first_person(match.text)
    if first_person:
        allowed.append("the speaker")
    bad_people = attribution.unsupported_people(text, allowed, match.text + " " + context_text, ctx.known_names)
    if bad_people:
        problems.append("people:" + ",".join(bad_people))
    if item["kind"] == "action":
        subj = attribution.text_subject(text)
        if subj and not attribution.same_person(subj, item.get("owner")) and not (first_person and subj == "the speaker"):
            problems.append(f"subject:{subj}")
    if problems:
        item["flags"].append("text_replaced_by_quote(" + ";".join(problems) + ")")
        item["text"] = match.text
        item["confidence"] = _cap(item["confidence"], "medium")


# ---------------------------------------------------------------------------
_ACCEPT = re.compile(
    r"^\W*(yes|yeah|yep|sure|ok|okay|of course|no problem|d'accord|oui|bien sur|pas de souci|"
    r"ca marche|c'est bon|ey|eyy|behi|mrigel|ok ok)\b"
)


def _overlap(a: set[str], b: set[str]) -> float:
    """Overlap coefficient: shared tokens / size of the smaller set (1.0 = one contains the other)."""
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def _gap(a: dict, b: dict) -> int:
    sa, sb = a["evidence"]["segment_ids"], b["evidence"]["segment_ids"]
    if set(sa) & set(sb):
        return 0
    return min(abs(x - y) for x in sa for y in sb)


def relation(a: dict, b: dict) -> str | None:
    """How item ``b`` relates to item ``a`` when they may describe the same thing:
    ``same`` (identical quote, chunk overlap), ``acceptance`` ("Yes, I'll book it" right
    after "Sami, can you book…?"), ``rephrase`` (the same task or question said again
    with other words), or None (a different item)."""
    if a["kind"] != b["kind"]:
        return None
    gap = _gap(a, b)
    if gap > 3:
        return None
    if a["evidence"]["quote"] == b["evidence"]["quote"]:
        return "same"
    qa, qb = content_tokens(a["evidence"]["quote"]), content_tokens(b["evidence"]["quote"])
    ta = qa | content_tokens(a["text"])
    tb = qb | content_tokens(b["text"])
    if not ta or not tb:
        return None
    jacc = len(ta & tb) / len(ta | tb)
    if a["kind"] == "action":
        # "Can you send me the draft?" "Sure, I'll do it." is one task, not two.
        late = b if a["evidence"]["t_start"] <= b["evidence"]["t_start"] else a
        early = a if late is b else b
        if gap <= 1 and commitments.is_bare_acceptance(late["evidence"]["quote"]) and not commitments.is_bare_acceptance(early["evidence"]["quote"]):
            if not early.get("owner") or not late.get("owner") or attribution.same_person(early.get("owner"), late.get("owner")) or _request_answered_by_voice(a, b):
                return "acceptance"
        same_owner = (
            a.get("owner") is None
            or b.get("owner") is None
            or attribution.same_person(a.get("owner"), b.get("owner"))
            or _request_answered_by_voice(a, b)
        )
        same_due = not a.get("due") or not b.get("due") or a["due"] == b["due"]
        if not (same_owner and same_due):
            return None
        first, second = (a, b) if a["evidence"]["t_start"] <= b["evidence"]["t_start"] else (b, a)
        accepted = (
            first.get("owner_basis") == "addressed"
            and gap <= 1
            and (_ACCEPT.search(fold(second["evidence"]["quote"])) or attribution.is_first_person(second["evidence"]["quote"]))
            and _overlap(qa, qb) >= 0.5
        )
        if accepted:
            return "acceptance"
        if jacc >= 0.4 or (_overlap(qa, qb) >= 0.75 and gap <= 2):
            return "rephrase"
        return None
    if a["kind"] == "question":
        # "Do we have a backup date?" … "We still need to decide on a backup date."
        if jacc >= 0.5 or (gap <= 2 and _overlap(qa, qb) >= 0.5) or _overlap(qa, qb) >= 0.75:
            return "rephrase"
        return None
    return "rephrase" if (jacc >= 0.5 or gap == 0) else None


def _similar(a: dict, b: dict) -> bool:
    return relation(a, b) is not None


def _request_answered_by_voice(a: dict, b: dict) -> bool:
    """'Sami, can you book…?' then a voice label (Pers B) answers 'Yes, I'll book…' in the next segment."""
    req, ans = (a, b) if a["evidence"]["t_start"] <= b["evidence"]["t_start"] else (b, a)
    if req.get("owner_basis") != "addressed" or ans.get("owner_basis") != "speaker_first_person":
        return False
    if not attribution.is_voice_label(ans.get("owner")) or attribution.is_voice_label(req.get("owner")):
        return False
    gap = min(ans["evidence"]["segment_ids"]) - max(req["evidence"]["segment_ids"])
    return 0 < gap <= 1


def _score(item: dict) -> tuple:
    basis_rank = {"named_subject": 4, "addressed": 3, "speaker_first_person": 3, "pronoun_resolved": 1, "collective": 1, "manual": 5, "none": 0}
    return (
        _CONF_ORDER.get(item["confidence"], 1),
        1 if item["evidence"].get("match") == "exact" else 0,
        basis_rank.get(item.get("owner_basis", "none"), 0) if item["kind"] == "action" else 0,
        1 if item.get("source") == "llm" else 0,
        -len([f for f in item["flags"] if f.startswith("text_replaced")]),
    )


def dedupe(items: list[dict]) -> list[dict]:
    """Merge items that describe the same thing (overlap between chunks, request + acceptance)."""
    kept: list[dict] = []
    for item in sorted(items, key=lambda it: (it["evidence"]["t_start"], it["kind"])):
        twin = next((k for k in kept if _similar(k, item)), None)
        if twin is None:
            kept.append(item)
            continue
        rel = relation(twin, item)
        better, worse = (item, twin) if _score(item) > _score(twin) else (twin, item)
        if rel == "acceptance":
            # keep the request that names who is asked; the answer confirms it
            better, worse = (twin, item) if twin["evidence"]["t_start"] <= item["evidence"]["t_start"] else (item, twin)
        voice_answer = item["kind"] == "action" and _request_answered_by_voice(item, twin)
        if voice_answer and attribution.is_voice_label(better.get("owner")):
            better, worse = worse, better  # keep the real name, not the voice label
        if better is item:
            kept[kept.index(twin)] = item
        merged_support = set(better.get("support_segment_ids", [])) | set(worse["evidence"]["segment_ids"]) | set(worse.get("support_segment_ids", []))
        merged_support -= set(better["evidence"]["segment_ids"])
        better["support_segment_ids"] = sorted(merged_support)
        if better["kind"] == "action":
            # An addressed request confirmed by the owner's own "I'll …" is high confidence.
            if not better.get("owner") and worse.get("owner"):
                for key in ("owner", "owner_basis", "requested_by"):
                    better[key] = worse.get(key)
            if better.get("owner") and attribution.same_person(better.get("owner"), worse.get("owner")) and better.get("owner_basis") != worse.get("owner_basis"):
                better["confidence"] = "high"
                if "owner_confirmed" not in better["flags"]:
                    better["flags"].append("owner_confirmed")
            if voice_answer:
                # The addressed person answered "yes, I'll …": the request is confirmed.
                better["confidence"] = "high"
                for flag in ("owner_confirmed", f"voice_label_answered:{worse.get('owner')}"):
                    if flag not in better["flags"]:
                        better["flags"].append(flag)
            if not better.get("due") and worse.get("due"):
                better["due"], better["due_text"] = worse["due"], worse.get("due_text")
            if not better.get("recipient") and worse.get("recipient"):
                better["recipient"] = worse["recipient"]
            if rel == "acceptance" and "accepted_in_next_segment" not in better["flags"]:
                better["flags"].append("accepted_in_next_segment")
        if "merged_duplicate" not in better["flags"]:
            better["flags"].append("merged_duplicate")
        merged = better.setdefault("merged_from", [])
        merged.extend(worse.get("merged_from", []))
        merged.append({"quote": worse["evidence"]["quote"], "segment_ids": worse["evidence"]["segment_ids"], "relation": rel})
    return kept


_PLACEHOLDER_SUBJECT = {
    "fr": (re.compile(r"^\s*(?:le|la|l['’])\s*(?:speaker|owner|locuteur|locutrice|orateur|oratrice)\b\s*", re.I), "L'intervenant "),
    "en": (re.compile(r"^\s*the\s+(?:owner|speaker)\b\s*", re.I), "The speaker "),
}


def tidy_unknown_subject(items: list[dict], lang: str) -> None:
    """Models sometimes write a placeholder subject for an unknown owner ("Le speaker
    confirmera…", "L'owner demandera…"). Replace it by the plain word of the minutes
    language; the owner itself stays unknown."""
    rule = _PLACEHOLDER_SUBJECT.get(lang)
    if not rule:
        return
    pattern, word = rule
    for it in items:
        if it.get("kind") == "action" and not it.get("owner") and pattern.match(it.get("text") or ""):
            it["text"] = pattern.sub(word, it["text"], count=1)


def assign_ids(items: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {"decisions": [], "actions": [], "questions": []}
    prefix = {"decision": ("D", "decisions"), "action": ("A", "actions"), "question": ("Q", "questions")}
    for item in sorted(items, key=lambda it: it["evidence"]["t_start"]):
        p, key = prefix[item["kind"]]
        clean = {k: v for k, v in item.items() if k != "kind"}
        clean["id"] = f"{p}{len(out[key]) + 1}"
        clean["flags"] = list(dict.fromkeys(clean.get("flags", [])))
        out[key].append(clean)
    return out
