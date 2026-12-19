# Katib — System Architecture

![Katib system architecture](architecture.svg)

*A local, evidence-grounded meeting secretary. The LLM proposes structured JSON; Python grounds, validates, and renders it.*

## Three lanes

- **Write path** (center): audio → faster-whisper transcript → chunks → per-chunk LLM extraction → quote grounding → merge/dedupe → minutes → schema validation → Markdown → spoken brief.
- **Read path** (right): `ask()` → BM25 retrieval → grounded Q&A prompt → schema-constrained JSON → citation validation → answer or refusal.
- **Trust contract** (top right): no quote → no claim; schema first, prose second; no diarization → no invented speakers or owners; failures fall back deterministically with warnings.

## Color key

| Color | Meaning |
|---|---|
| Blue | Deterministic Python orchestration |
| Green | Local model / audio |
| Orange | LLM / prompt |
| Pink | Grounding or schema gate |
| Gray | Data artifact |
| Teal | Storage |
| Purple | Speech output |
| Dashed red | Deterministic fallback |

`F` marks a stage with a deterministic fallback. `G` marks a grounding or schema gate.

## Source of truth

The diagram maps the implementation in `src/katib/`:

- `pipeline.py` — orchestration, chunking, minutes, Q&A, date/participant normalization
- `asr.py` — faster-whisper wrapper and CUDA → CPU retry
- `llm.py` — Ollama JSON-schema client
- `grounding.py` — quote lookup, evidence validation, dedupe
- `fallback.py` — deterministic no-LLM path
- `storage.py` — SQLite + artifacts
- `tts.py` — Kokoro speech
- `cli.py` / `ui.py` — entry points

The SVG is self-contained; `architecture.png` is a rendered preview.
