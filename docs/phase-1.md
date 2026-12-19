# Phase 1 — English Meeting Secretary MVP

**Status:** MVP implemented (CLI + Gradio); evaluation against real meetings is next.
**Goal:** prove the full loop on real English meetings: audio in → transcript → evidence-linked minutes → spoken briefing.

---

## 1. Product statement

For a student-club or small-team secretary who records meetings and writes minutes by hand, **Katib** is a local voice-first assistant that turns a meeting recording into evidence-linked minutes and a spoken recap. Unlike cloud note-takers, it keeps sensitive audio on the laptop and works offline.

The product is not “a speech pipeline.” The pipeline is implementation. The product is:

> **Press stop. Get a reviewable draft of the minutes, a list of owners, and a 90-second voice note.**

---

## 2. Primary user stories

| ID | Story | Priority |
|---|---|---|
| US1 | As the secretary, I record a meeting and get a timestamped transcript. | Must |
| US2 | I get a one-page summary with decisions and action items, each linked to the exact quote. | Must |
| US3 | I can play a 60–90 second spoken recap without opening a document. | Must |
| US4 | I can correct a name, owner, or due date and re-export without reprocessing audio. | Must |
| US5 | I can ask “what did we decide about X?” and get an answer with a timestamp. | Should |
| US6 | I can ask that question by voice and hear the answer. | Should (phase 1B) |
| US7 | I can see who said what (speaker labels). | Stretch (phase 1.5) |
| US8 | I can search across past meetings. | Phase 1.5 |

**Non-user:** someone who wants live captions during the meeting. That is phase 2.

---

## 3. Scope

### In scope

- English meetings, 10–60 minutes, 1–5 speakers.
- Laptop microphone or uploaded audio file (WAV/MP3/M4A).
- Voice activity detection and timestamped transcription.
- Custom glossary for names, acronyms, and project terms.
- Map-reduce summarization for long meetings.
- Structured minutes: summary, topics, decisions, action items, open questions.
- Evidence quote + timestamps for every decision and action item.
- Local TTS recap, playable and exportable.
- Text Q&A over the transcript with citations. Voice Q&A if time permits.
- Markdown + JSON export; SQLite storage.
- CLI first, then a small Gradio demo UI.

### Out of scope

- Real-time transcription/captions.
- Tunisian dialect and code-switching (phase 3).
- Speaker diarization (phase 1.5; stretch in phase 1).
- Calendar, email, or messaging integrations.
- Multi-user accounts, cloud sync, mobile app.
- Automatic sending of minutes. A human always reviews.
- Perfect verbatim transcription. The goal is trustworthy minutes, not a court record.

---

## 4. Pipeline and artifacts

| # | Stage | Tool (proposed) | Input | Output | Failure handling |
|---|---|---|---|---|---|
| 1 | Capture | `sounddevice` | mic | `audio.wav` 16 kHz mono | level meter; max duration; clear error if no device |
| 2 | VAD | faster-whisper built-in VAD | audio | speech segments | automatic; no separate stage |
| 3 | ASR | `faster-whisper` large-v3-turbo | audio | `transcript.json` | CUDA → CPU fallback; clear error if no model |
| 4 | Normalize | code | transcript | normalized segments | timestamps and text cleaned in memory |
| 5 | Chunk | code | transcript | 10-min chunks, overlap | fixed windows; never exceed model context |
| 6 | Extract | SLM + `extract_notes.v1` | chunk + glossary | candidate notes JSON | schema-constrained; drop invalid items |
| 7 | Merge/ground | code + optional SLM | candidate notes + transcript | `notes.json` | reject quotes not found in transcript |
| 8 | Write minutes | SLM + `minutes.v1` | verified notes | `minutes.json` | schema validation; deterministic fallback |
| 9 | Render | code | minutes JSON | `minutes.md` | deterministic template |
| 10 | Brief script | SLM + `tts_brief.v1` | minutes JSON | `brief.txt` | fallback: deterministic template from summary + actions |
| 11 | TTS | Kokoro-82M | `brief.txt` | `brief.wav` | skip audio, keep text if TTS fails |
| 12 | Index | BM25 | transcript segments | in-memory keyword index | Q&A falls back to lexical scoring |
| 13 | Ask | SLM + `qa_grounded.v1` | question + top-k passages | answer + citations | abstain if retrieval is weak |

