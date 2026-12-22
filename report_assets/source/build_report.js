// Builds Katib_Project_Report.docx (docx npm package). Run: node build_report.js <output.docx>
const fs = require("fs"), path = require("path");
const D = require("docx");
const { Document, Packer, Paragraph, TextRun, ImageRun, Table, TableRow, TableCell, WidthType, ShadingType, BorderStyle, AlignmentType, HeadingLevel, PageNumber, Footer, Header, VerticalAlign, LevelFormat, PageBreak, TabStopType, ExternalHyperlink } = D;
const A = path.join(__dirname, "..");
const NAVY = "000000", INK = "000000", GREY = "000000", LINE = "000000", FONT = "Calibri";
const W = 9978; // text width in DXA (A4 minus the side margins)
const px = (f) => { const b = fs.readFileSync(path.join(A, f)); return { b, w: b.readUInt32BE(16), h: b.readUInt32BE(20) }; };
const runs = (s, o = {}) => s.split(/(\*\*[^*]+\*\*|_[^_]+_)/).filter(Boolean).map((t) => t.startsWith("**") ? new TextRun({ text: t.slice(2, -2), bold: true, ...o }) : t.startsWith("_") ? new TextRun({ text: t.slice(1, -1), italics: true, ...o }) : new TextRun({ text: t, ...o }));
const P = (s, o = {}) => new Paragraph({ children: runs(s), alignment: AlignmentType.LEFT, spacing: { after: 110, line: 262 }, ...o });
const H = (s, brk) => new Paragraph({ heading: HeadingLevel.HEADING_1, pageBreakBefore: !!brk, children: [new TextRun(s)] });
const H2 = (s) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun(s)] });
const img = (f, widthIn, alt, border) => { const i = px(f); const w = Math.round(widthIn * 96); return new ImageRun({ type: "png", data: i.b, transformation: { width: w, height: Math.round(w * i.h / i.w) }, altText: { title: alt, description: alt, name: path.basename(f) }, ...(border ? { outline: { type: "solidFill", solidFillType: "rgb", value: LINE, width: 9525 } } : {}) }); };
const Fig = (f, w, alt, o = {}) => new Paragraph({ children: [img(f, w, alt, o.border)], alignment: AlignmentType.CENTER, keepNext: true, spacing: { before: o.before ?? 60, after: 50 } });
const Cap = (label, s, o = {}) => new Paragraph({ children: [new TextRun({ text: label + ". ", bold: true, color: NAVY, size: 18 }), ...runs(s, { size: 18, color: GREY })], alignment: o.left ? AlignmentType.LEFT : AlignmentType.CENTER, keepNext: !!o.next, spacing: { before: o.next ? 80 : 0, after: o.next ? 60 : 150 } });
const none = { style: BorderStyle.NONE, size: 0, color: "FFFFFF" }, thin = { style: BorderStyle.SINGLE, size: 2, color: LINE }, thick = { style: BorderStyle.SINGLE, size: 10, color: LINE };
const cell = (s, w, o = {}) => new TableCell({ width: { size: w, type: WidthType.DXA }, verticalAlign: o.head ? VerticalAlign.CENTER : VerticalAlign.TOP, margins: { top: 45, bottom: 45, left: 90, right: 90 }, borders: { top: o.head ? thick : thin, bottom: o.head ? thick : thin, left: none, right: none },
  children: [].concat(s).map((t) => new Paragraph({ children: runs(t, { size: 19, ...(o.head ? { bold: true } : {}) }), spacing: { after: 0, line: 240 } })) });
const T = (widths, head, rows) => new Table({ width: { size: widths.reduce((a, b) => a + b), type: WidthType.DXA }, columnWidths: widths, borders: { top: none, bottom: none, left: none, right: none, insideHorizontal: none, insideVertical: none },
  rows: [new TableRow({ tableHeader: true, cantSplit: true, children: head.map((h, i) => cell(h, widths[i], { head: true })) }), ...rows.map((r, n) => new TableRow({ cantSplit: true, children: r.map((c, i) => cell(c, widths[i], { alt: n % 2 })) }))] });
const Gap = (n = 120) => new Paragraph({ children: [], spacing: { before: 0, after: 0, line: n, lineRule: "exact" } });
const Num = (s) => new Paragraph({ numbering: { reference: "obj", level: 0 }, children: runs(s), spacing: { after: 45, line: 254 } });
const pair = (a, b, wa, wb) => new Table({ width: { size: W, type: WidthType.DXA }, columnWidths: [Math.round(W * wa / (wa + wb)), W - Math.round(W * wa / (wa + wb))], borders: { top: none, bottom: none, left: none, right: none, insideHorizontal: none, insideVertical: none },
  rows: [new TableRow({ cantSplit: true, children: [[a, wa], [b, wb]].map(([x, w]) => new TableCell({ width: { size: Math.round(W * w / (wa + wb)), type: WidthType.DXA }, borders: { top: none, bottom: none, left: none, right: none }, margins: { left: 40, right: 40, top: 30, bottom: 0 }, children: [new Paragraph({ children: [img(x[0], w, x[3], true)], alignment: AlignmentType.CENTER, keepNext: true, spacing: { after: 50 } }), new Paragraph({ alignment: AlignmentType.CENTER, children: [new TextRun({ text: x[1] + ". ", bold: true, color: NAVY, size: 18 }), ...runs(x[2], { size: 18, color: GREY })], spacing: { after: 90 } })] })) })] });

