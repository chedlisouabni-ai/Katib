# Prompt Engineering Case Study — Katib

This document is the “prompt engineering material” layer of the project. The application is a local meeting secretary; the craft is making a small local model produce **trustworthy structured output** from long, noisy transcripts.

The interesting part is not calling Whisper or Kokoro. It is the contract between the model, the transcript, and the human reviewer.

---

## 1. Why this is a prompt-engineering project

A local 7B model will happily invent a decision that was never made. A 60-minute meeting will not fit in its context. A JSON response will occasionally be malformed. The secretary will not trust a tool that sounds confident and is wrong.

So the project is built around four prompt-engineering problems:

1. **Extraction under uncertainty** — find decisions/actions, or say “none.”
2. **Long-context reduction** — map-reduce without losing evidence.
3. **Structured generation** — JSON that validates and renders.
4. **Grounding** — every claim must point to a quote and a timestamp.

Those four problems are the presentation. The meeting secretary is the concrete use case.

---

## 2. The rules

1. **The transcript is the only source of truth.**
   Every decision and action item includes a verbatim quote and timestamps. If the model cannot point to it, it does not belong in the minutes.

2. **Extract, then write.**
   The extraction prompt is exhaustive and evidence-focused. The minutes prompt is selective and prose-focused. Do not ask one prompt to do both.

3. **Schema first, prose second.**
   Generate JSON, validate it, then render Markdown deterministically. Never parse prose with regex.

4. **Map-reduce for long meetings.**
   Extract notes per 6–10 minute chunk, merge and dedupe, then write the final minutes. Never stuff a 60-minute transcript into one prompt.

5. **“Unknown” is a valid answer.**
   Owners and due dates are `null` unless explicitly stated. “No decisions were recorded” is a correct output. Guessing is a failure.

6. **Low temperature for facts, slightly higher for prose.**
   Extraction: 0.0–0.1. Minutes: 0.2. Spoken brief: 0.3. Fix the seed where the runtime allows it.

7. **Prompts are code.**
   Version them, record the model and settings, test them, and never edit a released prompt in place.

8. **A human reviews the draft.**
   The system drafts; the secretary approves. This is a product requirement, not a disclaimer.

---

## 3. Prompt pipeline

```text
transcript chunks
      │
      ▼
extract_notes.v1        (map: facts + quotes, per chunk)
      │
      ▼
code: dedupe, validate quotes, resolve timestamps
      │
      ▼
minutes.v1              (reduce: structured minutes)
      │
      ├──► minutes.md   (deterministic renderer)
      │
      └──► tts_brief.v1 (spoken script)
                 │
                 ▼
            Kokoro TTS

question + retrieved passages
      │
      ▼
qa_grounded.v1          (answer + citations, or abstain)
```

| Prompt | Stage | Input | Output | Temp. | Why separate |
|---|---|---|---|---|---|
| `extract_notes.v1` | map | transcript chunk + glossary | facts JSON | 0.1 | Exhaustive recall, evidence focus |
| `minutes.v1` | reduce | verified notes | minutes JSON | 0.2 | Selection, structure, neutral prose |
| `tts_brief.v1` | render | minutes JSON | plain text | 0.3 | Speech rhythm, no markdown |
| `qa_grounded.v1` | answer | question + passages | answer JSON | 0.1 | Abstention and citations |

There is intentionally **no separate “summarize everything” prompt**. That is the failure mode.

---

## 4. Prompt catalog

### 4.1 `extract_notes.v1`

**Job:** find candidate topics, decisions, action items, and open questions in one transcript chunk.

**Critical instructions:**
- Use only the transcript.
- Quote verbatim, ≤30 words.
- Decisions require explicit agreement, not a suggestion.
- Action items require an explicit commitment; owner only if named.
- Duplicates are allowed; a later stage dedupes.
- Empty arrays are valid.

**Why:** extraction is the recall stage. It should over-collect *with evidence* rather than write beautiful prose.

### 4.2 `minutes.v1`

**Job:** turn verified notes into a concise, neutral minutes document.