### Important rules

1. **Raw transcript is the source of truth.** The readable/cleaned version is for humans and prompts where appropriate, but evidence quotes are verified against the raw transcript.
2. **Extract before writing.** The extraction stage finds candidate facts with quotes. The minutes stage only organizes verified facts. This reduces hallucination and makes evaluation possible.
3. **Map-reduce, not one giant prompt.** A 60-minute meeting does not fit comfortably in a small model’s context. Extract per chunk, then merge.
4. **Sequential GPU use.** On 8 GB VRAM: ASR → unload → LLM extraction/minutes → TTS on CPU. A `ModelManager` should own load/unload.
5. **Fail closed.** If the minutes JSON is invalid or evidence grounding fails, produce a diagnostic, not a confident-looking document.

### Suggested defaults

- ASR: `large-v3-turbo`, `compute_type="int8_float16"`, `beam_size=5`, `condition_on_previous_text=False`, `no_speech_threshold=0.6`.
- LLM: `qwen2.5:7b-instruct` (Q4), `temperature=0.1` for extraction, `0.2` for minutes, `0.3` for the brief.
- Context: 8k tokens; chunk transcripts to stay under ~60% of context.
- Chunk size: 10 minutes or ~6,000 characters, with one-segment overlap.
- TTS: Kokoro `af_heart` or `am_michael`; sentence-by-sentence synthesis and playback to reduce perceived latency.
- Storage: `data/meetings/<meeting_id>/` for audio and artifacts; SQLite for meeting metadata. Retrieval uses BM25 over stored segments.

---

## 5. Functional requirements

- **FR1 — Record:** start/stop recording from CLI or UI; show input level and elapsed time; save 16 kHz mono WAV.
- **FR2 — Import:** accept WAV/MP3/M4A; convert with ffmpeg; reject unsupported/corrupt files with a clear message.
- **FR3 — Transcribe:** produce segments with start/end timestamps and text; support a glossary of names/terms.
- **FR4 — Extract:** identify candidate topics, decisions, action items, and open questions per chunk.
- **FR5 — Ground:** every decision/action must include a verbatim quote and timestamps; reject or flag unsupported items.
- **FR6 — Minutes:** produce schema-valid JSON and a readable Markdown rendering.
- **FR7 — Speak:** generate a 60–90 second WAV recap from the final minutes; play it in the app.
- **FR8 — Review:** edit participant names, action owners, and due dates; re-render Markdown without re-running ASR/LLM.
- **FR9 — Ask:** answer questions from the transcript with citations; abstain when the answer is absent.
- **FR10 — Export:** save Markdown, JSON, and audio; expose meeting metadata.
- **FR11 — Retention:** optionally delete raw audio after review; keep transcript/minutes.
- **FR12 — Diagnostics:** store model names, prompt versions, timings, token counts, and validation failures per meeting.

---

## 6. Non-functional requirements

- **NFR1 — Local:** no network calls during processing. Model downloads happen only during setup.
- **NFR2 — Latency:** ≤10 minutes for a 30-minute meeting on the target laptop; ≤2 minutes for a 3-minute demo clip.
- **NFR3 — Privacy:** audio and text stay on disk; no telemetry; document retention.
- **NFR4 — Reproducibility:** prompt versions, model names, and settings recorded with every output.
- **NFR5 — Portability:** Linux first; avoid hard dependencies on a specific desktop environment.
- **NFR6 — Human control:** every output is marked draft; no automatic sending.
- **NFR7 — Robustness:** a failed stage produces a useful error and preserves prior artifacts.

---

## 7. Output contract

Canonical schema: [../schemas/minutes.schema.json](../schemas/minutes.schema.json)

Example shape:

