# Katib (working name)

**A local, voice-first meeting secretary.** It listens to a meeting, writes evidence-linked minutes, extracts decisions and action items, and reads back a 60–90 second briefing. Everything runs on your laptop; no audio or text leaves the machine.

> *Katib* (كاتب) means “writer / secretary” in Arabic. The name is a placeholder — easy to change.

---

## Why this exists

The secretary’s real job is not typing. It is making sure decisions are recorded and follow-ups do not disappear. Typing minutes is the tax.

Katib removes the tax:

- **After a 45-minute meeting:** get a draft in minutes, review it, send it.
- **For the club:** a searchable memory of past decisions; a spoken recap for people who missed the meeting.
- **For the project:** a concrete prompt-engineering case study — structured outputs, grounding, map-reduce, and an evaluation harness.

The pitch is not “AI replaces the secretary.” It is: **“The secretary’s job is judgment and follow-up. The typing should be automated.”**

---

## Quickstart

Katib runs natively on **Linux** (Debian/Ubuntu) and **Windows 10/11**, from the same
code. Neither needs sudo nor administrator rights.

### Windows 10/11

1. Double-click **`windows-install.cmd`** (once). It installs `uv`, Python 3.12 and the
   dependencies in `.venv` (microphone support included), the CUDA 12 libraries if
   `nvidia-smi` sees an NVIDIA card, asks which Whisper model to use (quality / balanced /
   speed / low memory, with sizes; Enter keeps the one recommended for this PC), downloads
   it with the Kokoro voice, installs Ollama for your user account, puts a **Katib**
   shortcut on the desktop, then runs `katib doctor`. If an older Katib library is found
   (for example `Desktop\katib\data`), it shows what could be imported, without copying.
2. Double-click the **Katib** shortcut (or `windows-start.cmd`) each time: it checks the
   installation, starts Ollama if installed and opens http://127.0.0.1:7860. If Katib is
   already running, it just opens it. Close the window to stop Katib.

Messages are in English; add `-Lang fr` for French (`windows-install.cmd -Lang fr`).

The same from PowerShell (the `Makefile` equivalent is `tasks.ps1`):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\bootstrap.ps1     # -Whisper speed, -Cpu, -SkipModels, -SkipOllama, -NoShortcut, -NoMic, -BuildWeb, -Lang fr
.\.venv\Scripts\katib doctor --gpu-probe
.\.venv\Scripts\katib demo --fast
.\.venv\Scripts\katib ui --open
.\.venv\Scripts\katib mic --test                          # list microphones, check the level
.\.venv\Scripts\katib import-library                      # preview an older library (add --apply to copy)
powershell -ExecutionPolicy Bypass -File tasks.ps1 test        # or: setup, ui, mic, import, eval, eval-llm, clean…
```

The web interface is shipped already built: Node.js is only needed to change `web/`
(`scripts\build_web.ps1`). Details and troubleshooting: [TUTORIAL.md, section 1b](TUTORIAL.md#windows).

### Linux (Debian/Ubuntu)

```bash
cd ~/Milky-Pers/Milky-Proj/katib

# One-time setup (no sudo): uv + Python env, GPU libraries if an NVIDIA GPU is
# visible, Whisper large-v3-turbo + Kokoro downloads, Ollama check, web build
bash scripts/bootstrap.sh
.venv/bin/katib doctor --gpu-probe

# Speech-to-text only (no LLM, no TTS)
.venv/bin/katib transcribe data/demo/fake_meeting.wav

# Fast smoke test: synthetic meeting + gold transcript + local LLM + TTS
.venv/bin/katib demo --fast

# Full path: synthetic meeting → Whisper → minutes → brief
.venv/bin/katib demo

# Ask a grounded question
.venv/bin/katib ask <meeting_id> "What did we decide about the workshop?" --speak

# Build the local React UI once (Node.js 20+)
bash scripts/build_web.sh

# Local web UI at http://127.0.0.1:7860
.venv/bin/katib ui