**Critical instructions:**
- Use only the supplied notes.
- Do not invent context, motives, or attendees.
- Preserve names and glossary terms exactly.
- Use `null` / “not recorded” for unknown owners and dates.
- Output JSON matching the schema.

**Why:** the writer should not see raw transcript noise. It organizes verified facts; it does not discover them.

### 4.3 `tts_brief.v1`

**Job:** write a 60–90 second spoken recap for a local TTS voice.

**Critical instructions:**
- 120–180 words, short sentences, active voice.
- No markdown, bullets, URLs, emoji, or JSON keys.
- Expand numbers, dates, and abbreviations for speech.
- Lead with the meeting and the most important decision.
- End with where the full minutes are saved.

**Why:** written minutes and spoken briefs are different genres. A TTS voice reading bullet points is painful.

### 4.4 `qa_grounded.v1`

**Job:** answer a question from retrieved transcript passages, with citations, or abstain.

**Critical instructions:**
- Use only the passages.
- Cite timestamps for every factual sentence.
- If passages conflict, say so.
- If evidence is insufficient, return `found: false` and the exact abstention sentence.
- Keep the answer under 120 words.

**Why:** a meeting assistant that guesses is worse than one that says “I couldn’t find that.”

---

## 5. Output contract and grounding validator

Schemas:

- [`schemas/notes.schema.json`](../schemas/notes.schema.json)
- [`schemas/minutes.schema.json`](../schemas/minutes.schema.json)

Validation is layered:

1. **JSON parse** — did the model return parseable JSON?
2. **Schema validation** — required fields, types, enums, no extra fields.
3. **Quote grounding** — normalize whitespace/case and verify the quote appears in the raw transcript.
4. **Timestamp consistency** — evidence timestamps overlap the quoted segment within ±5 seconds.
5. **Semantic faithfulness** — human review or a local NLI check: does the quote support the claim?

Layer 3 is the highest-value trick in the project. It turns “the model said so” into “here is the receipt.”

```python
def validate_item(item, raw_transcript, segments):
    quote = normalize(item["evidence"]["quote"])
    if quote not in normalize(raw_transcript):
        return "unsupported_quote"
    if not overlaps(item["evidence"], segments, tolerance_s=5):
        return "bad_timestamp"
    return None
```

On failure:

- First attempt: retry the same prompt once with the validation error appended.
- Second failure: drop the item and add it to a review queue.
- Never silently keep it.

---

## 6. Versioning

Every prompt file starts with YAML front matter:

```yaml
---
id: extract_notes
version: 1
model: qwen-7b-class-instruct-q4_K_M
temperature: 0.1
top_p: 0.9
schema: schemas/notes.schema.json
changelog: initial version
---
```

Rules:

- File name includes the major version: `extract_notes.v1.md`.
- A released prompt is immutable. Changes create `v2`.
- Every meeting record stores prompt IDs + versions + model names + settings.
- An eval result without prompt versions is not reproducible.

This is also good material for a write-up: “we changed one instruction, grounding improved from X to Y.”

---

## 7. Evaluation harness

### 7.1 Golden set

See [phase-1.md](phase-1.md) for the six-meeting set. Annotate:

- decisions (text, timestamp, evidence quote)
- action items (task, owner, due, timestamp, evidence quote)
- open questions
- optional: full transcript for WER on two meetings

### 7.2 Metrics

| Metric | Definition | Target |
|---|---|---|
| Action recall | matched gold actions / gold actions | ≥80% |
| Action precision | matched predicted actions / predicted actions | ≥80% |
| Decision recall | matched gold decisions / gold decisions | ≥80% |
| Evidence support | items with valid quote + timestamp / all items | ≥90% |
| Faithfulness | items rated ≥4/5 by a human | ≥90% |
| JSON validity | valid first attempt / calls | ≥95% |
| JSON validity after retry | valid after one retry / calls | 100% |
| Latency | end-to-end for 30-min meeting | ≤10 min |
| Abstention | correct “not found” on unanswerable Q&A | ≥80% |

Do not use ROUGE as the primary metric. Meeting minutes are structured extraction, not a summarization benchmark.

### 7.3 Ablations

Run these in order; stop when the budget runs out.