const SHOTS = "screenshots/";
const MEMBERS = ["Chedli Souabni", "Aziz Mseddi", "Aziz Zarrad", "Omar Rebhi"];
const c = (s, size, o = {}) => new Paragraph({ alignment: AlignmentType.LEFT, spacing: { before: o.before || 0, after: o.after || 0 }, border: o.border, children: [new TextRun({ text: s, size, color: o.color || INK, bold: o.bold, characterSpacing: o.sp })] });
const cover = [
  c("ACADEMIC PROJECT REPORT", 22, { sp: 40, before: 500, after: 160 }),
  c("KATIB", 104, { bold: true, after: 0 }),
  c("Local AI-Powered Meeting Assistant", 36, { after: 260 }),
  new Paragraph({ border: { bottom: { style: BorderStyle.SINGLE, size: 18, color: NAVY, space: 1 } }, spacing: { after: 420 }, children: [] }),
  new Paragraph({ children: [img(SHOTS + "01_meeting_overview.png", 6.9, "Katib meeting page: summary, number of decisions, actions and questions, export options", true)], spacing: { after: 420 } }),
  c("Project team", 24, { bold: true, after: 100 }),
  new Table({ width: { size: W, type: WidthType.DXA }, columnWidths: [W / 2, W / 2], borders: { top: none, bottom: none, left: none, right: none, insideHorizontal: none, insideVertical: none },
    rows: [0, 2].map((i) => new TableRow({ children: [0, 1].map((j) => new TableCell({ width: { size: W / 2, type: WidthType.DXA }, borders: { top: none, bottom: none, left: none, right: none }, margins: { left: 0, top: 30, bottom: 30 }, children: [new Paragraph({ children: [new TextRun({ text: MEMBERS[i + j], size: 26 })] })] })) })) }),
];

