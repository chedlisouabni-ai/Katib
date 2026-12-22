"""Draws the report's diagrams and charts as SVG files (../diagrams)."""
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "diagrams"
NAVY, INK, GREY, LINE, PALE, ACC = "#000000", "#000000", "#000000", "#000000", "#FFFFFF", "#000000"
FONT = "Carlito, Calibri, Arial, sans-serif"


def text(x, y, s, size=15, fill=INK, weight=400, anchor="middle", extra=""):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" text-anchor="{anchor}" {extra}>{s}</text>'


def box(x, y, w, h, title, lines=(), ai=False):
    fill, stroke, tc, lc = (NAVY, NAVY, "#fff", "#FFFFFF") if ai else ("#fff", "#000000", INK, GREY)
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="7" fill="{fill}" stroke="{stroke}" stroke-width="1.4"/>']
    top = y + h / 2 - (len(lines) * 17) / 2 + 5
    out.append(text(x + w / 2, top, title, 15.5, tc, 700))
    out += [text(x + w / 2, top + 18 + i * 17, l, 13.5, lc) for i, l in enumerate(lines)]
    return "".join(out)


def arrow(*pts, both=False):
    d = "M" + " L".join(f"{x},{y}" for x, y in pts)
    start = ' marker-start="url(#b)"' if both else ""
    return f'<path d="{d}" fill="none" stroke="{ACC}" stroke-width="2" marker-end="url(#a)"{start}/>'


def svg(name, w, h, body):
    defs = (f'<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{ACC}"/></marker>'
            f'<marker id="b" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto"><path d="M10,0 L0,5 L10,10 z" fill="{ACC}"/></marker></defs>')
    (OUT / name).write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" font-family="{FONT}"><rect width="{w}" height="{h}" fill="#fff"/>{defs}{"".join(body)}</svg>', encoding="utf-8")


def band(x, y, w, h, label):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="9" fill="{PALE}" stroke="#000000"/>' + text(x + 14, y + 21, label, 13.5, NAVY, 700, "start")


def architecture():
    b = [f'<rect x="6" y="6" width="1048" height="566" rx="12" fill="none" stroke="{NAVY}" stroke-width="1.6" stroke-dasharray="7 5"/>',
         text(24, 30, "The user’s computer: no network access while a meeting is processed", 14.5, NAVY, 700, "start"),
         f'<rect x="770" y="18" width="16" height="14" rx="3" fill="{NAVY}"/>', text(792, 30, "AI model", 13.5, INK, 400, "start"),
         '<rect x="866" y="18" width="16" height="14" rx="3" fill="#fff" stroke="#000000" stroke-width="1.4"/>', text(888, 30, "Conventional software", 13.5, INK, 400, "start")]
    b.append(box(24, 42, 1012, 48, "User interface: React and Vite, in the browser", ["record or import   ·   follow progress   ·   review and correct   ·   listen   ·   ask questions   ·   export"]))
    b.append(box(24, 124, 1012, 50, "Application server: FastAPI", ["job queue   ·   live progress   ·   meeting library   ·   exports (Word, PDF, Markdown, text, JSON)"]))
    b.append(arrow((530, 91), (530, 123), both=True))
    # main path
    b.append(band(24, 202, 1012, 130, "Main path: from recording to minutes"))
    xs, w = [38, 205, 372, 539, 706, 873], 149
    items = [("Audio conversion", ["FFmpeg", "16 kHz mono"], False), ("Speech recognition", ["faster-whisper", "large-v3-turbo"], True),
             ("Speaker grouping", ["WeSpeaker voiceprints", "+ clustering"], True), ("Extraction", ["Qwen2.5 7B (Ollama)", "+ commitment rules"], True),
             ("Verification", ["quotes, times, owners,", "deadlines"], False), ("Summary writing", ["Qwen2.5 7B, then", "facts re-checked"], True)]
    for x, (t, l, ai) in zip(xs, items):
        b.append(box(x, 234, w, 84, t, l, ai))
    b += [arrow((x + w + 1, 276), (x + 166, 276)) for x in xs[:-1]]
    b.append(arrow((530, 176), (530, 201)))
    # storage
    b.append(box(24, 360, 1012, 46, "Local storage: SQLite index and one folder of files per meeting", ["recording   ·   transcript   ·   verified notes   ·   minutes   ·   audio summary"]))
    b.append(arrow((947, 320), (947, 358)))
    # secondary paths
    b.append(band(24, 434, 390, 122, "Audio summary path"))
    b.append(box(38, 466, 158, 76, "Script", ["composed by code", "from the minutes"]))
    b.append(box(242, 466, 158, 76, "Speech synthesis", ["Kokoro-82M", "English, French"], True))
    b.append(arrow((197, 504), (240, 504)))
    b.append(band(430, 434, 606, 122, "Question-answering path"))
    for x, t, l, ai in [(444, "Passage search", ["BM25 ranking of", "transcript segments"], False), (645, "Answer", ["Qwen2.5 7B reads", "passages and minutes"], True), (846, "Source check", ["cited answer, or the", "passages alone"], False)]:
        b.append(box(x, 466, 176 if x > 800 else 158, 76, t, l, ai))
    b += [arrow((603, 504), (643, 504)), arrow((804, 504), (844, 504)), arrow((219, 408), (219, 433)), arrow((733, 408), (733, 433))]
    svg("architecture.svg", 1060, 578, b)