| # | Compare | Question |
|---|---|---|
| A | direct summary vs extract-then-write | Does decomposition reduce hallucination? |
| B | 3B vs 7B | Is the bigger model worth the latency? |
| C | zero-shot vs 2 few-shot examples | Does style prompting help extraction? |
| D | evidence required vs optional | Does grounding hurt recall? |
| E | temperature 0.0 vs 0.3 | Is there any benefit to sampling? |
| F | chunk 5 vs 10 vs 15 min | Where is the recall/context sweet spot? |
| G | glossary off vs on | How much do names/terms improve? |

Report a table plus three findings. Example format:

```text
| Config | Action recall | Action precision | Evidence support | Latency |
|---|---|---|---|---|
| 7B, extract-first, evidence | 0.84 | 0.81 | 0.96 | 6m 40s |
| 7B, direct summary | 0.61 | 0.58 | 0.72 | 4m 10s |
| 3B, extract-first, evidence | 0.71 | 0.76 | 0.91 | 3m 20s |
```

The story writes itself: decomposition costs latency but buys trust.

---

## 8. Failure modes and fixes

| Failure | Symptom | Fix |
|---|---|---|
| Hallucinated decision | Confident claim with no quote | Evidence requirement + validator + review |
| Merged distinct actions | Two owners collapsed into one item | Timestamp-aware merge; ask for one item per commitment |
| Wrong owner | “I’ll do it” assigned to the wrong speaker | Diarization + speaker naming; otherwise `null` |
| Guessed due date | “Next week” turned into a concrete date | Only explicit dates; store natural language if ambiguous |
| Missed implicit action | “Someone should…” not captured | Separate “suggested actions” section; do not treat as commitment |
| Quote drift | Paraphrase instead of verbatim | “Copy exactly” instruction + grounding validator |
| JSON truncation | Unterminated output | Limit item counts, increase context, schema-constrained decoding |
| Over-summarization | Nuance lost | Keep evidence quotes; include open questions |
| TTS mispronunciation | Names/numbers read badly | Text normalization + pronunciation overrides |
| Retrieval miss | Q&A says “not found” incorrectly | Hybrid search (keyword + vector), larger k, test set |

---

## 9. Tunisian dialect readiness (phase 3, not phase 1)

Do not hard-code English assumptions. Keep these interfaces language-aware from day one:

- `meeting.language` and optional per-segment language.
- Glossary is a list of terms, not an English-only word list.
- Prompt files have a locale variant, not a fork of the whole app.
- ASR engine is swappable; TTS voice is configuration.
- Storage keeps the original script/orthography; display normalization is a separate layer.

Why phase 3 is hard:

- **ASR data:** Whisper has limited Tunisian Arabic coverage; code-switching between Tunisian, French, and English is common and poorly handled by language-ID assumptions.
- **Orthography:** Tunisian can be written in Arabic script or Arabizi (Latin digits). Pick an internal representation and normalize for display/search.
- **Prompts:** a dialect-aware summarizer needs examples and a glossary; direct translation to MSA can lose meaning.
- **TTS:** local Tunisian TTS is the hardest part. Realistic options are a consented voice-cloning fine-tune (license and ethics check) or a fallback voice in MSA/French/English while the text stays dialectal.

Phase 3 plan: collect 5–10 hours of consented, transcribed meetings; establish a dialect eval set; compare zero-shot, glossary-conditioned, and fine-tuned ASR; then evaluate prompts and TTS separately. Treat each as its own experiment, not one big launch.

---

## 10. What to present

If this is for a prompt-engineering course, portfolio, or election demo, show:

1. **The pipeline diagram** — where the model is, where code is, where the human is.
2. **One prompt before/after** — e.g., adding the evidence requirement.
3. **The eval table** — one surprising finding (likely: extract-first is slower but far more faithful).
4. **The grounding validator** — the “receipt” idea is memorable.
5. **A live 3-minute demo** — record → minutes → spoken brief → question.
6. **Honest limitations** — English only, draft output, dialect later.

The strongest sentence for the write-up:

> “We did not prompt a model to write minutes. We prompted it to find evidence, then wrote the minutes from verified evidence.”
