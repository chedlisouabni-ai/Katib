// Builds Katib_Project_Report.docx (docx npm package). Run: node build_report.js <output.docx>
const fs = require("fs"), path = require("path");
const D = require("docx");
const { Document, Packer, Paragraph, TextRun, ImageRun, Table, TableRow, TableCell, WidthType, ShadingType, BorderStyle, AlignmentType, HeadingLevel, PageNumber, Footer, Header, VerticalAlign, LevelFormat, PageBreak, TabStopType, ExternalHyperlink } = D;
const A = path.join(__dirname, "..");
const NAVY = "16305A", INK = "1E2733", GREY = "5B6675", PALE = "F3F6FA", LINE = "C9D2DE", FONT = "Calibri";
const W = 9978; // text width in DXA (A4 minus the side margins)
const px = (f) => { const b = fs.readFileSync(path.join(A, f)); return { b, w: b.readUInt32BE(16), h: b.readUInt32BE(20) }; };
const runs = (s, o = {}) => s.split(/(\*\*[^*]+\*\*|_[^_]+_)/).filter(Boolean).map((t) => t.startsWith("**") ? new TextRun({ text: t.slice(2, -2), bold: true, ...o }) : t.startsWith("_") ? new TextRun({ text: t.slice(1, -1), italics: true, ...o }) : new TextRun({ text: t, ...o }));
const P = (s, o = {}) => new Paragraph({ children: runs(s), alignment: AlignmentType.LEFT, spacing: { after: 110, line: 262 }, ...o });
const H = (s, brk) => new Paragraph({ heading: HeadingLevel.HEADING_1, pageBreakBefore: !!brk, children: [new TextRun(s)] });
const H2 = (s) => new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun(s)] });
const img = (f, widthIn, alt, border) => { const i = px(f); const w = Math.round(widthIn * 96); return new ImageRun({ type: "png", data: i.b, transformation: { width: w, height: Math.round(w * i.h / i.w) }, altText: { title: alt, description: alt, name: path.basename(f) }, ...(border ? { outline: { type: "solidFill", solidFillType: "rgb", value: LINE, width: 9525 } } : {}) }); };
const Fig = (f, w, alt, o = {}) => new Paragraph({ children: [img(f, w, alt, o.border)], alignment: AlignmentType.CENTER, keepNext: true, spacing: { before: o.before ?? 60, after: 50 } });
const Cap = (label, s, o = {}) => new Paragraph({ children: [new TextRun({ text: label + ". ", bold: true, color: NAVY, size: 18 }), ...runs(s, { size: 18, color: GREY })], alignment: o.left ? AlignmentType.LEFT : AlignmentType.CENTER, keepNext: !!o.next, spacing: { before: o.next ? 80 : 0, after: o.next ? 60 : 150 } });
const none = { style: BorderStyle.NONE, size: 0, color: "FFFFFF" }, thin = { style: BorderStyle.SINGLE, size: 4, color: LINE };
const cell = (s, w, o = {}) => new TableCell({ width: { size: w, type: WidthType.DXA }, verticalAlign: o.head ? VerticalAlign.CENTER : VerticalAlign.TOP, margins: { top: 45, bottom: 45, left: 90, right: 90 }, shading: o.head ? { type: ShadingType.CLEAR, fill: NAVY, color: "auto" } : o.alt ? { type: ShadingType.CLEAR, fill: PALE, color: "auto" } : undefined, borders: { top: thin, bottom: thin, left: none, right: none },
  children: [].concat(s).map((t) => new Paragraph({ children: runs(t, { size: 19, ...(o.head ? { color: "FFFFFF", bold: true } : {}) }), spacing: { after: 0, line: 240 } })) });
const T = (widths, head, rows) => new Table({ width: { size: widths.reduce((a, b) => a + b), type: WidthType.DXA }, columnWidths: widths, borders: { top: none, bottom: none, left: none, right: none, insideHorizontal: none, insideVertical: none },
  rows: [new TableRow({ tableHeader: true, cantSplit: true, children: head.map((h, i) => cell(h, widths[i], { head: true })) }), ...rows.map((r, n) => new TableRow({ cantSplit: true, children: r.map((c, i) => cell(c, widths[i], { alt: n % 2 })) }))] });
