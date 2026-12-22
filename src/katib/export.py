"""Exports of the minutes: Markdown, plain text, WhatsApp text, DOCX, PDF, JSON, and the
spoken brief as OGG/Opus (voice note)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import i18n
from .i18n import LocalizedError
from .audio import encode_ogg
from .render import human_date, labels, quoted, render_minutes_markdown, render_plain_text, render_whatsapp
from .util import IS_WINDOWS, fmt_ts

FORMATS = {
    "md": ("text/markdown; charset=utf-8", "md"),
    "txt": ("text/plain; charset=utf-8", "txt"),
    "whatsapp": ("text/plain; charset=utf-8", "txt"),
    "json": ("application/json", "json"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
    "pdf": ("application/pdf", "pdf"),
    "ogg": ("audio/ogg", "ogg"),
}
_FONT_CANDIDATES = [  # (regular, bold); Arial / Segoe UI / Tahoma also cover Arabic
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/TTF/DejaVuSans.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
    ("/usr/share/fonts/noto/NotoSans-Regular.ttf", "/usr/share/fonts/noto/NotoSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/freefont/FreeSans.ttf", "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf"),
]
_WINDOWS_FONTS = [("arial.ttf", "arialbd.ttf"), ("segoeui.ttf", "segoeuib.ttf"), ("tahoma.ttf", "tahomabd.ttf")]


class ExportError(LocalizedError):
    pass


_ARABIC = re.compile(r"[\u0600-\u06ff]")


def export_text(minutes: dict, fmt: str) -> str:
    if fmt == "md":
        return render_minutes_markdown(minutes)
    if fmt == "txt":
        return render_plain_text(minutes)
    if fmt == "whatsapp":
        return render_whatsapp(minutes)
    if fmt == "json":
        return json.dumps(minutes, ensure_ascii=False, indent=2)
    raise ExportError("err.export_text_format", format=fmt)


def export_docx(minutes: dict, dst: Path) -> Path:
    try:
        from docx import Document
        from docx.shared import Pt
    except ImportError as exc:
        raise ExportError("err.docx_missing") from exc
    lang = minutes.get("output_language") or "fr"
    lab = labels(lang)
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    doc.add_heading(minutes.get("title") or "", level=0)
    meta = []
    if minutes.get("started_at"):
        meta.append(human_date(minutes["started_at"][:10], lang))
    meta.append(lab["reviewed"] if minutes.get("status") == "reviewed" else lab["draft"])
    doc.add_paragraph(" · ".join(meta))
    for w in minutes.get("warnings") or []:
        doc.add_paragraph(i18n.render(w, lang if lang in ("en", "fr") else None), style="Intense Quote")
    doc.add_heading(lab["summary"], level=1)
    doc.add_paragraph(minutes.get("summary") or "")
    if minutes.get("topics"):
        doc.add_heading(lab["topics"], level=1)
        for t in minutes["topics"]:
            p = doc.add_paragraph(style="List Number")
            p.add_run(t["title"]).bold = True
            p.add_run(f"  ({fmt_ts(t['t_start'])}–{fmt_ts(t['t_end'])})")
            if t.get("summary"):
                p.add_run(" — " + t["summary"])
    if minutes.get("key_points"):
        doc.add_heading(lab["key_points"], level=1)
        for k in minutes["key_points"]:
            doc.add_paragraph(f"{k['text']} [{fmt_ts(k['evidence']['t_start'])}]", style="List Bullet")
    doc.add_heading(lab["decisions"], level=1)
    if not minutes.get("decisions"):
        doc.add_paragraph(lab["none_decisions"])
    for d in minutes.get("decisions") or []:
        p = doc.add_paragraph(style="List Number")
        p.add_run(d["text"]).bold = True
        p.add_run(_doubt(d, lab))
        q = doc.add_paragraph(_source(d, lang), style="Quote")
        q.paragraph_format.left_indent = Pt(18)
    doc.add_heading(lab["actions"], level=1)
    actions = minutes.get("action_items") or []
    if not actions:
        doc.add_paragraph(lab["none_actions"])
    else:
        table = doc.add_table(rows=1, cols=4)
        table.style = "Light Grid Accent 1"
        for cell, text in zip(table.rows[0].cells, ("#", lab["task"], lab["owner"], lab["due"])):
            cell.text = text
        for i, a in enumerate(actions, 1):
            row = table.add_row().cells
            row[0].text = str(i)
            row[1].text = f"{a['text']}{_doubt(a, lab)}\n{_source(a, lang)}"
            row[2].text = a.get("owner") or lab["unknown"]
            row[3].text = human_date(a["due"], lang) if a.get("due") else (a.get("due_text") or "—")
    doc.add_heading(lab["questions"], level=1)
    if not minutes.get("open_questions"):
        doc.add_paragraph(lab["none_questions"])
    for q in minutes.get("open_questions") or []:
        doc.add_paragraph(q["text"], style="List Bullet")
    doc.add_paragraph(lab["footer"]).italic = True
    if lang == "ar":
        _right_to_left(doc)
    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst))
    return dst


def _font_candidates() -> list[tuple[str, str]]:
    cands = list(_FONT_CANDIDATES)
    if IS_WINDOWS:
        fonts = Path(os.environ.get("WINDIR") or r"C:\Windows") / "Fonts"
        cands = [(str(fonts / r), str(fonts / b)) for r, b in _WINDOWS_FONTS] + cands
    return cands


def _pdf_font() -> tuple[str, str] | None:
    """(regular, bold) TrueType files for the PDF; bold falls back to regular."""
    for regular, bold in _font_candidates():
        if Path(regular).exists():
            return regular, (bold if Path(bold).exists() else regular)
    return None


def _source(item: dict, lang: str) -> str:
    return f"{quoted(item['evidence']['quote'], lang)} [{fmt_ts(item['evidence']['t_start'])}]"


def _doubt(item: dict, lab: dict) -> str:
    return f" ({lab['to_check']})" if item.get("confidence") == "low" else ""


def _right_to_left(doc) -> None:
    from docx.oxml import OxmlElement

    cells = [p for t in doc.tables for row in t.rows for c in row.cells for p in c.paragraphs]
    for p in [*doc.paragraphs, *cells]:
        p._p.get_or_add_pPr().append(OxmlElement("w:bidi"))


def export_pdf(minutes: dict, dst: Path) -> Path:
    try:
        from fpdf import FPDF
    except ImportError as exc:
        raise ExportError("err.pdf_missing") from exc
    lang = minutes.get("output_language") or "fr"
    lab = labels(lang)
    font = _pdf_font()
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()
    if font:
        pdf.add_font("Body", "", font[0])
        pdf.add_font("Body", "B", font[1])
        family = "Body"
        if _ARABIC.search(json.dumps(minutes, ensure_ascii=False)):
            # Arabic letters have to be joined and set from right to left, in quotes too.
            try:
                pdf.set_text_shaping(True)
            except Exception:  # noqa: BLE001 - shaping needs uharfbuzz
                raise ExportError("err.pdf_arabic") from None
    else:
        family = "Helvetica"

    def safe(text: str) -> str:
        if font:
            return text
        return text.encode("latin-1", "replace").decode("latin-1")

    width = pdf.w - pdf.l_margin - pdf.r_margin

    def heading(text: str, size: int = 14) -> None:
        pdf.ln(3)
        pdf.set_font(family, "B", size)
        pdf.multi_cell(width, 7, safe(text))
        pdf.set_font(family, "", 10.5)

    def para(text: str, indent: float = 0) -> None:
        pdf.set_x(pdf.l_margin + indent)
        pdf.multi_cell(width - indent, 5.4, safe(text))

    pdf.set_font(family, "B", 18)
    pdf.multi_cell(width, 9, safe(minutes.get("title") or ""))
    pdf.set_font(family, "", 10)
    meta = []
    if minutes.get("started_at"):
        meta.append(human_date(minutes["started_at"][:10], lang))
    meta.append(lab["reviewed"] if minutes.get("status") == "reviewed" else lab["draft"])
    para(" · ".join(meta))
    for w in minutes.get("warnings") or []:
        para("! " + i18n.render(w, lang if lang in ("en", "fr") else None))
    heading(lab["summary"])
    para(minutes.get("summary") or "")
    if minutes.get("topics"):
        heading(lab["topics"])
        for i, t in enumerate(minutes["topics"], 1):
            para(f"{i}. {t['title']} ({fmt_ts(t['t_start'])}–{fmt_ts(t['t_end'])})" + (f" — {t['summary']}" if t.get("summary") else ""))
    if minutes.get("key_points"):
        heading(lab["key_points"])
        for k in minutes["key_points"]:
            para(f"- {k['text']} [{fmt_ts(k['evidence']['t_start'])}]")
    heading(lab["decisions"])
    if not minutes.get("decisions"):
        para(lab["none_decisions"])
    for i, d in enumerate(minutes.get("decisions") or [], 1):
        para(f"{i}. {d['text']}{_doubt(d, lab)}")
        para(_source(d, lang), indent=6)
    heading(lab["actions"])
    if not minutes.get("action_items"):
        para(lab["none_actions"])
    for i, a in enumerate(minutes.get("action_items") or [], 1):
        due = human_date(a["due"], lang) if a.get("due") else (a.get("due_text") or "—")
        para(f"{i}. {a['text']}{_doubt(a, lab)}")
        para(f"{lab['owner']}: {a.get('owner') or lab['unknown']} · {lab['due']}: {due}", indent=6)
        para(_source(a, lang), indent=6)
    heading(lab["questions"])
    if not minutes.get("open_questions"):
        para(lab["none_questions"])
    for q in minutes.get("open_questions") or []:
        para(f"- {q['text']}")
    pdf.ln(4)
    pdf.set_font(family, "", 8.5)
    para(lab["footer"])
    dst.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(dst))
    return dst


def export_brief_ogg(brief_wav: Path, dst: Path) -> Path:
    if not brief_wav.exists():
        raise ExportError("err.no_brief_audio")
    return encode_ogg(brief_wav, dst)