const body = [
  H("1. Project Overview and Objectives", true),
  P("Katib, from the Arabic word for “writer” or “secretary”, turns a meeting recording into a transcript, structured minutes and a spoken summary. It runs entirely on the user’s computer."),
  P("Writing minutes by hand takes time, and decisions are easily forgotten. Online services help, but they require confidential conversations to be sent to a third party. A local language model avoids this, yet it can state things that nobody said. Katib therefore follows one principle: _the model proposes and conventional code verifies_. An item is kept only if its supporting sentence is found in the transcript, and a person reviews the result."),
  P("The project had five objectives:", { keepNext: true, spacing: { after: 60 } }),
  Num("**Transcribe** meetings in English, French and Tunisian Darija, including mixed conversations."),
  Num("**Distinguish the voices** of the participants, without identifying anyone automatically."),
  Num("**Extract** decisions, actions and open questions, each with its evidence."),
  Num("**Produce** minutes and an audio summary, and **answer questions** about the meeting."),
  Num("**Protect privacy** through local processing."),
  H("2. Main Phases and Tasks Performed"),
  Cap("Table 1", "Development phases, from November to December 2026.", { next: true, left: true }),
  T([2100, 5878, 2000], ["Phase", "Main tasks performed", "Deliverable"], [
    ["**1. Requirements**", "Defined needs and data formats; chose local processing.", "Specification"],
    ["**2. Prototype**", "Selected AI models; built an English-only pipeline and web interface.", "Working prototype"],
    ["**3. Pipeline redesign**", "Added verified quotes, owner rules, three languages and cited answers.", "Katib 2"],
    ["**4. Optimisation**", "Reduced processing time; improved voice separation and interface.", "Integrated application"],
    ["**5. Testing**", "Audited the application; corrected 29 defects; ran 360 automated tests.", "Final version"],
  ]),
  Gap(60),

  H("3. Technical Architecture"),
  P("A browser interface (React) communicates with a local server (FastAPI), which runs the stages in Figure 1. No meeting content leaves the computer."),
  Fig("diagrams/architecture.png", 6.0, "Architecture of Katib: interface, server, main processing path, storage, audio summary path and question-answering path"),
  Cap("Figure 1", "Architecture of the final version."),

  H("4. Results Obtained", true),
  P("All the planned functions work, with different levels of reliability. The transcription, decision and action results in Table 2 come from a 79-second synthetic meeting in three languages, processed by the real models.", { keepNext: true }),
  Cap("Table 2", "Status and observed results.", { next: true, left: true }),
  T([1950, 1950, 6078], ["Feature", "Status", "Observed result"], [
    ["Transcription", "Works; weak in Darija", "14.7 % of words wrong; none in English-only utterances (Figure 2)."],
    ["Voice separation", "Works; approximate", "90.8 % of speaking time correct; exact voice count in 12 of 20 tests."],
    ["Decisions and actions", "Works; review needed", "Both main decisions and all four actions found (Figure 3)."],
    ["Audio summary", "Works", "English and French voices; no Arabic voice."],
    ["Questions", "Works", "Answers cite their source passages, or only the passages are shown."],
    ["Speed", "Measured once", "143-second recording processed in 67.7 seconds (RTX 4050 laptop)."],
  ]),
  Gap(110),
  pair([SHOTS + "02_transcript_and_player.png", "Figure 2", "Transcript; uncertain words are underlined.", "Transcript with speakers, times, languages and highlighted word"], [SHOTS + "03_verified_decisions_and_actions.png", "Figure 3", "Extracted items with quote, time, owner and status.", "Decision and actions with evidence quotes and verification status"], 2.85, 3.02),
  P("**Testing.** All 360 automated tests pass on Linux with simulated AI models; seven that failed on Windows were corrected but not rerun there. The quality of the final version’s minutes has not yet been measured.", { spacing: { before: 60, after: 110, line: 262 } }),

  H("5. Challenges and Solutions"),
  Cap("Table 3", "Main challenges and outcomes.", { next: true, left: true }),
  T([2400, 4078, 3500], ["Challenge", "Solution", "Outcome"], [
    ["**Invented content** from the language model", "Every item must quote the transcript; unsupported items are rejected.", "Each item can be traced to its source; interpretation errors remain possible."],
    ["**Mixed languages and Darija**", "Language detected for each segment; uncertain words marked.", "Darija remains weak: “Bch n3awedhom” became “BCHN3, Audham”."],
    ["**Limited graphics memory**", "Models kept loaded only when they fit in 6 GB; shorter model responses.", "First run on the same recording reduced from 167 to 105 seconds."],
  ]),
  H("6. Conclusion and Future Improvements"),
  P("Katib takes a meeting from recording to minutes ready for review, without an external service. The main lesson is that the reliability of an AI application depends as much on the code around the model as on the model itself. It is suitable for supervised use on short meetings: the longest real recording processed lasts under four minutes. Next steps are evaluation with human-checked annotations, tests on one-hour meetings, and better Darija recognition."),
  P("**Use of AI tools.** An AI assistant (Claude, by Anthropic) was used under the team’s direction to write and test code, to draft the reference annotations, and to prepare this report.", { spacing: { after: 0, line: 262 } }),
];

const margins = { top: 1080, bottom: 1000, left: 964, right: 964, header: 500, footer: 480 };
const lvl = (format, text, left, size = 22) => [{ level: 0, format, text, alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left, hanging: left } }, run: { color: NAVY, bold: true, size } } }];
const doc = new Document({
  title: "Katib: Local AI-Powered Meeting Assistant", subject: "Academic project report", creator: MEMBERS.join(", "), description: "Academic project report",
  styles: { paragraphStyles: [{ id: "Foot", name: "Report footer", basedOn: "Normal", run: { size: 17, color: GREY } }], default: { document: { run: { font: FONT, size: 22, color: INK } }, heading1: { run: { font: FONT, size: 31, bold: true, color: NAVY }, paragraph: { spacing: { before: 200, after: 120 }, keepNext: true } }, heading2: { run: { font: FONT, size: 24, bold: true, color: NAVY }, paragraph: { spacing: { before: 100, after: 60 }, keepNext: true } } } },
  numbering: { config: [{ reference: "obj", levels: lvl(LevelFormat.DECIMAL, "%1.", 360) }, { reference: "dot", levels: lvl(LevelFormat.BULLET, "\u2022", 300) }, { reference: "ref", levels: lvl(LevelFormat.DECIMAL, "[%1]", 440, 18) }] },
  sections: [{
    properties: { titlePage: true, page: { size: { width: 11906, height: 16838 }, margin: margins } },
    footers: { first: new Footer({ children: [new Paragraph({ children: [] })] }), default: new Footer({ children: [new Paragraph({ style: "Foot", alignment: AlignmentType.RIGHT, children: ["Page ", PageNumber.CURRENT, " of ", PageNumber.TOTAL_PAGES].map((x) => new TextRun({ children: [x], size: 17 })) })] }) },
    children: [...cover, ...body],
  }],
});
Packer.toBuffer(doc).then((b) => fs.writeFileSync(process.argv[2], b));
