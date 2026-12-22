# Katib

**A meeting secretary that runs entirely on your computer.** Katib records or imports a
meeting, transcribes it, writes the minutes with a quote behind every decision and action,
reads you a short summary, and answers questions about what was said. No cloud, no account:
the audio and the text never leave the machine.

> *Katib* (كاتب) means "writer" or "secretary" in Arabic.

Version 2.0.0 · Windows 10/11 and Linux · interface in English and French · meetings in
English, French and Tunisian darija, mixed or not

**Contents:** [What it does](#what-it-does) · [Install on Windows](#install-on-windows) ·
[Install on Linux](#install-on-linux) · [Everyday use](#everyday-use) ·
[Why you can check the minutes](#why-you-can-check-the-minutes) · [How it works](#how-it-works) ·
[Configuration](#configuration) · [Command line](#command-line) ·
[Your data](#your-data-and-privacy) · [Tests and limits](#what-is-tested-and-what-is-not) ·
[Development](#development)

---

## What it does

| | |
|---|---|
| **Record or import** | Live recording with provisional captions, or a file: WAV, MP3, M4A, OGG, OGA, Opus, WebM, FLAC, AAC, WMA, and the sound of MP4 and MKV videos. |
| **Transcript** | Each word is highlighted as it is played. Click a word to hear it. Doubtful words are marked. |
| **Voices** | Voices are grouped as Pers A, Pers B… You give them their names; Katib never guesses who is speaking. |
| **Minutes** | Summary, topics, key points, decisions, actions (owner, recipient, deadline) and open questions, in French, English or Arabic. |
| **Corrections** | Edit or remove an item, undo, mark the minutes as reviewed, go back to a previous version. |
| **Audio summary** | A short spoken recap in English or French. |
| **Questions** | Ask about a meeting; the answer shows the passages it comes from. |
| **Exports** | Word, PDF, Markdown, text, WhatsApp text, JSON, and the audio summary as OGG. |
| **Library** | Search titles and spoken words, filter, rename, move to the trash and restore. |

---

## Install on Windows

You need Windows 10 or 11, an Internet connection for the installation, and about 7 GB of
free disk space for the models. An NVIDIA card is strongly recommended but not required.
No administrator rights, no CUDA Toolkit and no Node.js are needed.

1. **Double-click `windows-install.cmd`** (once). It installs Python and the dependencies in
   the project folder, asks which transcription model you want, downloads it with the
   reading voice, installs Ollama and the Qwen model, creates a **Katib** shortcut on the
   desktop, and checks the result.
2. **Double-click the Katib shortcut** (or `windows-start.cmd`) each time you want to use it.
   Your browser opens on <http://127.0.0.1:7860>. If that port is busy, Katib takes the next
   free one.
3. In **Settings → Models**, download the voice model (26 MB) if you want voices to be
   separated.

Closing the Katib window stops the application.

| Profile | Whisper model | Download | For |
|---|---|---|---|
| `quality` | large-v3 | 3.1 GB | best accuracy, slowest |
| `balanced` | large-v3-turbo | 1.6 GB | recommended with an NVIDIA card |
| `speed` | small | 0.5 GB | recommended without one; less accurate |
| `low_memory` | base | 0.15 GB | small computers; noticeably less accurate |

Useful options: `windows-install.cmd -Lang fr` (messages in French), `-Whisper speed`,
`-Cpu`, `-SkipModels`, `-SkipOllama`, `-NoShortcut`, `-NoMic`; and
`windows-start.cmd -Port 7870 -NoBrowser`.

Something is wrong? Run `.\.venv\Scripts\katib doctor --gpu-probe`: it checks each part and
tells you what to do. Step-by-step help is in the
[tutorial](TUTORIAL.md#windows).

## Install on Linux

Debian or Ubuntu, without `sudo`:

```bash
bash scripts/bootstrap.sh                 # Python, dependencies, models, interface
.venv/bin/katib doctor --gpu-probe        # check the installation
.venv/bin/katib ui --open                 # http://127.0.0.1:7860
```

---

## Everyday use

1. **New meeting**: choose **Live**, **Import** or **Demo**. The demo is a synthetic meeting,
   handy for a first try. You can add an agenda, names and acronyms (glossary), and choose
   the language of the minutes.
2. **Wait or keep working.** Progress is shown step by step. You can stop it, and new
   meetings wait in a queue. A file already in the library is detected.
3. **Review.** Read the **Minutes**, click a quote to hear the original sentence, correct what
   needs it, name the voices, then mark the minutes as reviewed. Until then they are a draft.
4. **Share.** Export to the format you need, or listen to the **Audio summary**.
5. **Find it again.** Search the **Library**, or ask in the **Questions** tab of a meeting.

The interface language is set in **Settings** and is independent of the language of the
minutes. Settings also covers defaults, reading voices, models, the glossary, a microphone
test and the import of an older Katib library. A dark mode is available.

The full walkthrough is in [TUTORIAL.md](TUTORIAL.md).

---

## Why you can check the minutes

Katib follows one rule: **better to miss something than to invent it.** The language model
proposes; ordinary code checks.

- **Every decision, action and question needs a quote** that is found in the transcript.
  Otherwise it is rejected, and the rejection is kept in `notes.json`.
- **Timestamps are computed** from the quoted words, never written by the model.
- **An unknown owner stays unknown.** "I'll do it" names nobody unless the voice has been
  identified. The speaker, the owner, the recipient and people merely mentioned are kept
  apart.
- **Deadlines must be in the quote.** Numbers and names in the summary must exist in the
  meeting, or the sentence is removed and listed in the **Processing** tab.
- **Answers need a source** that concerns the question. If there is none, Katib shows the
  closest passages instead of answering.
- **Clear commitments the model forgot** are added back by rules and flagged as such.

These checks cover facts, not interpretation. The model can still miss a decision or take a
suggestion for a commitment, which is why the minutes need a human review.

---

## How it works

```text
 microphone or file
        │
        ▼
 convert to 16 kHz WAV ......... ffmpeg (bundled)
        │
        ▼
 transcribe .................... Whisper: words, timestamps, language of each segment
        │
        ▼
 group voices (optional) ....... WeSpeaker: Pers A, Pers B…
        │
        ▼
 find candidate commitments .... rules
        │
        ▼
 extract from each part ........ Qwen: decisions, actions, questions, key points + quotes
        │
        ▼
 check ......................... code: quotes, times, owners, deadlines, duplicates
        │
        ▼
 write summary and topics ...... Qwen, then numbers and names are checked
        │
        ├──► minutes, exports
        ├──► spoken summary ..... text written by code, read by Kokoro
        └──► library ............ SQLite search; questions answered from the transcript
```

| Part | Technology | If it is missing |
|---|---|---|
| Transcription | faster-whisper, `large-v3-turbo` by default | runs on the processor when the graphics card cannot be used |
| Voices | WeSpeaker (ONNX) | no voice separation |
| Minutes and answers | Ollama with `qwen2.5:7b-instruct` | simple rules: nothing invented, but much can be missed |
| Reading aloud | Kokoro-82M (ONNX, on the processor) | the summary stays as text |
| Passage search | BM25 | |
| Application | FastAPI, React, SQLite | |

On NVIDIA cards, the CUDA 12 libraries are installed inside the project; only a recent driver
is needed. Katib measures the free graphics memory and keeps Whisper and Qwen loaded together
only when both fit.

---

## Configuration

Most choices are in **Settings**. For the rest, copy `config.example.toml` to `config.toml`;
every option is explained there. Environment variables (`KATIB_*`) take priority over the
file.

| Option | Default | Purpose |
|---|---|---|
| `[app] output_language` | `"fr"` | language of the minutes: `fr`, `en`, `ar` |
| `[app] ui_language` | `"en"` | language of the interface and messages: `en`, `fr` |
| `[asr] model` | `"large-v3-turbo"` | Whisper model |
| `[llm] model` | `"qwen2.5:7b-instruct"` | Ollama model |
| `[llm] extract_prompt`, `minutes_prompt` | `"v5"` | `"v4"` restores the previous instructions |
| `[diarize] enabled` | `true` | separate voices when the voice model is installed |
| `[resources] keep_models` | `"auto"` | `"never"` loads one model at a time on small cards |
| `[server] port` | `7860` | port of the interface |
| `[paths] data_dir` | `data/` | where meetings are stored |

---

## Command line

Everything can also be done without the browser. On Windows, use `.\.venv\Scripts\katib`; on
Linux, `.venv/bin/katib`.

```text
katib doctor --gpu-probe                     check the installation and the graphics card
katib demo --fast                            try the demo without Whisper
katib process meeting.m4a --title "Board"    transcript, minutes and audio summary
katib transcribe meeting.m4a                 transcript only
katib record --process                       record from the microphone, then process
katib mic --test                             check the microphone level
katib list                                   list the meetings
katib show ID                                show the minutes
katib ask ID "What did we decide?"           ask a question
katib speakers ID "Pers A=Sami"              name a voice
katib export ID --format docx                md, txt, whatsapp, json, docx, pdf or ogg
katib minutes ID                             write the minutes again
katib delete ID                              move a meeting to the trash
katib import-library                         preview an older library (--apply to copy it)
katib ui --open                              start the interface
```

`katib --help` lists all commands and `katib COMMAND --help` their options. Add `--lang fr`
right after `katib` for messages in French.

---

## Your data and privacy

- **No network while a meeting is processed.** Whisper loads from the disk only, and Katib
  refuses an Ollama address that is not on this computer. The Internet is used only to
  install Katib and to download models when you ask for them.
- **Everything is in `data/`**: one folder per meeting in `data/meetings/`, with the
  recording, the transcript, the minutes and the audio summary as ordinary files. To back up
  Katib, stop it and copy `data/`.
- **Nothing is erased by surprise.** Deleting moves a meeting to `data/trash/`, from where the
  library can restore it. Processing a meeting again keeps the previous minutes as a version.
  A live recording is written to disk as you speak, so it can be recovered after a crash.
- **Files are not encrypted and there is no password.** Anyone who can open your computer
  session can read the meetings.
- **Ask before you record.** Tell the participants and get their agreement.

`data/` and `config.toml` are listed in `.gitignore`, so your meetings are not published with
the code.

---

## What is tested, and what is not

State on 22 December 2026:

| Check | Result |
|---|---|
| Automated tests (Linux, simulated Whisper and Qwen) | 360 of 360 pass |
| Word synchronisation tests | 7 of 7 pass |
| Real application in a browser (Whisper and Qwen simulated) | 125 of 125 checks pass |
| Windows 11 PC, RTX 4050 6 GB: installation check | all green |
| Same PC: copy of a real library of 15 meetings | all 15 open |
| Automated tests on Windows | 7 failed, then were fixed; **not run again on Windows** |
| This version with the real Whisper and Qwen: speed | one 143-second live recording processed in 67.7 s |
| This version with the real Whisper and Qwen: quality of the minutes | **not measured yet** |

For reference, the previous version processed a 79-second recording on that PC in 105 s the
first time, then in 91 to 94 s.

**Main limits**

- Whisper was not trained for Tunisian darija: expect wrong words. Quality on darija has not
  been measured.
- Voice grouping is approximate. On 20 reference recordings, 90.8 % of the speaking time went
  to the right voice, but the exact number of people was found only 12 times.
- There is no Arabic reading voice: an Arabic summary stays as text.
- A question covers one meeting at a time.
- The evaluation set is small (3 shared meetings) and its annotations have not been checked by
  a person, so its scores are provisional.

Details: [test report](TEST_REPORT.md), [measurements](BENCHMARKS.md),
[known limits](KNOWN_LIMITATIONS.md) and [audit report](FINAL_QA_REPORT.md) (in French).
A short presentation of the project: [project report](Katib_Project_Report.pdf) (in English).

---

## Development

`tasks.ps1` (Windows) and the `Makefile` (Linux) offer the same main tasks:

```powershell
powershell -ExecutionPolicy Bypass -File tasks.ps1 test       # Linux: make test
powershell -ExecutionPolicy Bypass -File tasks.ps1 eval       # Linux: make eval
powershell -ExecutionPolicy Bypass -File tasks.ps1 eval-llm   # Linux: make eval-llm (needs Ollama)
powershell -ExecutionPolicy Bypass -File tasks.ps1 web        # Linux: make web (needs Node.js 20+)
```

The tests need no graphics card, no Ollama and no network. The interface is shipped already
built; `web` is only needed after a change in `web/`.

```text
src/katib/          application: transcription, voices, minutes, checks, storage, server, CLI
  locales/          English and French messages
  webui/            built interface, served by the application
web/                interface source (React, Vite)
prompts/, schemas/  versioned instructions for Qwen and the expected JSON
scripts/            installation, start, downloads, benchmark
tests/              automated tests
eval/gold/          annotated reference meetings
docs/               evaluation guide, implementation status, design notes
data/               your meetings and models (never committed)
```

More: [evaluation guide](docs/EVALUATION.md),
[implementation status](docs/IMPLEMENTATION_STATUS.md),
[design of Katib 2](docs/katib-2.md) (in French).

## License

Proprietary. All rights reserved.
