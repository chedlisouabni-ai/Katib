# Implementation status (professional-quality mission, December 2026)

One line per defect found in the audit or reported by Afif. **Status** uses four levels:

* **implemented**: code written;
* **tested**: automated tests pass in the development container (fake Whisper / Ollama /
  sound card where needed: no GPU there);
* **measured on Afif's PC**: run on the real laptop (RTX 4050 6 GB, Windows 11) and the
  number comes from a result file in `bench/results/`;
* **needs a person**: only a human can confirm it (listening, reading, using Windows).

| Id | Defect | Cause | Fix | Main files | Test | Status |
|---|---|---|---|---|---|---|
| P1 | Slow: 167 s cold / 129-151 s warm for 79 s of audio | Whisper reloaded for each meeting; 3 Qwen calls; Qwen context 8192 pushed layers to the CPU; brief written by a separate call | Models kept loaded when the GPU has room (`resources.py`, `keep_models = auto`), minutes + brief in one call, context 4096 on GPUs up to ~7 GB (`num_ctx = 0`, auto), per-stage timer | `resources.py`, `pipeline.py`, `summarize.py`, `llm.py`, `perf.py` | `test_performance.py` | measured: 113 s cold, 94/93 s warm (lot 1) |
| P2 | Extraction still 52 s | Qwen's JSON answer ~1,190 tokens at ~24 tokens/s | Prompt `extract_notes.v4`: null keys omitted, only rejected candidates reviewed, topics without summary | `prompts/extract_notes.v4.md`, schema v4, `extraction.py` | `test_extraction_v4.py` | measured: 848-942 tokens, 35-39 s (lot 3) |
| P3 | Warm total did not improve after P2 | `minutes.v4` answer grew from ~250 to 431-590 tokens in 2 of 3 runs | not fixed yet | — | — | open (measured) |
| P4 | Language detection per segment costs more than decoding (4.8 s vs 3.5 s) | one encoder pass per segment | Batched detection (8 clips per pass) | `asr.py` | `test_performance.py` | measured: **no gain** (4.8 s); open |
| P5 | Kokoro speech 20-32 s | runs on the CPU (onnxruntime) | not changed; GPU onnxruntime not tried | — | — | open |
| U1 | Interface in French, Afif wants English | French texts in code | Central catalogs `locales/en.json`, `fr.json`; English default; EN/FR switch; server messages stored as codes and shown in the reader's language | `i18n.py`, `locales/`, `web/src/i18n.jsx` | `test_i18n.py`, catalog completeness test | tested; needs a person |
| U2 | Transcript and audio out of step | times rounded down to the second before seeking / highlighting; highlight per segment only | Word timestamps kept at full precision, word-level highlight, persistent player | `web/src/wordsync.js`, `Transcript.jsx`, `Player.jsx` | `web/tests/wordsync.test.mjs` (7) | tested; needs a person (listening) |
| U3 | No real progress, no ETA | progress was a guess | Per-stage measured progress; ETA only from this computer's history, never invented | `perf.py`, `jobs.py`, `JobProgress.jsx` | `test_performance.py` | tested |
| U4 | Model choice and sizes not shown | — | Import screen with Whisper model choice; sizes before any download; download only on click | `whisper_models.py`, `Workspace.jsx`, `Settings.jsx` | `test_settings_api.py` | tested |
| U5 | Verified / uncertain / unknown owner not visible | — | Item states shown with reason; unknown owner kept empty | `Results.jsx`, `grounding.py` | `test_reliability.py` | tested |
| R1 | "Le speaker" / "L'owner" written as a person | model placeholder | Rewritten to "L'intervenant" / "The speaker" when no owner | `grounding.py` | `test_extraction_v4.py` | tested |
| R2 | "at 6" turned into "18h" | model converted the time | Prompt rule (times kept as said) + numbers check catches "18h" | prompts v4, `textnorm.py` | `test_extraction_v4.py` | tested |
| R3 | Summary sentence with the meeting date removed | the date given to the model was not in the allowed numbers | Meeting date numbers allowed | `summarize.py` | `test_meeting_date_numbers_are_allowed_in_the_summary` | tested (seen in lot-3 run) |
| R4 | Warnings written as raw codes in minutes (`warn.sentences_removed {"n": 1}`) | Markdown / Word / PDF did not translate stored messages | Rendered in the minutes' language | `render.py`, `export.py` | `test_markdown_warnings_are_rendered_not_coded` | tested (seen in lot-3 run) |
| D1 | Close voices merged by the speaker grouping | MFCC features | WeSpeaker ResNet34 (ONNX, local), on by default, never presented as identification | `diarize.py` | `test_diarization.py` | measured on 12 real clips: 0.818 → 0.850; worse on 4 (over-splitting) |
| T1 | "(en)", "(fr)" spoken inside French sentences | espeak language-switch flags passed to Kokoro | Flags removed, phonemes passed directly | `tts.py` | `test_foreign_words_do_not_leak_language_flags_into_the_voice` | tested; needs a person (listening) |
| T2 | "5th" read "fiveth"; "1er" not read "premier" | ordinals not expanded | EN and FR ordinals expanded | `tts.py` | `test_ordinals_are_spoken_as_ordinals` | tested |
| T3 | "words count mismatch" warnings | phonemizer summary logged at WARNING | Own quiet logger at ERROR | `tts.py` | — | tested |
| T4 | No Arabic / darija voice | Kokoro has none; no reliable local darija voice found | Limitation stated; text brief for Arabic | `tts.py`, docs | — | documented |
| W1 | No desktop shortcut | — | Shortcut created at install (current user, no admin) | `_windows.ps1`, `bootstrap.ps1`, `scripts/katib.ico` | `test_windows.py` (static checks) | implemented; **not run on Windows** |
| W2 | No Whisper choice at install | — | Profile menu (quality / balanced / speed / low memory) with sizes; saved only in a new `config.toml` | `bootstrap.ps1` | `test_bootstrap_whisper_profiles_match_the_catalog` | implemented; **not run on Windows** |
| W3 | Microphone: `sounddevice` missing, no device choice | `mic` extra not installed by the Windows script | Extra installed; `katib mic` (list, level test), `record --device`, `[app] mic_device` | `audio.py`, `cli.py`, `bootstrap.ps1` | `test_microphone.py` (fake sound card) | tested; needs a person |
| W4 | Old library in `Desktop\katib\data` not reachable | — | `katib import-library` + Settings card: preview by default, dedupe by recording hash, copies only, report | `library_import.py`, `web.py`, `jobs.py`, `Settings.jsx` | `test_library_import.py` (9) | tested; needs a run on Afif's old library |
| W5 | Unicode paths (`USERµ`, accents) | espeak-ng cannot open non-ASCII paths | espeak data copied to `C:\ProgramData\Katib`; whole chain tested in "Katib – Réunions été éà µ" | `tts.py`, `test_unicode_paths.py` | `test_unicode_paths.py`, `test_windows.py` | espeak fix verified on Afif's PC; rest tested |
| W6 | Install and start scripts only in French | — | English by default, French with `-Lang fr` / `KATIB_UI_LANGUAGE` / `config.toml` | all `.ps1` | `test_ps1_messages_are_bilingual` | implemented; **not run on Windows** |
| W7 | Starting twice failed (port in use); broken install gave a traceback | no checks | Start script checks packages and reuses a running server | `start_katib.ps1` | — | implemented; **not run on Windows** |
| E1 | Scores looked final though annotations were never checked | — | Reports marked PROVISIONAL until `--mark-verified`; review sheet; `--prompts v3 v4` comparison; metrics explained | `evaluate.py`, `docs/EVALUATION.md` | `test_evaluation_process.py` (6) | tested; LLM comparison **not run** (needs Ollama on Afif's PC) |
| E2 | `--prompts` would have compared v4 with v4 | prompt version read from the global settings, not the evaluated ones | Prompt version follows the settings passed in | `prompts.py`, `extraction.py`, `summarize.py` | `test_prompt_comparison_runs_each_version_on_the_same_meetings` | tested |

Rollback: every lot copied to Afif's PC first saved the files it replaced in
`.backup\avant-lotN\` (N = 1 to 5). The previous prompts stay available with
`[llm] extract_prompt = "v3"` and `minutes_prompt = "v3"` in `config.toml`.