```json
{
  "meeting_id": "2026-11-12-club-board",
  "title": "Club Board — November",
  "language": "en",
  "started_at": "2026-11-12T18:30:00+01:00",
  "duration_s": 2712,
  "participants": [],
  "summary": "The board reviewed the event budget and agreed to move the workshop to December 5th.",
  "topics": [
    {
      "title": "Event budget",
      "summary": "Discussion of venue and catering costs.",
      "t_start": 420.0,
      "t_end": 980.0
    }
  ],
  "decisions": [
    {
      "text": "The workshop moves to December 5th.",
      "evidence": {
        "quote": "Let's move the workshop to December fifth, then.",
        "t_start": 1203.4,
        "t_end": 1210.2
      },
      "confidence": "high"
    }
  ],
  "action_items": [
    {
      "task": "Book the venue for December 5th.",
      "owner": "Sami",
      "due": "2026-11-20",
      "evidence": {
        "quote": "I'll book the venue by the twentieth.",
        "t_start": 1320.1,
        "t_end": 1326.8
      },
      "confidence": "high"
    }
  ],
  "open_questions": [
    {
      "text": "Do we have enough budget for catering?",
      "evidence": {
        "quote": "We still don't know if catering fits the budget.",
        "t_start": 1502.0,
        "t_end": 1508.5
      }
    }
  ],
  "next_meeting": null
}
```

**Grounding validator (pseudocode):**

```python
for item in minutes["decisions"] + minutes["action_items"]:
    quote = normalize(item["evidence"]["quote"])
    assert quote in normalize(raw_transcript)
    assert timestamps_overlap(item["evidence"], raw_segments, tolerance_s=5)
```

If validation fails: drop the item or mark `confidence: "low"` and surface it in a review queue. Never silently keep an unsupported claim.

---

## 8. Acceptance criteria

Phase 1 is done when all of these are true:

- [ ] A 30-minute English meeting WAV produces transcript, minutes JSON, minutes Markdown, and a 60–90 second WAV.
- [ ] End-to-end processing is ≤10 minutes on the target laptop.
- [ ] Minutes pass the JSON schema on the first or second attempt (100% after retry).
- [ ] ≥90% of decisions/actions have an evidence quote that appears in the transcript.
- [ ] ≥80% action-item recall and ≥80% precision on the golden set.
- [ ] The spoken brief is intelligible, 60–90 seconds, and contains no markdown/URLs.
- [ ] Q&A answers cite timestamps and abstain on at least 80% of unanswerable test questions.
- [ ] Wi-Fi-off run succeeds after models are cached.
- [ ] A reviewer can correct names/owners and re-export in under a minute.
- [ ] Demo runs in under 3 minutes with a precomputed fallback.

Thresholds are targets; record the baseline first and adjust once.

---

## 9. Evaluation plan

### Golden set (6 meetings)

| ID | Type | Length | Purpose |
|---|---|---|---|
| M1 | scripted, 2 speakers | 10 min | clean baseline; 5 decisions, 8 actions |
| M2 | scripted, 3 speakers, interruptions | 20 min | messy turn-taking; 8 decisions, 12 actions |
| M3 | real, consented | 30 min | realistic vocabulary and pacing |
| M4 | real, consented, noisy | 45 min | room noise, crosstalk |
| M5 | Tunisian-accented English | 20 min | accent robustness (still English) |
| M6 | long, topic shifts | 60 min | map-reduce and dedupe |

Annotate gold decisions/actions, owners, due dates, and evidence timestamps. For at least M1 and M2, create a gold transcript for WER.

### Metrics

- **Action recall / precision:** semantic match + owner/date accuracy when present.
- **Decision recall / precision:** same matching approach.
- **Evidence support rate:** quote found in raw transcript within ±5 s.
- **Faithfulness:** human 1–5 rating; report % of items rated ≥4.
- **JSON validity:** first-attempt and after-retry rates.
- **Latency:** total and per stage; peak VRAM.
- **TTS:** duration, pronunciation errors per 100 words, human MOS 1–5.
- **Q&A:** answer accuracy, citation accuracy, abstention rate on unanswerable questions.

### Ablations (this is the prompt-engineering material)

| # | Variable | Compare |
|---|---|---|
| A | Pipeline | direct “summarize this transcript” vs extract-then-write |
| B | Model | 3B vs 7B class |
| C | Prompt | zero-shot vs 2 few-shot examples |
| D | Grounding | evidence required vs optional |
| E | Temperature | 0.0 vs 0.3 |
| F | Chunk size | 5 vs 10 vs 15 minutes |
| G | Glossary | off vs on |

