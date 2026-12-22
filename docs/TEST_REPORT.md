# Test report (2026-12-19)

> Historical report (lots 1 to 6). Current one: [../TEST_REPORT.md](../TEST_REPORT.md).

## 1. Automated tests, development container (Linux, no GPU, no Ollama, no sound card)

Command: `.venv/bin/python -m pytest -q` and `cd web && node --test`.

| Result | Count |
|---|---|
| Python tests passed | **258 / 258** |
| Node tests passed (word sync) | **7 / 7** |

Whisper, Ollama, the sound card and Windows are replaced by fakes in these tests: they prove
the logic, not the hardware.

| File | Tests | What it covers |
|---|---|---|
| test_windows.py | 57 | CUDA DLLs from pip, console encoding, file locks, PDF fonts, espeak non-ASCII paths, .ps1 encoding (BOM + CRLF), PowerShell 5.1 syntax, bilingual messages, Whisper profiles = catalog, shortcut, config never rewritten |
| test_performance.py | 23 | models kept loaded, VRAM policy, batched language detection, timings, Kokoro flags and ordinals |
| test_media.py | 16 | audio formats, conversion, OGG export |
| test_pipeline.py | 14 | full chain with fake Whisper, legacy meetings, trash, re-index |
| test_settings_api.py | 13 | Whisper catalog, downloads, uploads, glossary, UI keys present in both languages |
| test_i18n.py | 12 | catalogs, coded messages, request language |
| test_attribution.py | 11 | owners, recipients, "I / you / we" |
| test_grounding.py, test_reliability.py, test_retrieval.py | 10 each | quotes found word for word, numbers/people check, date numbers, rendered warnings, grounded answers |
| test_library_import.py | 9 | preview changes nothing, source untouched byte for byte, dedupe by content, name clash, CLI, web job |
| test_extraction.py, test_language.py, test_config.py | 7 each | |
| test_web.py | 7 | API end to end |
| test_dates.py, test_diarization.py, test_extraction_v4.py, test_microphone.py, test_schemas_prompts.py, test_evaluation_process.py | 6 each | dates; close voices kept apart (real model); v4 prompts; device list/choice/level; schemas; provisional scores, sign-off, prompt comparison |
| test_chunking.py, test_evaluate_cli.py, test_unicode_paths.py | 4 / 3 / 2 | chunks; CLI; full chain in "Katib – Réunions été éà µ" |

Also checked in headless Chrome (container): Settings page with the import card (preview of
2 meetings, copy, then both shown as already there), no console error.

## 2. Run on Afif's PC (Windows 11, RTX 4050 Laptop 6 GB)

| What | Result | Source |
|---|---|---|
| `katib doctor --gpu-probe` | all green (Whisper on CUDA int8_float16, Ollama + qwen2.5:7b, Kokoro) | Afif's paste, 2026-12-19 |
| espeak-ng with the "µ" user name | works after the copy to `C:\ProgramData\Katib` | Afif's run, 2026-12-19 |
| Benchmark baseline / lot 1 / lot 3 | see `docs/BENCHMARKS.md` | `bench/results/*.json` |
| Files copied for lots 1 to 5 | identical to the container (md5) | checked after each copy |

## 3. Not tested yet (needs Afif)

* `windows-install.cmd` with the new menu, the shortcut and the old-library preview (the
  container cannot run PowerShell).
* `windows-start.cmd` reusing a running Katib.
* `katib mic --test` and `record --device` with a real microphone.
* `katib import-library` on `Desktop\katib\data`.
* `pytest` on Windows after lot 5 (expected: 258 passed; a few tests skip when an optional
  model or package is absent, for example the voice model before it is downloaded).
* Listening: word highlight in step with the voice; no "en"/"fr" spoken; ordinals.
* `katib eval --mode llm --runs 3 --prompts v3 v4` (needs Ollama).
* A new `benchmark --label lot5` (no speed change expected from lot 5; it checks that
  nothing slowed down).
