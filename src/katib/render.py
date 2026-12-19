"""Deterministic rendering: minutes Markdown, plain text, deterministic summary and
spoken brief (used when the model is unavailable or its output fails verification)."""

from __future__ import annotations

from datetime import date

from . import i18n
from .util import fmt_duration, fmt_ts, parse_iso

L = {
    "fr": {
        "date": "Date", "duration": "Durée", "languages": "Langues parlées", "status": "Statut",
        "draft": "Brouillon à relire", "reviewed": "Relu", "summary": "Résumé", "topics": "Thèmes",
        "decisions": "Décisions", "actions": "Actions", "questions": "Questions ouvertes",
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
        "decisions": "Decisions", "actions": "Action items", "questions": "Open questions",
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
        "decisions": "القرارات", "actions": "المهام", "questions": "أسئلة مفتوحة",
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

    lines += [f"## {lab['decisions']}", ""]
    decisions = minutes.get("decisions") or []
    if not decisions:
        lines += [lab["none_decisions"], ""]
    for i, d in enumerate(decisions, 1):
        ev = d["evidence"]
        who = f" — {ev['speaker']}" if ev.get("speaker") else ""
        lines += [f"{i}. **{d['text']}**", f"   > « {ev['quote']} »{who} [{fmt_ts(ev['t_start'])}]" if lang == "fr" else f"   > “{ev['quote']}”{who} [{fmt_ts(ev['t_start'])}]", ""]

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
            task = a["text"].replace("|", "\\|") + (f" ({'; '.join(extra)})" if extra else "")
            lines.append(f"| {i} | {task} | {owner} | {due} | {fmt_ts(a['evidence']['t_start'])} |")
        lines += ["", f"**{lab['evidence']}**", ""]
        for i, a in enumerate(actions, 1):
            ev = a["evidence"]
            who = f" — {ev['speaker']}" if ev.get("speaker") else ""
            q = f"« {ev['quote']} »" if lang == "fr" else f"“{ev['quote']}”"
            lines.append(f"{i}. {q}{who} [{fmt_ts(ev['t_start'])}]")
        lines.append("")

    lines += [f"## {lab['questions']}", ""]
    questions = minutes.get("open_questions") or []
    if not questions:
        lines += [lab["none_questions"], ""]
    for q in questions:
        ev = q["evidence"]
        quote = f"« {ev['quote']} »" if lang == "fr" else f"“{ev['quote']}”"
        lines += [f"- {q['text']}", f"  > {quote} [{fmt_ts(ev['t_start'])}]"]
    lines.append("")
    method = minutes.get("method")
    method_txt = lab.get(f"method_{method}", method or "")
    lines += ["---", f"_{lab['footer']} {lab['method']} : {method_txt}{' (' + minutes['model'] + ')' if minutes.get('model') else ''}._" if lang == "fr" else f"_{lab['footer']} {lab['method']}: {method_txt}{' (' + minutes['model'] + ')' if minutes.get('model') else ''}._", ""]
    return "\n".join(lines)


def deterministic_summary(notes: dict, lang: str) -> str:
    d, a, q = len(notes.get("decisions", [])), len(notes.get("actions", [])), len(notes.get("questions", []))
    if lang == "fr":
        parts = []
        if d:
            parts.append(f"{d} décision{'s' if d > 1 else ''} : " + " ; ".join(x["text"].rstrip(".") for x in notes["decisions"][:4]) + ".")
        else:
            parts.append("Aucune décision explicite n'a été relevée.")
        parts.append(f"{a} action{'s' if a > 1 else ''} et {q} question{'s' if q > 1 else ''} ouverte{'s' if q > 1 else ''} ont été relevées.")
        return " ".join(parts)
    if lang == "ar":
        return f"تم رصد {d} قرار(ات) و{a} مهمة و{q} سؤال مفتوح."
    parts = []
    if d:
        parts.append(f"{d} decision{'s' if d > 1 else ''}: " + "; ".join(x["text"].rstrip(".") for x in notes["decisions"][:4]) + ".")
    else:
        parts.append("No explicit decision was recorded.")
    parts.append(f"{a} action item{'s' if a != 1 else ''} and {q} open question{'s' if q != 1 else ''} were recorded.")
    return " ".join(parts)


def deterministic_brief(minutes: dict) -> str:
    lang = minutes.get("output_language") or "fr"
    title = minutes.get("title") or ""
    decisions = minutes.get("decisions") or []
    actions = minutes.get("action_items") or []
    questions = minutes.get("open_questions") or []
    if lang == "fr":
        out = [f"Voici le résumé de la réunion {title}."]
        if decisions:
            out.append("Décisions : " + " ".join(d["text"].rstrip(".") + "." for d in decisions))
        else:
            out.append("Aucune décision n'a été enregistrée.")
        if actions:
            out.append(f"{len(actions)} action{'s' if len(actions) > 1 else ''} à suivre.")
            for a in actions:
                who = a["owner"] if a.get("owner") else "Responsable non précisé"
                when = f", pour le {human_date(a['due'], 'fr').rsplit(' ', 1)[0]}" if a.get("due") else ""
                out.append(f"{who} : {a['text'].rstrip('.')}{when}.")
        else:
            out.append("Aucune action n'a été enregistrée.")
        if questions:
            out.append("Questions ouvertes : " + " ".join(q["text"].rstrip(".?") + "." for q in questions))
        out.append("Ce compte rendu est un brouillon à relire.")
        return " ".join(out)
    if lang == "ar":
        out = [f"هذا ملخص اجتماع {title}."]
        out += [d["text"] for d in decisions]
        for a in actions:
            who = a["owner"] if a.get("owner") else "المسؤول غير محدد"
            out.append(f"{who}: {a['text']}")
        out += [q["text"] for q in questions]
        out.append("هذا المحضر مسودة للمراجعة.")
        return " ".join(out)
    out = [f"Here is your briefing for {title}."]
    if decisions:
        out.append("Decisions: " + " ".join(d["text"].rstrip(".") + "." for d in decisions))
    else:
        out.append("No decisions were recorded.")
    if actions:
        out.append(f"{len(actions)} action item{'s' if len(actions) != 1 else ''}.")
        for a in actions:
            who = a["owner"] if a.get("owner") else "Owner not stated"
            when = f", due {human_date(a['due'], 'en').rsplit(',', 1)[0]}" if a.get("due") else ""
            out.append(f"{who}: {a['text'].rstrip('.')}{when}.")
    else:
        out.append("No action items were recorded.")
    if questions:
        out.append("Open questions: " + " ".join(q["text"].rstrip(".?") + "?" for q in questions))
    out.append("These minutes are a draft to review.")
    return " ".join(out)


def render_plain_text(minutes: dict) -> str:
    """Plain text without Markdown (TXT export)."""
    md = render_minutes_markdown(minutes)
    out = []
    for line in md.splitlines():
        line = line.replace("**", "").replace("`", "").replace("_", "")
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