# Tests (no GPU, Ollama or network needed) and evaluation against eval/gold
make test
.venv/bin/katib eval --mode rules      # or --mode llm --runs 3 with Ollama running
```

Full walkthrough, troubleshooting, and file layout: **[TUTORIAL.md](TUTORIAL.md)**.

The pipeline is implemented in `src/katib/`. The documents below are the design
and prompt-engineering rationale, not just a plan.

---

## Katib 2: reliability first

Katib 2 (December 2026) rebuilt the pipeline around one rule: **a draft may miss
something, but it must never invent it.**

- **Verified quotes.** Every decision, action and question carries a quote that the
  code finds in the transcript (exact, or fuzzy ≥ 0.82 mapped back to the verbatim
  words). Items whose quote cannot be found are rejected and listed in `notes.json`.
- **Timestamps computed by code.** `[mm:ss]` comes from the segment (and words) that
  contain the quote, never from the model.
- **Owners checked against the sentence.** The code distinguishes the speaker, the
  owner, the recipient and people merely mentioned: "Nour will … send it to me" →
  owner Nour, recipient the speaker; "I'll ask the treasurer" → owner the speaker,
  treasurer only mentioned. Without a speaker label, "I'll …" gives an **unknown**
  owner, never a guess. Deadlines are only kept when they are in the quote.
- **Stable output.** Temperature 0, fixed seed, JSON-schema output, one retry with the
  validation errors, deterministic de-duplication. Commitments found by rules but
  forgotten by the model are added back, flagged `added_by_rules`.
- **Languages.** English, French and Tunisian darija with code-switching. Each segment
  gets its own language; darija in Latin script (3/7/9) is never treated as Arabic;
  darija written in Arabic script is transliterated to Latin script (original kept).
  You choose the language of the minutes (fr, en, ar).
- **Human review.** Minutes are a **draft** until marked reviewed; owners and
  deadlines can be corrected and false positives removed (kept in `meta.json`).
- **Nothing is lost.** Meetings from Katib v1 are read as they are; the first time
  Katib 2 rewrites one of their files, the original is copied to `v1/` in the meeting
  folder. Deleting a meeting moves it to `data/trash/`.

Measured on the reference set in `eval/gold/` (rules mode, no LLM): see
`eval/results/` and the report in `docs/katib-2.md`.

---

## The phase-1 contract

**Input:** a 10–60 minute meeting recording in English, French or Tunisian darija,
code-switching included (laptop mic, browser mic or uploaded WAV/MP3/M4A/OGG/WEBM).

**Output:**

1. `transcript.json` — timestamped transcript.
2. `minutes.json` + `minutes.md` — summary, topics, decisions, action items, open questions. Every decision and action item carries a verbatim evidence quote and timestamps.
3. `brief.wav` — a 60–90 second spoken recap, synthesized locally.
4. **Optional:** ask questions about the meeting by text or voice; answers cite timestamps.

**Constraints:** fully local after setup, no cloud APIs, no network call while a meeting
is processed (Whisper loads with `local_files_only`, Ollama must be on 127.0.0.1),
human-reviewed draft, works on the target laptop (8 GB VRAM).

---

## Live captions and minutes

In the web UI (French), **En direct** streams your microphone over a WebSocket to the
local server as 16 kHz PCM and shows approximate captions while you speak (a word is
committed once two consecutive decodes agree). Stopping saves the recording and runs
one full-quality pass over it. The switch **Rédiger le compte rendu automatiquement**
decides whether minutes and the brief are written right away (default) or later from
the meeting page (**Rédiger le compte rendu**). Processing progress is pushed to the
page over a WebSocket.

The web UI has a complete light mode (**Mode clair / Mode sombre** in the header).

To separate voices, turn on **Séparer les voix** before processing. Katib groups similar
voices locally as Pers A, Pers B…; it never guesses who they are. Name them from the
meeting page (Pers A → Sami): the name replaces the label in the transcript and in every
action.

---

## What phase 1 is not

- Live captions are approximate; the saved transcript is redone at full quality.
- Not autonomous. It drafts; the secretary approves and sends.
- Not a calendar/email bot.
- Speaker labels group similar local voices into Pers A/B/C; Katib never
  guesses a person's name — you rename each group yourself.

---

## Architecture

```text
 microphone / WAV
        │
        ▼
 [ASR] faster-whisper + built-in VAD ──► transcript.json (t_start, t_end, text)
        │
        ▼
 [chunk] ~10 min windows, one-segment overlap ──► transcript chunks
        │
        ▼
 [rules] commitment candidates (first person, named subject, request, proposal+agreement)
        │
        ▼
 [SLM map] extract_notes.v2 ──► decisions / actions / questions + quotes + candidate review
        │
        ▼
 [ground] code: find quotes, timestamps from segments, owner/recipient/deadline checks,
        │       rules add forgotten commitments, dedupe ──► notes.json
        ▼
 [SLM reduce] minutes.v2 (summary + topics only, numbers/names checked)
        │                 ──► minutes.json (schema-validated) + minutes.md
        │                         │
        │                         ▼
        │                  [TTS] tts_brief.v2 ──► brief.txt + brief.wav
        ▼
 SQLite + files ◄── [retrieval] BM25 over segments ◄── ask (text / voice)