Report a results table and three findings. A prompt change counts only if it wins on the eval set without breaking grounding.

---

## 10. Demo script (election / presentation)

**Length:** 3 minutes.

1. **0:00–0:15** — Open the laptop. Turn off Wi-Fi. “Everything you’re about to see runs locally.”
2. **0:15–0:45** — Play a pre-recorded 3-minute mock meeting (or record 60 seconds live).
3. **0:45–1:30** — Process. Show the transcript with timestamps.
4. **1:30–2:15** — Show minutes: 3 decisions, 4 action items with owners and evidence quotes.
5. **2:15–2:45** — Click “Brief me.” Play the 60–90 second spoken recap.
6. **2:45–3:00** — Ask by voice: “What did we decide about the budget?” Show the answer + timestamp. Export Markdown.

**Fallback:** precomputed transcript, minutes, and audio. If live ASR fails, switch to the saved run and explain the failure honestly.

**Pitch line:** “The secretary’s job is not typing. It’s making decisions visible and follow-up unavoidable. Katib does the typing.”

---

## 11. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| ASR errors on names, accents, far-field audio | Wrong owners/facts | Glossary, mic placement, eval set, review UI, don’t promise verbatim |
| Hallucinated decisions | Trust destroyed | Evidence requirement, quote validator, human review, “unknown” policy |
| 8 GB VRAM OOM | Pipeline fails | Sequential loading, int8, 3B fallback, CPU TTS |
| Long meetings exceed context | Missing items | Map-reduce; hierarchical merge if notes exceed context |
| Invalid JSON | Broken output | Schema-constrained decoding, one retry, fail closed |
| TTS mispronounces names | Awkward demo | Pronunciation overrides; test names; fallback text |
| Privacy/consent | Ethical/legal problem | Notice, consent, local-only, retention policy |
| Scope creep | Never ships | Phase gates; no calendar/email/live captions in phase 1 |
| Demo failure | Bad election moment | Precomputed fallback; offline rehearsal |

---

## 12. Build order (suggested 10 working days)

| Day | Work package | Output |
|---|---|---|
| 1 | Environment, capture, VAD, 3-minute spike | End-to-end proof on 3 minutes |
| 2 | ASR wrapper + transcript JSON + glossary | `transcript.json` |
| 3 | Chunking + Ollama client + schema validator | Valid JSON from a chunk |
| 4 | Extraction prompt + merge/grounding | `notes.verified.json` |
| 5 | Minutes prompt + Markdown renderer | `minutes.json` / `.md` |
| 6 | TTS brief + text normalization | `brief.wav` |
| 7 | CLI + SQLite + exports | `record / process / brief / ask` |
| 8 | Golden set + baseline + first ablations | `evals/results.md` |
| 9 | Gradio demo + text Q&A | Demo UI |
| 10 | Voice Q&A, rehearsal, README/demo video | Election-ready demo |

Stretch: diarization (WhisperX + pyannote), speaker naming, agenda-aware minutes.

---

## 13. After phase 1

### Phase 1.5
- Diarization + speaker naming UI.
- Agenda input: align topics to the secretary’s agenda.
- Meeting archive: search across meetings.
- Voice Q&A and OGG/Opus voice-note export for WhatsApp.
- Optional live transcript view.

### Phase 2
- Robustness on real/noisy meetings; meeting-type presets.
- Packaging: one-command install; model download manager.
- Encryption at rest; retention controls; consent flow.
- Better review/edit UI.

### Phase 3
- Tunisian Arabic + English/French code-switching.
- Data collection with consent, ASR adaptation/fine-tuning, normalization.
- Dialect-aware prompts and evaluation.
- TTS research: voice cloning with consent or a fallback voice.

---

## 14. Resolved for the MVP

1. **Demo:** synthetic meeting first; a recorded fallback is available via `data/demo/`.
2. **UI:** CLI + Gradio.
3. **Diarization:** deferred to phase 1.5; owners are `null` unless explicitly named.
4. **Real meetings:** add later, with consent.
5. **Agenda input:** implemented as optional input.
6. **UI language:** English.
7. **Project name:** Katib.
