"""Deterministic rendering: minutes Markdown, plain text, deterministic summary and
spoken brief (used when the model is unavailable or its output fails verification)."""

from __future__ import annotations

import re
from datetime import date

from . import i18n
from .textnorm import content_tokens, fold
from .util import fmt_duration, fmt_ts, parse_iso

L = {
    "fr": {
        "date": "Date", "duration": "Durée", "languages": "Langues parlées", "status": "Statut",
        "draft": "Brouillon à relire", "reviewed": "Relu", "summary": "Résumé", "topics": "Thèmes",
        "key_points": "Points clés", "to_check": "à confirmer", "decisions": "Décisions", "actions": "Actions", "questions": "Questions ouvertes",
        "task": "Tâche", "owner": "Responsable", "due": "Échéance", "source": "Source",
        "none_decisions": "Aucune décision enregistrée.", "none_actions": "Aucune action enregistrée.",
        "none_questions": "Aucune question ouverte.", "unknown": "non précisé", "evidence": "Preuves",
        "footer": "Généré localement par Katib. Brouillon : vérifiez les responsables et les échéances avant de diffuser.",
        "method_llm": "modèle", "method_rules": "règles (sans modèle)", "method_mixed": "modèle + règles",
        "method": "Méthode", "requested_by": "demandé par", "recipient": "pour", "participants": "Participants",
        "warnings": "Avertissements", "agenda": "Ordre du jour",
    },
    "en": {
        "date": "Date", "duration": "Duration", "languages": "Spoken languages", "status": "Status",
        "draft": "Draft, to review", "reviewed": "Reviewed", "summary": "Summary", "topics": "Topics",
        "key_points": "Key points", "to_check": "to be confirmed", "decisions": "Decisions", "actions": "Action items", "questions": "Open questions",
        "task": "Task", "owner": "Owner", "due": "Due", "source": "Source",
        "none_decisions": "No decisions were recorded.", "none_actions": "No action items were recorded.",
        "none_questions": "No open questions.", "unknown": "not stated", "evidence": "Evidence",
        "footer": "Generated locally by Katib. Draft: check owners and deadlines before sharing.",
        "method_llm": "model", "method_rules": "rules (no model)", "method_mixed": "model + rules",
        "method": "Method", "requested_by": "requested by", "recipient": "for", "participants": "Participants",
        "warnings": "Warnings", "agenda": "Agenda",
    },
    "ar": {
        "date": "التاريخ", "duration": "المدة", "languages": "اللغات المستعملة", "status": "الحالة",
        "draft": "مسودة للمراجعة", "reviewed": "تمت المراجعة", "summary": "الملخص", "topics": "المواضيع",
        "key_points": "أهم النقاط", "to_check": "للتأكيد", "decisions": "القرارات", "actions": "المهام", "questions": "أسئلة مفتوحة",
        "task": "المهمة", "owner": "المسؤول", "due": "الأجل", "source": "المصدر",
        "none_decisions": "لا توجد قرارات مسجلة.", "none_actions": "لا توجد مهام مسجلة.",
        "none_questions": "لا توجد أسئلة مفتوحة.", "unknown": "غير محدد", "evidence": "الأدلة",
        "footer": "أُنتج محليًا بواسطة كاتب. مسودة: تحقق من المسؤولين والآجال قبل النشر.",
        "method_llm": "نموذج", "method_rules": "قواعد", "method_mixed": "نموذج وقواعد",
        "method": "الطريقة", "requested_by": "بطلب من", "recipient": "إلى", "participants": "المشاركون",
        "warnings": "تنبيهات", "agenda": "جدول الأعمال",
    },
}
LANG_NAMES = {
    "fr": {"en": "anglais", "fr": "français", "aeb": "darija tunisienne", "ar": "arabe"},
    "en": {"en": "English", "fr": "French", "aeb": "Tunisian Darija", "ar": "Arabic"},
    "ar": {"en": "الإنجليزية", "fr": "الفرنسية", "aeb": "الدارجة التونسية", "ar": "العربية"},
}
MONTHS = {
    "fr": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"],
    "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
    "ar": ["جانفي", "فيفري", "مارس", "أفريل", "ماي", "جوان", "جويلية", "أوت", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"],
}


def labels(lang: str) -> dict:
    return L.get(lang, L["en"])


def human_date(iso: str | None, lang: str) -> str:
    if not iso:
        return ""
    try:
        d = date.fromisoformat(iso[:10])
    except ValueError:
        return iso
    months = MONTHS.get(lang, MONTHS["en"])
    if lang == "en":
        return f"{months[d.month - 1]} {d.day}, {d.year}"
    return f"{d.day} {months[d.month - 1]} {d.year}"


def _meeting_datetime(minutes: dict, lang: str) -> str:
    dt = parse_iso(minutes.get("started_at"))
    if not dt:
        return ""
    return f"{human_date(dt.date().isoformat(), lang)} {dt.strftime('%H:%M')}"


def owner_label(item: dict, lang: str) -> str:
    lab = labels(lang)
    owner = item.get("owner")
    return owner if owner else lab["unknown"]


def render_minutes_markdown(minutes: dict) -> str:
    lang = minutes.get("output_language") or "fr"
    lab = labels(lang)
    names = LANG_NAMES.get(lang, LANG_NAMES["en"])
    lines = [f"# {minutes.get('title') or minutes.get('meeting_id')}", ""]
    meta_bits = []
    when = _meeting_datetime(minutes, lang)
    if when:
        meta_bits.append(f"**{lab['date']} :** {when}" if lang == "fr" else f"**{lab['date']}:** {when}")
    if minutes.get("duration_s"):
        meta_bits.append(f"**{lab['duration']} :** {fmt_duration(minutes['duration_s'], lang)}" if lang == "fr" else f"**{lab['duration']}:** {fmt_duration(minutes['duration_s'], lang)}")
    spoken = [names.get(x, x) for x in minutes.get("spoken_languages") or []]
    if spoken:
        meta_bits.append((f"**{lab['languages']} :** " if lang == "fr" else f"**{lab['languages']}:** ") + ", ".join(spoken))
    status = lab["reviewed"] if minutes.get("status") == "reviewed" else lab["draft"]
    meta_bits.append((f"**{lab['status']} :** " if lang == "fr" else f"**{lab['status']}:** ") + status)
    lines.append(" · ".join(meta_bits))
    lines.append("")
    participants = [p.get("name") for p in minutes.get("participants") or [] if p.get("name")]
    if participants:
        lines += [f"**{lab['participants']}{' :' if lang == 'fr' else ':'}** " + ", ".join(participants), ""]
    if minutes.get("agenda"):
        lines += [f"**{lab['agenda']}{' :' if lang == 'fr' else ':'}** {minutes['agenda']}", ""]
    warnings = minutes.get("warnings") or []
    if warnings:
        lines.append(f"> **{lab['warnings']}**")
        lines += [f"> - {i18n.render(w, lang if lang in ('en', 'fr') else None)}" for w in warnings]
        lines.append("")

    lines += [f"## {lab['summary']}", "", minutes.get("summary") or "", ""]

    topics = minutes.get("topics") or []
    if topics:
        lines += [f"## {lab['topics']}", ""]
        for i, t in enumerate(topics, 1):
            lines.append(f"### {i}. {t['title']}  `{fmt_ts(t.get('t_start'))}–{fmt_ts(t.get('t_end'))}`")
            if t.get("summary"):
                lines += ["", t["summary"]]
            lines.append("")

    points = minutes.get("key_points") or []
    if points:
        lines += [f"## {lab['key_points']}", ""]
        lines += [f"- {p['text']} [{fmt_ts(p['evidence']['t_start'])}]" for p in points]
        lines.append("")

    lines += [f"## {lab['decisions']}", ""]
    decisions = minutes.get("decisions") or []
    if not decisions:
        lines += [lab["none_decisions"], ""]
    for i, d in enumerate(decisions, 1):
        ev = d["evidence"]
        who = f" — {ev['speaker']}" if ev.get("speaker") else ""
        doubt = f" _({lab['to_check']})_" if d.get("confidence") == "low" else ""
        lines += [f"{i}. **{d['text']}**{doubt}", f"   > {quoted(ev['quote'], lang)}{who} [{fmt_ts(ev['t_start'])}]", ""]

    lines += [f"## {lab['actions']}", ""]
    actions = minutes.get("action_items") or []
    if not actions:
        lines += [lab["none_actions"], ""]
    else:
        lines += [f"| # | {lab['task']} | {lab['owner']} | {lab['due']} | {lab['source']} |", "|---|---|---|---|---|"]
        for i, a in enumerate(actions, 1):
            due = human_date(a["due"], lang) if a.get("due") else (a.get("due_text") or "—")
            owner = owner_label(a, lang)
            extra = []
            if a.get("requested_by"):
                extra.append(f"{lab['requested_by']} {a['requested_by']}")
            if a.get("recipient"):
                extra.append(f"{lab['recipient']} {a['recipient']}")
            if a.get("confidence") == "low":
                extra.append(lab["to_check"])
            task = a["text"].replace("|", "\\|") + (f" ({'; '.join(extra)})" if extra else "")
            lines.append(f"| {i} | {task} | {owner} | {due} | {fmt_ts(a['evidence']['t_start'])} |")
        lines += ["", f"**{lab['evidence']}**", ""]
        for i, a in enumerate(actions, 1):
            ev = a["evidence"]
            who = f" — {ev['speaker']}" if ev.get("speaker") else ""
            q = quoted(ev["quote"], lang)
            lines.append(f"{i}. {q}{who} [{fmt_ts(ev['t_start'])}]")
        lines.append("")

    lines += [f"## {lab['questions']}", ""]
    questions = minutes.get("open_questions") or []
    if not questions:
        lines += [lab["none_questions"], ""]
    for q in questions:
        ev = q["evidence"]
        quote = quoted(ev["quote"], lang)
        lines += [f"- {q['text']}", f"  > {quote} [{fmt_ts(ev['t_start'])}]"]
    lines.append("")
    method = minutes.get("method")
    method_txt = lab.get(f"method_{method}", method or "")
    lines += ["---", f"_{lab['footer']} {lab['method']} : {method_txt}{' (' + minutes['model'] + ')' if minutes.get('model') else ''}._" if lang == "fr" else f"_{lab['footer']} {lab['method']}: {method_txt}{' (' + minutes['model'] + ')' if minutes.get('model') else ''}._", ""]
    return "\n".join(lines)


SHORT_WORDS = 30  # a recording this short is quoted instead of summarised


def quoted(quote: str, lang: str) -> str:
    """The quotation marks of the language of the document."""
    return f"« {quote} »" if lang == "fr" else f"“{quote}”"


def _sentence(text: str) -> str:
    text = (text or "").strip().rstrip(".;,")
    return text if text[-1:] in "?!؟…" else text + "."


def deterministic_summary(notes: dict, lang: str, segments: list[dict] | None = None) -> str:
    """Summary written by code: decisions and key points as they were verified, or an honest
    statement that nothing was found."""
    decisions = [x["text"] for x in notes.get("decisions", [])[:4]]
    points = [x["text"] for x in (notes.get("key_points") or [])[:4]]
    a, q = len(notes.get("actions", [])), len(notes.get("questions", []))
    said = " ".join((s.get("text") or "").strip() for s in segments or []).strip()
    short = said if said and len(said.split()) <= SHORT_WORDS else ""
    empty = not (decisions or points or a or q)
    listed = " ".join(_sentence(p) for p in points)
    if lang == "ar":
        if empty:
            return f"تسجيل قصير جدًا: «{short}»" if short else "لم يتم رصد أي قرار أو مهمة أو سؤال مفتوح في هذا التسجيل."
        return " ".join([listed, " ".join(_sentence(d) for d in decisions), f"تم رصد {len(notes.get('decisions', []))} قرار(ات) و{a} مهمة و{q} سؤال مفتوح."]).strip()
    fr = lang == "fr"
    if empty:
        if short:
            return f"Enregistrement très court : « {short} »" if fr else f"Very short recording: “{short}”"
        return (
            "Aucune décision, action ou question ouverte n'a été relevée dans cet enregistrement."
            if fr
            else "No decision, action item or open question was found in this recording."
        )
    parts = [listed] if listed else []
    if decisions:
        head = ("Décision : " if len(decisions) == 1 else "Décisions : ") if fr else ("Decision: " if len(decisions) == 1 else "Decisions: ")
        parts.append(head + " ".join(_sentence(d) for d in decisions))
    else:
        parts.append("Aucune décision explicite n'a été relevée." if fr else "No explicit decision was recorded.")
    if a or q:
        if fr:
            counts = [f"{a} action{'s' if a > 1 else ''}"] * bool(a) + [f"{q} question{'s' if q > 1 else ''} ouverte{'s' if q > 1 else ''}"] * bool(q)
            parts.append("À suivre : " + " et ".join(counts) + ".")
        else:
            counts = [f"{a} action item{'s' if a != 1 else ''}"] * bool(a) + [f"{q} open question{'s' if q != 1 else ''}"] * bool(q)
            parts.append("To follow: " + " and ".join(counts) + ".")
    return " ".join(parts)


BRIEF_MAX_ACTIONS = 8
# Titles Katib gives by itself: not worth reading aloud.
_AUTO_TITLE = re.compile(r"^\s*(live recording|enregistrement( en direct| du\b.*)?|recording( of\b.*)?|microphone recording|untitled.*|r[ée]union sans titre)\s*$", re.I)


def _spoken_date(iso: str | None, lang: str, *, year: bool = False) -> str:
    """"5 décembre" / "December 5" (the year is not read for a deadline)."""
    text = human_date(iso, lang)
    if year or not text:
        return text
    return text.rsplit(",", 1)[0] if lang == "en" else text.rsplit(" ", 1)[0]


def _covers(whole: str, part: str) -> bool:
    """True when ``part`` is already said in ``whole``."""
    a, b = content_tokens(part), content_tokens(whole)
    return bool(a) and len(a & b) / len(a) >= 0.7


def compose_brief(minutes: dict) -> str:
    """The text read aloud. It only restates the minutes (already verified, and corrected by
    the reader when edited), so it cannot contain a task or a name that is not there."""
    lang = minutes.get("output_language") or "fr"
    if lang not in ("fr", "en", "ar"):
        lang = "en"
    w = {
        "fr": {
            "open": "Résumé de la réunion{title}{date}.", "titled": " « {t} »", "dated": " du {d}",
            "decision": "Décision prise :", "decisions": "Décisions prises :",
            "action": "Une action à suivre.", "actions": "{n} actions à suivre.",
            "no_owner": "Responsable non précisé", "due": ", pour le {d}", "sep": " : ",
            "more": "Et {n} autres actions, à lire dans le compte rendu.", "more1": "Et une autre action, à lire dans le compte rendu.",
            "question": "Question restée ouverte :", "questions": "Questions restées ouvertes :",
            "nothing": "Aucune décision ni action n'a été relevée.", "check": ", à confirmer", "end": "Ce compte rendu est un brouillon à relire.",
        },
        "en": {
            "open": "Summary of the meeting{title}{date}.", "titled": " “{t}”", "dated": " of {d}",
            "decision": "Decision made:", "decisions": "Decisions made:",
            "action": "One action to follow.", "actions": "{n} actions to follow.",
            "no_owner": "Owner not stated", "due": ", due {d}", "sep": ": ",
            "more": "And {n} more actions, listed in the minutes.", "more1": "And one more action, listed in the minutes.",
            "question": "Question left open:", "questions": "Questions left open:",
            "nothing": "No decision or action was found.", "check": ", to be confirmed", "end": "These minutes are a draft to review.",
        },
        "ar": {
            "open": "ملخص الاجتماع{title}{date}.", "titled": " «{t}»", "dated": " بتاريخ {d}",
            "decision": "القرار:", "decisions": "القرارات:",
            "action": "مهمة واحدة للمتابعة.", "actions": "{n} مهام للمتابعة.",
            "no_owner": "المسؤول غير محدد", "due": "، قبل {d}", "sep": ": ",
            "more": "و{n} مهام أخرى في المحضر.", "more1": "ومهمة أخرى في المحضر.",
            "question": "سؤال مفتوح:", "questions": "أسئلة مفتوحة:",
            "nothing": "لم يتم رصد أي قرار أو مهمة.", "check": "، للتأكيد", "end": "هذا المحضر مسودة للمراجعة.",
        },
    }[lang]
    title = (minutes.get("title") or "").strip()
    dt = parse_iso(minutes.get("started_at"))
    out = [
        w["open"].format(
            title="" if not title or _AUTO_TITLE.match(title) else w["titled"].format(t=title),
            date=w["dated"].format(d=human_date(dt.date().isoformat(), lang)) if dt else "",
        )
    ]
    summary = (minutes.get("summary") or "").strip()
    decisions = minutes.get("decisions") or []
    actions = [a for a in minutes.get("action_items") or [] if a.get("status") != "done"]
    questions = minutes.get("open_questions") or []
    if summary:
        out.append(_sentence(summary) if summary[-1:] not in "»”" else summary)

    def doubt(item: dict) -> str:
        return w["check"] if item.get("confidence") == "low" and "edited_by_user" not in (item.get("flags") or []) else ""

    to_say = [d["text"].rstrip(". ") + doubt(d) for d in decisions if not _covers(summary, d["text"])]
    if to_say:
        out.append(w["decision" if len(to_say) == 1 else "decisions"])
        out += [_sentence(t) for t in to_say]
    if actions:
        out.append(w["action"] if len(actions) == 1 else w["actions"].format(n=len(actions)))
        for a in actions[:BRIEF_MAX_ACTIONS]:
            owner, text = a.get("owner"), (a.get("text") or "").strip().rstrip(".?!؟ ")
            due = _spoken_date(a.get("due"), lang) if a.get("due") else ""
            when = w["due"].format(d=due) if due and not _covers(text, due) else ""
            if owner and fold(owner) in fold(text):
                who = ""  # "Sami réservera la salle" already names Sami
            else:
                who = (owner or w["no_owner"]) + w["sep"]
            out.append(_sentence(f"{who}{text}{when}{doubt(a)}"))
        rest = len(actions) - BRIEF_MAX_ACTIONS
        if rest > 0:
            out.append(w["more1"] if rest == 1 else w["more"].format(n=rest))
    if questions:
        out.append(w["question" if len(questions) == 1 else "questions"])
        out += [_sentence(q["text"]) for q in questions[:BRIEF_MAX_ACTIONS]]
    if not decisions and not actions and not questions and minutes.get("key_points") and not re.search(r"\b(aucune? d[ée]cision|no (explicit )?decision)", summary, re.I):
        out.append(w["nothing"])
    out.append(w["end"])
    return " ".join(out)


def render_plain_text(minutes: dict) -> str:
    """Plain text without Markdown (TXT export)."""
    md = render_minutes_markdown(minutes)
    out = []
    for line in md.splitlines():
        line = line.replace("**", "").replace("`", "")
        if line.startswith("_") and line.endswith("_"):
            line = line.strip("_")  # the italic footer; other underscores are part of the text
        if line.startswith("#"):
            line = line.lstrip("#").strip().upper()
        if line.startswith("|---"):
            continue
        out.append(line)
    return "\n".join(out)


def render_whatsapp(minutes: dict) -> str:
    """Compact text for WhatsApp (*bold*, short lines, no tables)."""
    lang = minutes.get("output_language") or "fr"
    lab = labels(lang)
    lines = [f"*{minutes.get('title')}*"]
    when = _meeting_datetime(minutes, lang)
    if when:
        lines.append(when)
    lines += ["", f"*{lab['summary']}*", minutes.get("summary") or ""]
    if minutes.get("decisions"):
        lines += ["", f"*{lab['decisions']}*"] + [f"• {d['text']}" for d in minutes["decisions"]]
    if minutes.get("action_items"):
        lines += ["", f"*{lab['actions']}*"]
        for a in minutes["action_items"]:
            due = f" ({human_date(a['due'], lang)})" if a.get("due") else ""
            lines.append(f"• {owner_label(a, lang)} : {a['text']}{due}" if lang == "fr" else f"• {owner_label(a, lang)}: {a['text']}{due}")
    if minutes.get("open_questions"):
        lines += ["", f"*{lab['questions']}*"] + [f"• {q['text']}" for q in minutes["open_questions"]]
    lines += ["", f"_{lab['draft']}_"]
    return "\n".join(lines)
