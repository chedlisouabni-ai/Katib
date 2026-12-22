# Assets of the Katib project report

The report is `Katib_Project_Report.pdf` (to submit) and `Katib_Project_Report.docx` (to edit),
both in the parent folder. The PDF is an export of the Word file.

| Folder | Content |
|---|---|
| `screenshots/` | Captures of the real Katib interface, cropped but not retouched. The report uses the first three, in their original colours; `black_and_white/` holds unused greyscale copies |
| `diagrams/` | Black-and-white figures (SVG source and PNG). The report uses `architecture`; `workflow` and `performance` belong to the long version |
| `evidence/` | Real Whisper transcript of the synthetic meeting, used for the word error rate |
| `previous_version/` | The earlier six-page version, in colour, with the edits made by the team |
| `source/` | Scripts that draw the figures, compute the word error rate and build the Word file |

**About the screenshots.** They show a synthetic 79-second meeting, with no private data. Its
transcript and minutes were produced by the real Whisper and Qwen models on 19 December 2026.
It was then opened in the final interface, where the meeting and its two voices were named by
hand. The question-answering screen was captured with the language model switched off.

**Sources of the figures.** `BENCHMARKS.md`, `docs/BENCHMARKS.md`, `TEST_REPORT.md` and
`FINAL_QA_REPORT.md`. The 67.7-second measurement comes from Katib's own timing record of a
live recording processed on 22 December 2026 (`data/perf_history.jsonl`, not published).

**Rebuild**

```text
python source/make_diagrams.py                          draw the SVG figures
node source/render.mjs                                  convert them to PNG (Chrome, puppeteer-core)
node source/build_report.js ../Katib_Project_Report.docx   build the Word file (npm package docx)
python source/word_error_rate.py                        word error rate
```

Export the Word file to PDF after any change. The figures use the Carlito or Calibri font. The
import path at the top of `render.mjs` must point to your own copy of puppeteer-core.