```

There are **two loops**:

- **Capture loop:** record live (captions appear as you speak) or upload → transcribe → review → **write minutes on demand** → speak the brief.
- **Memory loop:** ask → retrieve passages → grounded answer with citations → speak the answer.

The capture loop is the product. The memory loop is the demo magic.

A visual map of the same architecture is in [docs/architecture.md](docs/architecture.md).

---

## Stack (implemented defaults)

Target machine: RTX 5050 Laptop GPU, 8 GB VRAM, 15 GB RAM, 20 cores, Debian 13. Windows 10/11 is supported with the same code (PowerShell scripts, CUDA DLLs from pip).

| Layer | Default choice | Fallback / note |
|---|---|---|
| Audio capture | `sounddevice` + `soundfile` | upload files; bundled `ffmpeg` for import |
| VAD | faster-whisper built-in VAD | disable in the ASR call if needed |
| ASR | `faster-whisper` `large-v3-turbo`, `int8_float16` on GPU | `float16` when the card refuses int8, then CPU `int8` |
| Diarization | Local MFCC + agglomerative voice grouping when enabled | speakers stay `null` when off |
| LLM runtime | Ollama | deterministic no-LLM fallback |
| LLM | `qwen2.5:7b-instruct` (default, already on this machine) | smaller Qwen/Gemma for speed; deterministic no-LLM fallback |
| Retrieval | BM25 over transcript segments | no vector index in the MVP |
| TTS | Kokoro-82M (ONNX), English and French voices | no Arabic voice: Arabic briefs stay text |
| Exports | Markdown, text, WhatsApp, Word, PDF, JSON, OGG brief | — |
| UI | CLI + React/FastAPI web app (French), WebSocket progress and live captions | CLI only if Node.js is missing |
| Storage | SQLite + JSON/Markdown/WAV files | everything inspectable on disk |
| Environment | local `uv` + Python 3.12 venv, Linux or Windows | no sudo / admin rights, no system Python changes |

### Hardware notes

- 8 GB VRAM is enough, but **run GPU stages sequentially**: transcribe, unload ASR, then run the LLM, then synthesize speech on CPU.
- RTX 50-series needs a recent CUDA/cuDNN pair for CTranslate2, which also disables int8 on some of these cards. With `compute_type = "auto"` Katib asks CTranslate2 what the card supports (int8_float16, else float16), retries in float16, and only then falls back to CPU, so the demo still works without a system CUDA toolkit.
- **Windows:** the same pip packages ship `cublas64_12.dll` and `cudnn64_9.dll` in `site-packages\nvidia\*\bin`. Katib adds those folders to the DLL search path (`os.add_dll_directory` + the process `PATH`) before loading Whisper: no CUDA Toolkit, no PATH edits, no admin rights. An NVIDIA driver recent enough for CUDA 12 is the only requirement.
- This machine needs **no sudo**: `scripts/bootstrap.sh` installs a local `uv`, a Python 3.12 `.venv`, a bundled `ffmpeg` (via `imageio-ffmpeg`), and — when `nvidia-smi` sees a GPU — the pip CUDA libraries (`nvidia-cublas-cu12`, `nvidia-cudnn-cu12`) that Katib preloads, which fixes the old `libcublas.so.12 is not found` CPU fallback.
- System packages are optional. Install `ffmpeg`/`espeak-ng` only if you prefer the system copies.

Manual setup without the bootstrap script:

```bash
curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$PWD/.tools/uv" sh
.tools/uv/uv venv --python 3.12 .venv
.tools/uv/uv pip install --python .venv/bin/python -e '.[ui,export,gpu,dev]'
.venv/bin/python scripts/download_whisper.py      # large-v3-turbo into data/models/whisper/
.venv/bin/python scripts/download_kokoro.py
bash scripts/start_ollama.sh
bash scripts/build_web.sh
```

On Windows, the same steps with `.venv\Scripts\python.exe` and the `.ps1` scripts:

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[ui,export,gpu,dev]"
.venv\Scripts\python scripts\download_whisper.py
.venv\Scripts\python scripts\download_kokoro.py
powershell -ExecutionPolicy Bypass -File scripts\start_ollama.ps1
```

---

## Repo layout