const Gap = (n = 120) => new Paragraph({ children: [], spacing: { before: 0, after: 0, line: n, lineRule: "exact" } });
const Num = (s) => new Paragraph({ numbering: { reference: "obj", level: 0 }, children: runs(s), spacing: { after: 45, line: 254 } });
const pair = (a, b, wa, wb) => new Table({ width: { size: W, type: WidthType.DXA }, columnWidths: [Math.round(W * wa / (wa + wb)), W - Math.round(W * wa / (wa + wb))], borders: { top: none, bottom: none, left: none, right: none, insideHorizontal: none, insideVertical: none },
  rows: [new TableRow({ cantSplit: true, children: [[a, wa], [b, wb]].map(([x, w]) => new TableCell({ width: { size: Math.round(W * w / (wa + wb)), type: WidthType.DXA }, borders: { top: none, bottom: none, left: none, right: none }, margins: { left: 40, right: 40, top: 30, bottom: 0 }, children: [new Paragraph({ children: [img(x[0], w, x[3], true)], alignment: AlignmentType.CENTER, keepNext: true, spacing: { after: 50 } }), new Paragraph({ children: [new TextRun({ text: x[1] + ". ", bold: true, color: NAVY, size: 18 }), ...runs(x[2], { size: 18, color: GREY })], spacing: { after: 90 } })] })) })] });

const MEMBERS = ["Chedli Souabni", "Aziz Mseddi", "Aziz Zarrad", "Omar Rebhi"];
const c = (s, size, o = {}) => new Paragraph({ alignment: AlignmentType.LEFT, spacing: { before: o.before || 0, after: o.after || 0 }, border: o.border, children: [new TextRun({ text: s, size, color: o.color || INK, bold: o.bold, characterSpacing: o.sp })] });
const cover = [
  c("ACADEMIC PROJECT REPORT", 22, { color: GREY, sp: 40, before: 500, after: 160 }),
  c("KATIB", 104, { color: NAVY, bold: true, after: 0 }),
  c("Local AI-Powered Meeting Assistant", 36, { color: INK, after: 260 }),
  new Paragraph({ border: { bottom: { style: BorderStyle.SINGLE, size: 18, color: NAVY, space: 1 } }, spacing: { after: 420 }, children: [] }),
  new Paragraph({ children: [img("screenshots/01_meeting_overview.png", 6.9, "Katib meeting page showing the summary, the number of decisions, actions and questions, and the export options", true)], spacing: { after: 70 } }),
  new Paragraph({ children: runs("The Katib interface: overview of a processed meeting (synthetic test recording).", { size: 18, color: GREY }), spacing: { after: 560 } }),
  c("Project team", 24, { color: NAVY, bold: true, after: 100 }),
  new Table({ width: { size: W, type: WidthType.DXA }, columnWidths: [W / 2, W / 2], borders: { top: none, bottom: none, left: none, right: none, insideHorizontal: none, insideVertical: none },
    rows: [0, 2].map((i) => new TableRow({ children: [0, 1].map((j) => new TableCell({ width: { size: W / 2, type: WidthType.DXA }, borders: { top: none, bottom: none, left: none, right: none }, margins: { left: 0, top: 30, bottom: 30 }, children: [new Paragraph({ children: [new TextRun({ text: MEMBERS[i + j], size: 26 })] })] })) })) }),
  c("December 2026", 22, { color: GREY, before: 460 }),
];