def workflow():
    steps = [("1  Capture", ["record live or", "import a file"]), ("2  Transcribe", ["words, times,", "voices"]), ("3  Analyse", ["decisions, actions,", "open questions"]), ("4  Verify", ["quote found in the", "transcript, or rejected"]), ("5  Review", ["the user corrects", "and approves"])]
    b, w = [], 158
    for i, (t, l) in enumerate(steps):
        x = 6 + i * 186
        b.append(box(x, 40, w, 84, t, l, False))
        if i < 4:
            b.append(arrow((x + w + 2, 82), (x + 184, 82)))
    b.append(text(457, 22, "automatic, on the user’s computer", 13.5, GREY))
    b.append(f'<path d="M192,30 H722" stroke="{LINE}" stroke-width="1.4"/>')
    for y, t in ((8, "Minutes and exports"), (62, "Audio summary"), (116, "Cited answers")):
        b.append(f'<rect x="952" y="{y}" width="162" height="40" rx="20" fill="{NAVY}"/>' + text(1033, y + 25, t, 14.5, "#fff", 700))
        b.append(arrow((910, 82), (930, 82), (930, y + 20), (950, y + 20)))
    svg("workflow.svg", 1120, 164, b)


def charts():
    b = [text(10, 22, "a) Same 79 s recording, before and after optimisation", 16, NAVY, 700, "start")]
    rows = [("First run, before", 167.1, 0), ("First run, after", 104.9, 1), ("Third run, before", 129.2, 0), ("Third run, after", 93.9, 1)]
    for i, (l, v, new) in enumerate(rows):
        y = 42 + i * 36 + (10 if i > 1 else 0)
        b.append(text(134, y + 17, l, 14.5, INK, 400, "end") + f'<rect x="144" y="{y}" width="{v * 1.62:.0f}" height="24" rx="3" fill="{NAVY if new else "#FFFFFF"}" stroke="#000000"/>' + text(144 + v * 1.62 + 8, y + 17, f"{v} s", 14.5, INK, 700, "start"))
    b.append(text(560, 22, "b) Final version: where the 67.7 s go for a 143 s recording", 16, NAVY, 700, "start"))
    st = [("Loading the language model", 10.9), ("Transcription", 14.7), ("Speaker grouping", 7.5), ("Extraction", 18.4), ("Speech synthesis", 12.8), ("Other steps", 3.4)]
    for i, (l, v) in enumerate(st):
        y = 38 + i * 26
        b.append(text(742, y + 15, l, 14.5, INK, 400, "end") + f'<rect x="752" y="{y}" width="{v * 14:.0f}" height="18" rx="3" fill="{NAVY}"/>' + text(752 + v * 14 + 8, y + 15, f"{v} s", 14.5, INK, 700, "start"))
    svg("performance.svg", 1090, 200, b)


architecture(); workflow(); charts()