```text
katib/
├── README.md, TUTORIAL.md, config.example.toml, Makefile
├── windows-install.cmd, windows-start.cmd, tasks.ps1   # Windows: setup, start, Makefile equivalent
├── docs/                       # design notes, prompt engineering, Katib 2 report
├── prompts/                    # *.v2.md in use (front matter + system/user); v1 kept for history
├── schemas/                    # transcript / notes / minutes + llm/ output schemas
├── src/katib/
│   ├── config.py               # settings: defaults, config.toml, KATIB_* variables
│   ├── audio.py                # ffmpeg conversion to 16 kHz WAV, OGG, mic
│   ├── asr.py                  # faster-whisper, per-segment language, CUDA→CPU
│   ├── language.py             # en / fr / darija detection, Arabic→Latin darija
│   ├── diarize.py              # local voice grouping (Pers A, Pers B…)
│   ├── chunking.py             # ~10 min windows, one-segment overlap
│   ├── commitments.py          # rule-based commitment candidates
│   ├── attribution.py          # speaker / owner / recipient / mentioned
│   ├── dates.py                # deadlines from the quote only
│   ├── llm.py, prompts.py, schema.py   # Ollama client, prompts, validation
│   ├── extraction.py           # notes: model + rules + grounding
│   ├── grounding.py            # quote search, timestamps, checks, dedupe
│   ├── fallback.py             # deterministic no-LLM path
│   ├── summarize.py, render.py # minutes, brief, Markdown/text/WhatsApp
│   ├── tts.py                  # Kokoro wrapper
│   ├── storage.py              # SQLite (WAL) + meeting folders + v1 migration
│   ├── retrieval.py            # BM25, cited answers, refusal
│   ├── pipeline.py, jobs.py    # capture/memory loops, background jobs
│   ├── live.py                 # live captions (LocalAgreement)
│   ├── export.py               # md, txt, WhatsApp, docx, pdf, json, ogg
│   ├── evaluate.py, demo.py    # gold evaluation, synthetic demo
│   ├── web.py                  # FastAPI + WebSockets + built React app
│   └── cli.py                  # katib commands
├── web/                        # React + Vite source (builds into src/katib/webui)
├── scripts/                    # bootstrap, build_web, start_ollama (.sh Linux, .ps1 Windows), start_katib.ps1, download_whisper/kokoro, run_demo
├── eval/gold/                  # reference annotations + frozen transcripts
├── tests/                      # pytest, offline (fake Whisper, fake Ollama)
└── data/                       # your meetings (never deleted; trash in data/trash/)
```

---

## Build order

1. **Spike (1–2 days):** record 3 minutes, transcribe, summarize with one prompt, speak the result. No UI, no database.
2. **Transcript layer:** capture → VAD → ASR → `transcript.json` with timestamps and glossary support.
3. **Prompt layer:** chunking → extraction → merge/grounding → minutes JSON → Markdown.
4. **Voice layer:** TTS brief + text normalization + playback.
5. **Storage/CLI:** SQLite, exports, `record / transcribe / process / brief / ask` commands.
6. **Evaluation:** 5–6 golden meetings, baseline metrics, prompt ablations.
7. **Demo:** React/FastAPI web app, voice Q&A, rehearsal with a pre-recorded fallback.

Detailed plan: [docs/phase-1.md](docs/phase-1.md)

---

## Definition of done (phase 1)

- A 30-minute English meeting produces valid minutes JSON, Markdown, and a 60–90 second WAV in **≤10 minutes**, fully offline.
- **≥80% action-item recall** and **≥80% precision** on the evaluation set (target; tune after baseline).
- **100% schema validity** after one retry; **≥90% evidence grounding** (quotes actually appear in the transcript).
- The user can correct names/owners and re-export without re-running the whole pipeline.
- A 3-minute live demo completes in under 3 minutes, with a precomputed backup.

---

## Roadmap

| Phase | Focus |
|---|---|
| 0 | Spike: prove the loop on 3 minutes of audio |
| **1** | **English MVP: minutes + action items + spoken brief + grounded Q&A** |
| 1.5 | Agenda-aware minutes, meeting archive, voice Q&A, WhatsApp-style OGG recap (**done in Katib 2**); voice enrollment (to do) |
| 2 | Robustness on real/noisy meetings, presets, packaging, encryption, consent flow |
| 3 | Tunisian Arabic + English/French code-switching: per-segment languages and Latin-script darija **done in Katib 2**; Whisper fine-tuning on darija and TTS research remain |

### Phase 3 warning

Tunisian dialect is not a prompt tweak. Whisper has little Tunisian training data, code-switching is hard, and local Tunisian TTS is close to nonexistent. Phase 3 is a data-collection and model-adaptation track. Keep language as a parameter now; do not hard-code English assumptions into the schema or storage layer.

---

## Privacy and consent

- Record only with the knowledge and consent of participants. A club meeting may require board approval.
- Keep audio local. Default retention: delete raw audio after the transcript is approved, unless the user opts in.
- Mark outputs as **draft** until a human reviews them.
- Add a visible recording indicator and a one-line consent notice in the demo.
- No network calls during processing. Test this with Wi-Fi off.

---

## Decisions for the MVP

1. **Name:** *Katib*.
2. **UI:** CLI + a React/FastAPI web app served locally (French interface). The Gradio interface was removed in Katib 2.
3. **Diarization:** optional local voice grouping (Pers A, Pers B…), renamed by the user. Owners stay unknown unless the sentence or the speaker label supports them.
4. **Language:** English, French and Tunisian darija (Latin script) with code-switching; the minutes language is chosen per meeting.
5. **Demo data:** synthetic meetings first. Real recordings require consent.
6. **Agenda:** accepted as optional input and passed to the minutes prompt.
7. **Retrieval:** BM25 over transcript segments. A vector index is a later upgrade.