const body = [
  H("1. Project Overview and Objectives", true),
  P("Katib, from the Arabic word for “writer” or “secretary”, is a meeting assistant that runs entirely on the user’s own computer. It turns a recording into a transcript, structured minutes, a spoken summary and a record that can be questioned."),
  P("**The problem.** Minutes are usually written during the meeting, which divides the writer’s attention, or afterwards from a recording, which requires listening to the whole conversation again. Decisions and commitments are easily lost, and finding them weeks later is difficult. Online services reduce this effort, but they require confidential conversations to be sent to a third party."),
  P("**The main idea.** A language model can read a transcript and propose what was decided, but it can also state things that nobody said. Katib therefore separates two roles: _the model proposes and conventional code verifies_. A decision or an action is kept only if the sentence that supports it is found in the transcript. The result remains a draft until a person has reviewed it (Figure 1)."),
  Fig("diagrams/workflow.png", 6.9, "Workflow: capture, transcribe, analyse, verify, review, then minutes, audio summary and cited answers"),
  Cap("Figure 1", "User workflow, from the recording to the three outputs."),
  P("The project had six objectives:", { keepNext: true, spacing: { after: 60 } }),
  Num("**Transcribe** meetings in English, French and Tunisian Darija, including conversations that mix them."),
  Num("**Distinguish the voices** of the participants, without claiming to identify anyone automatically."),
  Num("**Extract** decisions, action items (with owner and deadline) and open questions, each with its evidence."),
  Num("**Produce** structured minutes, common export formats and an audio summary."),
  Num("**Answer questions** using only the content of the meeting, and show the source passages."),
  Num("**Protect privacy** by processing recordings locally, and leave the final decision to the user."),
  P("The intended users are student associations, project teams and small organisations. For example, a club secretary can record a board meeting, check the proposed actions, send the minutes, and later look up what was agreed about the budget.", { spacing: { before: 90, after: 110, line: 262 } }),

  H("2. Main Development Phases and Tasks Performed"),
  P("The work went from a specification to a prototype, then to a redesigned second version (Table 1)."),
  Cap("Table 1", "Development phases, tasks performed and deliverables.", { next: true, left: true }),
  T([2550, 5128, 2300], ["Phase", "Main tasks performed", "Deliverables"], [
    [["**1. Requirements and planning**", "_November 2026_"], "Wrote and prioritised eight user stories; defined requirements; chose local processing and mandatory human review.", "Specification, architecture, data schemas"],
    [["**2. Technologies and prototype**", "_November – early December_"], "Selected models that fit a laptop graphics card; built an English-only pipeline, then a web interface; processed 47 short recordings.", "Prototype, 48 minutes of processed audio"],
    [["**3. Redesign of the AI pipeline**", "_December_"], "Rebuilt extraction around verified quotes; added rules for owners and deadlines, language detection by segment, cited answers, reference annotations and Windows support.", "Katib 2, evaluation tool"],
    [["**4. Integration and optimisation**", "_December_"], "Measured every stage; kept models in memory; replaced voice separation; synchronised text and audio; added a bilingual interface.", "Integrated application, three benchmarks"],
    [["**5. Testing and correction**", "_December_"], "Audited the whole application; corrected 29 documented defects; extended the automated tests from 258 to 360.", "Final version, test and benchmark reports"],
  ]),
  Gap(200),
  P("Two decisions shaped the project. First, the prototype could assign an action to a person who had merely been mentioned; phase 3 therefore gave priority to **reliability over the number of items found**. An unknown owner is left blank rather than guessed. Second, the measurements made in phase 4 showed where time was really spent, which directed the optimisation work and also revealed one idea that brought no gain: detecting languages in batches.", { keepLines: true, spacing: { after: 110, line: 262 } }),

  H("3. Technical Architecture and Technologies"),
  P("Katib is a local web application. A browser interface communicates with a server on the same computer, which runs the processing stages one after another and stores each result. Figure 2 shows the main path and the two paths that start from stored meetings: the audio summary and question answering. Dark boxes contain AI models; white boxes are conventional software."),
  Fig("diagrams/architecture.png", 6.9, "Architecture of Katib: interface, server, main processing path, storage, audio summary path and question-answering path"),
  Cap("Figure 2", "Architecture of the final version."),
  Cap("Table 2", "Technologies used in the final version.", { next: true, left: true }),
  T([1700, 3478, 1200, 3600], ["Component", "Technology", "Nature", "Purpose"], [
    ["Speech recognition", "faster-whisper, large-v3-turbo [1, 2]", "AI model", "Converts speech into timed words"],
    ["Language model", "Qwen2.5 7B Instruct, run by Ollama [3, 4]", "AI model", "Proposes items, summaries, answers"],
    ["Speaker grouping", "WeSpeaker ResNet34 [5], then clustering", "AI model", "Groups segments with similar voices"],
    ["Speech synthesis", "Kokoro-82M [6]", "AI model", "Reads the summary (English, French)"],
    ["Passage search", "BM25 [7]", "Algorithm", "Finds passages related to a question"],
    ["Verification", "Python rules, JSON Schema", "Code", "Checks quotes, times, names, dates"],
    ["Application", "FastAPI [8], React [9], Vite", "Software", "Server and user interface"],
    ["Audio and storage", "FFmpeg, SQLite [10]", "Software", "Audio conversion; meeting index"],
  ]),
  Gap(170),
  P("The first versions separated voices with MFCC features, a conventional description of sound. This method merged similar voices and was replaced in phase 4. During processing, the speech model is loaded from the disk only and the language model must be at a local address, so no meeting content leaves the computer."),
  P("**A verified action, step by step.** For the sentence “Sami, can you book the venue by November 20th?”, the model proposed an action. The code then found the quote at 00:21, recognised Sami as the person addressed and Amina as the person asking, converted the date, and marked the item as verified (Figure 4).", { keepLines: true }),

  H("4. Results Obtained", true),
  P("All six objectives led to a working function, although not with the same level of reliability. Table 3 gives the status of each one. Figures 3, 4 and 6 come from the final interface and show a 79-second synthetic meeting that mixes English, French and a few words of Darija. Its transcript and minutes were produced on our laptop by the real models, with the 19 December version; the two voices were then named by hand."),
  Cap("Table 3", "Implementation status and observed results.", { next: true, left: true }),
  T([1950, 2000, 6028], ["Feature", "Status", "Observed result"], [
    ["Recording and import", "Operational", "Live recording and 12 audio or video formats (Figure 5). The final version processed a 143-second live recording from start to finish."],
    ["Transcription", "Operational; weak for Darija", "14.7 % word error rate on the synthetic meeting (30 of 204 words, numbers normalised). The five utterances entirely in English and without the name “Nour” contained no error (Figure 3)."],
    ["Speaker grouping", "Operational, approximate", "On 20 reference recordings (8 synthetic, 12 real), 90.8 % of speaking time was assigned to the right voice; the number of speakers was exact in 12."],
    ["Decisions, actions and questions", "Operational, review required", "In the synthetic meeting, both main decisions and all four expected actions were found, with the right owners and deadlines. One open question appeared twice (Figure 4)."],
    ["Minutes, audio summary", "Operational", "Minutes in English, French or Arabic; seven export formats. No Arabic voice is available."],
    ["Questions", "Operational", "Answers cite their passages. If no answer can be supported, only the closest passages are shown (Figure 6)."],
    ["Library", "Operational", "On a copy of a real library, all 15 meetings opened (41 ms on average); a search took 23 ms."],
  ]),
  Gap(150),
  pair(["screenshots/02_transcript_and_player.png", "Figure 3", "Transcript synchronised with the audio player. The word being played is highlighted; uncertain words are underlined.", "Transcript with speakers, times, languages and highlighted word"], ["screenshots/03_verified_decisions_and_actions.png", "Figure 4", "Extracted items with quote, time and owner. Each is marked as verified, to check or doubtful.", "Decision and actions with evidence quotes and verification status"], 3.28, 3.47),
  H2("Testing"),
  P("All 360 automated Python tests and 7 interface tests pass on Linux, where the speech and language models are simulated. A further 125 checks, carried out in a real browser with the same simulation, also pass. On Windows, seven automated tests failed; they were corrected but not run again on that system. On three annotated meetings, the rule-based extraction found every expected item (6 decisions, 12 actions, 3 questions) without a false one. This score is provisional: the rules were developed on these meetings and no person has yet checked the annotations. The quality of the language model’s output with the final instructions has not been measured."),
  pair(["screenshots/05_import_screen.png", "Figure 5", "Import screen: languages, transcription model and voice separation.", "Import screen"], ["screenshots/04_question_answering.png", "Figure 6", "Question answering with the language model switched off: Katib shows the passages ranked by BM25.", "Question about the catering budget and three source passages"], 3.62, 3.12),
  H2("Performance"),
  P("Measurements were made on a Windows 11 laptop with an NVIDIA RTX 4050 graphics card (6 GB). Optimisation reduced the processing time of the same recording by 37 % for a first run and by 27 % for a third run. The final version processed the 143-second recording in 67.7 seconds, or 0.47 times its duration; this is a single measurement (Figure 7).", { keepNext: true }),
  Fig("diagrams/performance.png", 6.9, "Bar charts of processing time before and after optimisation and by stage"),
  Cap("Figure 7", "Measured processing times. “After” refers to the version of 19 December."),

  H("5. Challenges and Solutions"),
  P("Table 4 presents the five challenges that most influenced the design.", { keepNext: true, spacing: { after: 60 } }),
  Cap("Table 4", "Main challenges, solutions and outcomes.", { next: true, left: true }),
  T([3150, 4028, 2800], ["Challenge and why it mattered", "Solution implemented", "Outcome"], [
    ["**Invented content.** A language model can produce convincing statements that nobody made, which would make minutes unusable.", "Each item must quote the transcript. The code finds the quote, computes its time, and removes summary sentences with unsupported names or numbers.", "Unsupported items are rejected and recorded. Interpretation errors remain possible, hence the human review."],
    ["**Wrong owners.** In “I’ll ask the treasurer”, the treasurer is not responsible for the action.", "Rules distinguish the speaker, the owner, the recipient and people merely mentioned. Without evidence, the owner stays unknown.", "No forbidden attribution on the three annotated meetings."],
    ["**Mixed languages and Darija.** Speakers change language within a sentence, and Whisper has no Tunisian option.", "Language detection for each segment, a Darija word list, a glossary of names, and marking of uncertain words.", "English-only test sentences: no error. Darija: “Bch n3awedhom” became “BCHN3, Audham”."],
    ["**Similar voices** were merged, so statements were credited to the wrong person.", "MFCC features were replaced by neural voiceprints, chosen by comparing four methods.", "Exact number of speakers in 12 of 20 recordings, instead of 4."],
    ["**Limited hardware.** Two large models compete for 6 GB of graphics memory.", "Models stay loaded only when they fit; shorter context; fewer and shorter model responses.", "First run reduced from 167.1 to 104.9 seconds."],
  ]),
  H("6. Conclusion and Future Improvements", true),
  P("The team built a complete application that takes a meeting from recording to reviewed minutes without sending it to an external service. It answers the original problem directly: the user no longer listens to the whole recording again, but checks a short list of items, each linked to the moment when it was said."),
  P("The main lesson is that the reliability of an AI application depends as much on the code around the model as on the model itself. We also learned to measure before optimising, and to report what remains uncertain. The application is ready for supervised use on short meetings: the longest real recording processed so far lasts under four minutes, and every set of minutes must be reviewed."),
  P("**Future improvements**, in order of priority:", { keepNext: true, spacing: { after: 50 } }),
  ...["Evaluate the language model on new meetings, annotated and checked by people.", "Test and optimise recordings of one hour or more.", "Adapt speech recognition to Tunisian Darija, which requires collecting authorised recordings.", "Add an Arabic voice for the audio summary, and encrypt the stored meetings."].map((t) => new Paragraph({ numbering: { reference: "dot", level: 0 }, children: runs(t), spacing: { after: 35, line: 254 } })),
  Gap(80),
  P("Katib does not replace the judgement of a secretary. It shows that current open models, running on an ordinary laptop and surrounded by systematic checks, can take over much of the transcription work while keeping conversations private and every conclusion traceable."),
  P("**Use of AI tools.** An AI assistant (Claude, by Anthropic) was used under the team’s direction to write and test code, to draft the reference annotations, and to prepare this report.", { spacing: { before: 60, after: 110, line: 262 } }),
  H2("References"),
  ...[
    "A. Radford et al., “Robust Speech Recognition via Large-Scale Weak Supervision”, arXiv:2212.04356, 2022.",
    "SYSTRAN, _faster-whisper_, github.com/SYSTRAN/faster-whisper.",
    "Qwen Team, “Qwen2.5 Technical Report”, arXiv:2412.15115, 2024.",
    "Ollama, documentation, docs.ollama.com.",
    "H. Wang et al., “WeSpeaker: A Research and Production Oriented Speaker Embedding Learning Toolkit”, ICASSP, 2023.",
    "Hexgrad, _Kokoro-82M_, huggingface.co/hexgrad/Kokoro-82M.",
    "S. Robertson and H. Zaragoza, “The Probabilistic Relevance Framework: BM25 and Beyond”, _Foundations and Trends in Information Retrieval_, 3(4), 2009.",
    "FastAPI, documentation, fastapi.tiangolo.com.",
    "React, documentation, react.dev.",
    "SQLite, documentation, sqlite.org/docs.html.",
  ].map((s) => new Paragraph({ numbering: { reference: "ref", level: 0 }, children: runs(s, { size: 18 }), spacing: { after: 15, line: 228 } })),
];

