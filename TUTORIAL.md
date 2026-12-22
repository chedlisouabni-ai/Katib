# Try Katib — step-by-step

This is the fastest path from a fresh checkout to a local meeting briefing.

**Project folder:** `~/Milky-Pers/Milky-Proj/katib`

**What you need:** Linux or Windows 10/11 (see [1b. Windows](#windows)), ~6 GB free disk for models, and optionally an NVIDIA GPU. The first run downloads Whisper (~1.6 GB) and Kokoro (~350 MB). After that, everything works offline.

---

## 0. The 5-minute path (if setup is already done)

```bash
cd ~/Milky-Pers/Milky-Proj/katib
.venv/bin/katib doctor
.venv/bin/katib demo --fast
bash scripts/build_web.sh   # one-time; needs Node.js 20+
.venv/bin/katib ui
```

`--fast` uses the demo's gold transcript and skips Whisper, so it is the quickest smoke test. Remove `--fast` to test the real speech-to-text path.

Without Node.js the web UI cannot be built; every feature is also available from the CLI.

---

## 1. Setup from scratch

Run the bootstrap script. It does **not** use `sudo` and does not install system packages.

```bash
cd ~/Milky-Pers/Milky-Proj/katib
bash scripts/bootstrap.sh
```

It will:

1. Install `uv` locally in `.tools/uv`.
2. Create a Python 3.12 environment in `.venv`.
3. Install Python dependencies (faster-whisper, Kokoro, FastAPI, exports, JSON schema, …) and, when `nvidia-smi` sees a GPU, the pip CUDA libraries (cuBLAS, cuDNN 9) used by Whisper.
4. Download Whisper `large-v3-turbo` into `data/models/whisper/` and the Kokoro model and voices into `data/models/`. These are the **only** downloads: meetings are later processed with no network access.
5. Start Ollama and use `qwen2.5:7b-instruct` if it is already installed. If not, it pulls it.
6. Build the web UI (if Node.js 20+ is installed) and run `katib doctor`.

If you prefer to do it by hand:

```bash
.tools/uv/uv venv --python 3.12 .venv
.tools/uv/uv pip install --python .venv/bin/python -e '.[ui,export,gpu,dev]'
.venv/bin/python scripts/download_whisper.py
.venv/bin/python scripts/download_kokoro.py
bash scripts/start_ollama.sh
bash scripts/build_web.sh
```

Check that Whisper really runs on the GPU (it prints the device it loaded on):

```bash
.venv/bin/katib doctor --gpu-probe
```

> This machine already has Ollama at `/usr/local/bin/ollama` and the model
> `qwen2.5:7b-instruct` in `~/.ollama/models`, so no model download is needed.
> The script reuses them.

---

<a id="windows"></a>

## 1b. Windows 10/11

Same code, same features, no WSL. Nothing needs administrator rights.

**Install (once):** double-click `windows-install.cmd` in the project folder. If
Windows shows “Windows protected your PC”, click *More info → Run anyway*. The script
(`scripts\bootstrap.ps1`):

1. installs `uv` in `.tools\uv` (unless `uv` is already on PATH);
2. creates `.venv` with Python 3.12 (downloaded by uv: no system Python needed);
3. installs the dependencies (microphone support with `sounddevice` included), plus cuBLAS
   and cuDNN for CUDA 12 inside `.venv` when `nvidia-smi` answers. No CUDA Toolkit is needed;
4. asks for the Whisper profile, with its download size:

   | Profile | Model | Download | When |
   |---|---|---|---|
   | quality | large-v3 | 3.1 GB | best accuracy, slowest |
   | balanced | large-v3-turbo | 1.6 GB | recommended with an NVIDIA GPU |
   | speed | small | 0.5 GB | recommended without GPU; less accurate |
   | low memory | base | 0.15 GB | under 8 GB of RAM; noticeably less accurate |

   Press Enter to keep the recommendation. A profile other than *balanced* is saved in a new
   `config.toml`; an existing `config.toml` is never rewritten (the script tells you the
   line to change instead). Other models can be downloaded later in Settings;
5. downloads that model and the Kokoro voice into `data\models\`;
6. installs Ollama for your user if it is missing (`winget`, else the official
   installer from ollama.com), starts it on 127.0.0.1 and pulls `qwen2.5:7b-instruct`;
7. creates the **Katib** shortcut on your desktop (your account only, no administrator
   rights). If a shortcut named Katib already points to another folder, the new one is
   named after this folder instead of replacing it;
8. runs `katib doctor`, then previews any older library found in `Desktop\katib\data`
   or `Documents\katib\data` (nothing is copied).

Options: `-Whisper quality|balanced|speed|low_memory` (no question asked), `-Cpu` (ignore
the GPU), `-SkipModels`, `-SkipOllama`, `-NoShortcut`, `-NoMic`, `-BuildWeb`, `-Lang fr`
(messages in French; also `KATIB_UI_LANGUAGE=fr` or `ui_language = "fr"` in `config.toml`).
Example: `windows-install.cmd -Whisper speed -Lang fr`.

**Start:** double-click the **Katib** shortcut (or `windows-start.cmd`). It checks that the
installation is complete (and says to run the install again if a package is missing; your
meetings are kept), starts Ollama if it is installed and opens http://127.0.0.1:7860. If
Katib is already running, it only opens the browser. Katib runs as long as that window is open.

**Import an older library.** Meetings from another Katib folder are copied, never moved:

```powershell
.\.venv\Scripts\katib import-library                                   # preview of Desktop\katib\data
.\.venv\Scripts\katib import-library "D:\Old\katib\data"               # preview of another folder
.\.venv\Scripts\katib import-library "D:\Old\katib\data" --apply       # copy the new meetings
```

The same is in the web interface: *Settings → Import an older library* (Preview, then Copy).
A meeting whose recording (or, without audio, whose transcript) is already in the library is
skipped, whatever its name. A name already used by another meeting gets `-import`. The source
folder is only read. A report of each import is saved in `data\imports\`.

**Microphone.** The web interface uses the browser's microphone (choose it in *Settings →
Microphone test*). For the command line:

```powershell
.\.venv\Scripts\katib mic                 # list the microphones (* = system default)
.\.venv\Scripts\katib mic --test 3        # speak 3 s: shows the level, records nothing
.\.venv\Scripts\katib record --duration 120 --device 1 --process   # or --device "USB"
```

`mic_device = "USB"` under `[app]` in `config.toml` makes that choice permanent.

**From PowerShell:**

```powershell
cd C:\chemin\vers\katib
.\.venv\Scripts\katib doctor --gpu-probe   # GPU used? prints cuda (int8_float16 / float16) or cpu
.\.venv\Scripts\katib demo --fast
.\.venv\Scripts\katib ui --open
.\.venv\Scripts\python scripts\download_whisper.py --model small   # another model, once
powershell -ExecutionPolicy Bypass -File tasks.ps1 test        # Makefile equivalent: setup, doctor, demo, fast-demo, ui, web, ollama, mic, import, test, eval, eval-llm, clean
```

Environment variables use the PowerShell syntax, for example
`$env:KATIB_ASR_DEVICE = "cpu"` before `.\.venv\Scripts\katib ui`. In `config.toml`,
write Windows paths in single quotes (`data_dir = 'D:\Katib\data'`) or with `/`.

**Good to know on Windows**

- Keep the project **outside OneDrive** (or any synced folder): sync tools lock files
  while Katib writes them, and audio files are large.
- Do not share one `.venv` between Linux and Windows. If the folder was synced from
  Linux, the setup script renames the Linux `.venv` (nothing is deleted) and makes a
  Windows one; the Linux script does the same in the other direction.
- The microphone in the web interface goes through the browser: allow it when asked.
- Folders with accents or symbols (`C:\Users\USERµ\…`, `Katib – Réunions été`) work: the
  whole chain is tested in such a folder, and Kokoro's pronunciation data is copied once to
  `C:\ProgramData\Katib` because espeak-ng cannot open non-ASCII paths.
- GPU: Whisper uses the CUDA DLLs from `.venv\Lib\site-packages\nvidia\*\bin`;
  Katib adds them to the DLL search path itself. If the GPU fails, Katib transcribes on
  the CPU and says so in the meeting's notes.

---

## 2. Check that everything is ready

```bash
.venv/bin/katib doctor
```

You should see checks for:

- Python packages: `faster-whisper`, `PyAV`, `kokoro-onnx`, `soundfile`, `fastapi`, `uvicorn`, `gradio`
- React UI build in `src/katib/webui` (if missing, run `bash scripts/build_web.sh`)
- Kokoro model + voices
- Ollama server and the configured model
- GPU (if present)
- Microphone (if present; upload works even when the mic does not)
- Data folders and database

On this machine `katib doctor` should end with `✓ LLM model (qwen2.5:7b-instruct)` and `✓ PyAV: 18.1.0`. The only expected red line is the microphone, because PortAudio is not installed; use file upload or the browser microphone instead.

If Ollama is down, start it:

```bash
bash scripts/start_ollama.sh
```

If the Kokoro files are missing:

```bash
.venv/bin/python scripts/download_kokoro.py
```

---

## 3. Run the fake meeting

### Just test speech-to-text

```bash
.venv/bin/katib transcribe data/demo/fake_meeting.wav \
  --output data/demo/transcript.asr.json
```

This runs Whisper only: no LLM, no minutes, no TTS. Verified output on this machine:

```text
Language: en | Device: cpu | Duration: 1 min 8 sec | Segments: 17

[00:00–00:03] Good evening, everyone. Let's start with the workshop planning.
[00:03–00:08] Sure. The first question is the date. I was thinking November 22nd.
[00:08–00:13] That's too close. The venue needs more notice. Let's move the workshop to December 5th.
...
[01:06–01:07] Works for me. Thanks, everyone.
```

### Fast path (no ASR)

```bash
.venv/bin/katib demo --fast
```

This:

1. Generates a synthetic 68-second meeting with two local voices (Amina and Sami).
2. Uses the gold transcript instead of Whisper.
3. Extracts decisions/actions with the local LLM.
4. Writes `minutes.md`, `minutes.json`, and `brief.wav`.
5. Prints the meeting ID and a spoken-brief text preview.

### Full path (real ASR)

```bash
.venv/bin/katib demo
```

Whisper loads from `data/models/whisper/large-v3-turbo/` when that folder exists, so this machine runs offline. If the folder is missing, the first run downloads ~1.6 GB.

On this laptop CUDA is detected but `libcublas.so.12` is missing, so Katib automatically falls back to CPU (`int8`). That is expected. The 68-second demo transcribes in well under a minute and produces 17 timestamped segments.

Verified transcription quality: 91% raw word match against the script. Every difference was number formatting (`November twenty-second` became `November 22nd`) or the spelling `Nour` → `Nur`.

### Regenerate the demo audio

```bash
.venv/bin/katib demo --force
```

The demo audio and gold transcript are in:

```text
data/demo/fake_meeting.wav
data/demo/script.json
data/demo/transcript.gold.json
```

---

## 4. Look at the output

Each meeting gets a folder:

```text
data/meetings/<meeting_id>/
├── transcript.json    # timestamped segments
├── notes.json         # verified candidate facts with quotes
├── minutes.json       # final structured minutes
├── minutes.md         # readable minutes
├── brief.txt          # spoken-brief script
├── brief.wav          # local TTS audio
├── meta.json          # models, warnings, settings
└── audio.wav          # copied source audio (if enabled)
```

Print the minutes:

```bash
.venv/bin/katib show <meeting_id>
```

List processed meetings:

```bash
.venv/bin/katib list
```

Play the brief:

```bash
.venv/bin/katib brief <meeting_id> --play
```

Inspect the JSON:

```bash
python3 -m json.tool data/meetings/<meeting_id>/minutes.json
```

The important field is `evidence`:

```json
{
  "text": "The workshop moves to December fifth.",
  "evidence": {
    "quote": "Let's move the workshop to December fifth.",
    "t_start": 21.4,
    "t_end": 27.8
  },
  "confidence": "high"
}
```

Every decision and action item should have one. The validator drops items whose quote cannot be found in the transcript.

---

## 5. Ask a question about the meeting

Text question:

```bash
.venv/bin/katib ask <meeting_id> "What did we decide about the workshop?"
```

Answer with a spoken reply:

```bash
.venv/bin/katib ask <meeting_id> "What did we decide about the workshop?" --speak
```

Ask by voice (records 8 seconds from the default mic):

```bash
.venv/bin/katib ask <meeting_id> --voice --speak
```

The answer is grounded in retrieved transcript passages. Example from the demo:

```text
Answer: The board decided to move the workshop to December 5th [00:08].
        No other specific decisions about the workshop were made in the
        provided passages.

Sources:
  [00:08] That's too close. The venue needs more notice. Let's move the
          workshop to December 5th.
```

If the answer is absent, it should say:

> I couldn't find that in this meeting.

That is a feature, not a failure. For example, “What is the capital of France?” is refused.

---

## 6. Try your own meeting

### Option A: upload an existing file

```bash
.venv/bin/katib process /path/to/meeting.wav \
  --title "Weekly sync" \
  --glossary "Amina, Sami, Nour, TSYP, catering"
```

Supported inputs are WAV, MP3, M4A, and anything ffmpeg can decode. `ffmpeg` comes bundled through `imageio-ffmpeg`, so no system install is required.

Add an agenda if you have one:

```bash
.venv/bin/katib process meeting.m4a --agenda-file agenda.md --title "Board meeting"
```

### Option B: record from the microphone

```bash
.venv/bin/katib record --duration 120 --title "My test meeting" --process
```

`katib mic` lists the microphones and `--device` picks one (number or part of its name).
If the microphone is unavailable, record with your phone or another app and use Option A.

### Skip the spoken brief

```bash
.venv/bin/katib process meeting.wav --no-tts
```

---

## 7. Launch the web UI

Build the React app once, then start the local server:

```bash
bash scripts/build_web.sh
.venv/bin/katib ui
```

Open `http://127.0.0.1:7860`.

The web UI is in English or French (button at the top right). It has:

- **New meeting**: record live with captions, import a file, or run the demo. Options: spoken language, language of the minutes (French, English, Arabic), voice separation, glossary, agenda. You can leave the page during the processing, start another meeting (it waits its turn), or stop a job. A file that is already in the library is refused with a link to the existing meeting; you can still import it again.
- **Meeting page**: a draft to review. Decisions, actions, open questions and key points, each with its exact quote, speaker and time (click to listen). Correct a text, an owner or a due date, remove a false positive (and undo), rename a voice, then **Mark as reviewed**. Corrections stay possible while the audio summary is being recorded.
- **Transcript**: click a word to listen from there; the word being spoken is highlighted; search ignores accents.
- **Questions**: answers come with their source. When Katib is not sure, it says so and shows the passages.
- **Processing tab**: measured times, sentences removed by the checks, items you removed, and earlier versions of the minutes.
- **Export**: Markdown, text, WhatsApp, Word, PDF, JSON and the audio summary as OGG.
- **Library**: search in titles, minutes and everything that was said; filters; rename; trash with restore. Katib never empties the trash by itself.
- **Settings**: default choices for new meetings, voice and speed with a preview, models, glossary, microphone test, import of an older library.

If port 7860 is taken, Katib uses the next free one and says so (`--port 7861` forces one). The server binds to `127.0.0.1` by default, so it is not exposed to the network.

---

## 8. What to check when something goes wrong

| Symptom | Check / fix |
|---|---|
| “Ollama model is unavailable” | Start Ollama: `bash scripts/start_ollama.sh`. Check `ollama list`; pull `qwen2.5:7b-instruct` if missing. |
| `open() got an unexpected keyword argument 'metadata_errors'` | PyAV 19 is incompatible with faster-whisper 1.2.x. Run `.tools/uv/uv pip install --python .venv/bin/python 'av<19'`. |
| `libcublas.so.12 is not found` | Install the GPU libraries: `.tools/uv/uv pip install --python .venv/bin/python -e '.[gpu]'`, then `katib doctor --gpu-probe`. Until then Katib falls back to CPU automatically (and says so in the meeting's notes). |
| `modèle Whisper « large-v3-turbo » absent` | Katib never downloads during processing. Run `.venv/bin/python scripts/download_whisper.py` once. |
| Very slow transcription | Check `katib doctor` for GPU. Force CPU/GPU with `KATIB_ASR_DEVICE=cpu` or `KATIB_ASR_DEVICE=cuda`. |
| CUDA out of memory | `KATIB_ASR_DEVICE=cpu KATIB_ASR_COMPUTE_TYPE=int8`; use a smaller LLM such as `KATIB_LLM_MODEL=qwen2.5:3b-instruct` (pull it first). |
| Kokoro missing | `.venv/bin/python scripts/download_kokoro.py` |
| TTS sounds wrong / mispronounces a name | Change `KATIB_TTS_VOICE`; edit the brief text and run `katib brief <id>`. |
| Microphone not found | Upload a file instead; the web microphone uses the browser, not PortAudio. Allow microphone permission in the browser and open the UI at `http://127.0.0.1:7860` (browsers only allow the mic on localhost or HTTPS). |
| “L'interface React n'est pas construite” | Run `bash scripts/build_web.sh`. |
| `npm install` cannot reach the registry | Set a reachable mirror: `KATIB_NPM_REGISTRY=https://registry.npmmirror.com bash scripts/build_web.sh`. |
| No decisions extracted | Try a clearer recording, provide a glossary, and run with Ollama. Without the model, rules only keep explicit commitments and agreed proposals: they never invent, so they can miss things. |
| An action has the wrong owner | Correct it in the meeting page (pencil icon); it is marked "corrigé à la relecture" and exports follow. |
| JSON/schema error | Re-run with `--debug` or check `meta.json` warnings; the pipeline should fall back rather than crash. |
| Windows: “running scripts is disabled on this system” | Use the `.cmd` files, or `powershell -ExecutionPolicy Bypass -File scripts\bootstrap.ps1` (the policy is bypassed for that one run only). |
| Windows: `cublas64_12.dll` / `cudnn_ops64_9.dll` not found | Install the GPU libraries: `uv pip install --python .venv\Scripts\python.exe -e ".[gpu]"` (or rerun `windows-install.cmd`), update the NVIDIA driver, then `.\.venv\Scripts\katib doctor --gpu-probe`. |
| Windows: `nvidia-smi` not found but you have an NVIDIA card | Install the current NVIDIA driver (GeForce/Studio), then rerun `windows-install.cmd`. |
| Windows: Ollama does not start | Start the Ollama app from the Start menu, or read `data\ollama.err.log`. `powershell -ExecutionPolicy Bypass -File scripts\start_ollama.ps1` pulls the model if missing. |
| Windows: port 7860 already in use | Katib takes the next free port by itself. To choose one: `windows-start.cmd -Port 7870` |
| “This document contains Arabic…” when exporting a PDF | Run `windows-install.cmd` again (it adds the `uharfbuzz` package), or export to Word. |
| A meeting was cut by a power failure or a closed window | Open it and choose **Process now**: the recording and the transcript already made are kept. |
| Windows: `PermissionError` while saving | Another program holds the file (OneDrive, antivirus). Katib retries for a moment; move the project out of OneDrive if it keeps happening. |

Useful environment variables:

```bash
KATIB_ASR_MODEL=distil-large-v3
KATIB_ASR_DEVICE=cpu
KATIB_ASR_COMPUTE_TYPE=int8
KATIB_LLM_MODEL=qwen2.5:7b-instruct
KATIB_LLM_URL=http://127.0.0.1:11434
KATIB_TTS_VOICE=af_heart
KATIB_TTS_SPEED=1.0
KATIB_LLM_ENABLED=0        # force the no-LLM fallback
KATIB_TTS_ENABLED=0        # skip speech synthesis
KATIB_OUTPUT_LANGUAGE=fr   # default language of the minutes: fr | en | ar
KATIB_LANGUAGE=auto        # spoken language: auto | en | fr | aeb | ar
KATIB_DARIJA_SCRIPT=latin  # darija heard in Arabic script is written in Latin script
KATIB_DIARIZE=1            # separate voices by default
```

## 8b. Measure quality

```bash
make test                                   # offline tests (fake Whisper, fake Ollama)
.venv/bin/katib eval --mode rules           # reference set eval/gold, no model
.venv/bin/katib eval --mode llm --runs 3    # with Ollama: same set, 3 runs (stability)
.venv/bin/katib eval --mode llm --runs 3 --prompts v4 v5   # compare two extraction prompts
.venv/bin/katib eval --review-sheet legacy-en-asr          # sheet to check an annotation by hand
```

Each run writes `eval/results/<date>-<mode>.json`: recall/precision for decisions,
actions and questions, owner/recipient/deadline accuracy, timestamp error, grounding
rate, forbidden attributions (must be 0), stability and time per meeting. While the
annotations have not been checked by a person, every report is marked **PROVISIONAL**.
What each number means, its limits, and the human check of three meetings:
[docs/EVALUATION.md](docs/EVALUATION.md). Speed measurements: [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

---

## 9. Current limitations (on purpose)

- **Darija recognition depends on Whisper.** Whisper has no Tunisian label and little darija data: expect errors on darija words. Katib keeps them in Latin script and never "corrects" them into Arabic.
- **Voice separation is approximate** (Pers A, Pers B…) and never identifies people; you name the voices.
- **Draft output.** A human must review the minutes before sharing.
- **Synthetic demo.** The fake meeting is a smoke test, not a quality benchmark.
- **Live captions are approximate.** The saved transcript is redone at full quality after you stop.
- **No Arabic voice.** Kokoro has English and French voices; Arabic minutes get a text brief. No local Arabic or darija voice of good enough quality was found (Piper has Modern Standard Arabic only, not darija, and was not tested).
- **Consent.** Record meetings only with participants' knowledge and consent.

---

## 10. The one-sentence pitch

> “Katib turns a meeting recording into evidence-linked minutes and a 90-second spoken brief, entirely on your laptop — so the secretary can spend time on follow-up instead of typing.”