const margins = { top: 1080, bottom: 1000, left: 964, right: 964, header: 500, footer: 480 };
const lvl = (format, text, left, size = 22) => [{ level: 0, format, text, alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left, hanging: left } }, run: { color: NAVY, bold: true, size } } }];
const doc = new Document({
  title: "Katib: Local AI-Powered Meeting Assistant", subject: "Academic project report", creator: MEMBERS.join(", "), description: "Academic project report",
  styles: { paragraphStyles: [{ id: "Foot", name: "Report footer", basedOn: "Normal", run: { size: 17, color: GREY } }], default: { document: { run: { font: FONT, size: 22, color: INK } }, heading1: { run: { font: FONT, size: 31, bold: true, color: NAVY }, paragraph: { spacing: { before: 200, after: 120 }, keepNext: true } }, heading2: { run: { font: FONT, size: 24, bold: true, color: NAVY }, paragraph: { spacing: { before: 100, after: 60 }, keepNext: true } } } },
  numbering: { config: [{ reference: "obj", levels: lvl(LevelFormat.DECIMAL, "%1.", 360) }, { reference: "dot", levels: lvl(LevelFormat.BULLET, "\u2022", 300) }, { reference: "ref", levels: lvl(LevelFormat.DECIMAL, "[%1]", 440, 18) }] },
  sections: [{
    properties: { titlePage: true, page: { size: { width: 11906, height: 16838 }, margin: margins } },
    headers: { first: new Header({ children: [new Paragraph({ children: [] })] }), default: new Header({ children: [new Paragraph({ tabStops: [{ type: TabStopType.RIGHT, position: W }], border: { bottom: { style: BorderStyle.SINGLE, size: 4, color: LINE, space: 4 } }, children: [new TextRun({ text: "Katib: Local AI-Powered Meeting Assistant", size: 17, color: GREY }), new TextRun({ text: "\tAcademic Project Report", size: 17, color: GREY })] })] }) },
    footers: { first: new Footer({ children: [new Paragraph({ children: [] })] }), default: new Footer({ children: [new Paragraph({ style: "Foot", tabStops: [{ type: TabStopType.RIGHT, position: W }], children: [new TextRun({ text: MEMBERS.join("  ·  "), size: 17, color: GREY }), new TextRun({ text: "\tPage ", size: 17, color: GREY }), ...[PageNumber.CURRENT, " of ", PageNumber.TOTAL_PAGES].map((x) => new TextRun({ children: [x], size: 17, color: GREY }))] })] }) },
    children: [...cover, ...body],
  }],
});
Packer.toBuffer(doc).then((b) => fs.writeFileSync(process.argv[2], b));
