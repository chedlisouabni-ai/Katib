# Katib benchmarks

> Method and history (lots 1 to 6). Current numbers: [../BENCHMARKS.md](../BENCHMARKS.md).

Only measured numbers are written here. Each figure gives the machine, the input and
the result file it comes from. Estimates are marked as such and kept apart.

## 1. End-to-end processing time

Machine: Afif's Windows 11 laptop, RTX 4050 Laptop GPU (6 GB), 20 threads, 23.7 GB RAM,
faster-whisper 1.2.1 / CTranslate2 4.9.4 (CUDA, int8_float16), Ollama 0.40.24 with
qwen2.5:7b-instruct, Kokoro on CPU (onnxruntime 1.32). Input: `reunion-test.wav`
(79.1 s, English/French). Tool: `python scripts/benchmark.py reunion-test.wav --label X --runs 3 --cold-llm`
(throw-away data folder, the user's meetings are never touched).

| Run | Baseline (before the mission) | Lot 1 | Lot 3 |
|---|---|---|---|
| 1 (cold: models loaded from disk) | 167.1 s | 113.3 s | 104.9 s |
| 2 | 150.8 s | 94.3 s | 91.2 s |
| 3 | 129.2 s | 93.1 s | 93.9 s |
| Model calls to Qwen | 3 | 2 | 2 |

Result files: `bench/results/20261219-182642-baseline.json`, `bench/results/20261219-184728-lot1.json`,
`bench/results/20261219-215202-lot3.json`.

Stage detail, run 3 (warm):

| Stage | Baseline | Lot 1 |
|---|---|---|
| Whisper model load | 7.0 s | 0 s (kept loaded) |
| Transcription | 7.9 s | 8.7 s (decode 3.6 s + language per segment 4.8 s + re-decode 0.3 s) |
| Extraction (Qwen) | 65.2 s | 52.1 s (one call: 2,311 prompt tokens, 1,193 answer tokens, 50.0 s writing) |
| Minutes text | 8.0 s | 10.5 s (summary + topics + brief in one call) |
| Brief text | 8.0 s | 0 s (merged into the call above) |
| Kokoro speech | 31.9 s | 20.4 s |

What the lot-1 numbers show:

* Qwen is only 81 % on the GPU (`ollama ps`: 4.0 of 4.9 GB in VRAM, context 4096) and
  writes about 24 tokens/s. The length of its answer is now the largest cost.
* Language detection per segment (4.8 s) cost more than decoding (3.6 s).

Lot 3 targeted these two costs: a shorter answer format (prompt `extract_notes.v4`) and
batched language detection. Measured on the same machine (`--label lot3`):

| Measure (runs 1 / 2 / 3) | Lot 1 (prompts v3) | Lot 3 (prompts v4) |
|---|---|---|
| Extraction answer, tokens | 1,192 / 1,193 / 1,193 | 942 / 883 / 848 |
| Extraction stage | 51.6 / 51.4 / 51.4 s | 38.8 / 35.9 / 34.6 s |
| Minutes text answer, tokens | 300 / 251 / 250 | 293 / 590 / 431 |
| Minutes text stage | 12.6 / 10.6 / 10.6 s | 11.9 / 22.2 / 16.6 s |
| Language detection | 4.9 / 4.9 / 4.8 s (one by one) | 4.8 / 4.9 / 14.3 s (batched) |
| Decisions / actions / questions | 3-4-1 in all runs | 2-4-1, 2-4-1, 3-4-1 |

What this shows:

* The shorter extraction format works: 21 to 29 % fewer tokens, about 15 s saved per run.
* Most of that gain was eaten by the minutes call, whose answer grew in runs 2 and 3
  (590 and 431 tokens instead of about 250). The warm total therefore barely moved
  (91-94 s against 93-94 s). The minutes answer needs the same treatment.
* Batching gave **no** gain for language detection (4.8 s either way): the GPU is already
  busy on each clip. The 14.3 s of run 3 is not explained by the result file. This stays the
  next lever (skip the acoustic check when the decoded text is clearly English or French).
* In every lot-3 run one brief sentence was removed because it gave the meeting date
  ("19 décembre 2026"), which is not in the notes. The date is given to the model, so its
  numbers are now allowed (fixed after this run, test
  `test_meeting_date_numbers_are_allowed_in_the_summary`). The removal also showed that the
  minutes' warnings were written as raw codes (`warn.sentences_removed {"n": 1}`) in Markdown,
  Word and PDF; fixed in the same lot.
* The decision count varies between runs (2 or 3): see the evaluation section, the
  benchmark is not a quality measure.

## 2. Speaker grouping (diarization)

Question: does a neural speaker embedding group voices better than the MFCC statistics
used before? Both methods use the same clustering. Only the voice description changes.

Data:

* **Synthetic set** (8 meetings, 283 s): Kokoro voices with exact ground truth. It
  includes two close US female voices, two close US male voices, two close British
  female voices, 4 speakers mixing French and English, short turns ("Okay."), one
  speaker alone, and one voice speaking two languages. The test file
  `tests/data/close_voices.wav` comes from this set.
* **Real set** (12 clips of 30 s, about 360 s of audio): meeting-room recordings with
  reference speaker turns, from the pyannote-audio test data (`tests/data/*.wav` +
  `debug.*.rttm`). Overlapping speech is removed. Clips with less than 2 s of
  single-speaker speech are left out.

Method: thresholds were chosen on the synthetic set only and then applied unchanged to
the real set. Accuracy is the share of speech given to the right speaker after the best
one-to-one matching. The command is
`python scripts/eval_diarization.py <dirs> --model <onnx>`, run in the development
container on CPU.

| Method | Synthetic: accuracy | Synthetic: right number of speakers | Real: accuracy | Real: right number of speakers |
|---|---|---|---|---|
| MFCC, threshold 0.2 (previous) | 0.698 | 2 / 8 | 0.818 | 2 / 12 |
| **WeSpeaker ResNet34, threshold 0.45 (new)** | **0.997** | **8 / 8** | **0.850** | **4 / 12** |
| 3D-Speaker CAM++ (VoxCeleb), 0.45 | 0.983 | 7 / 8 | 0.846 | 3 / 12 |
| 3D-Speaker ERes2Net (Chinese), 0.45 | 0.988 | 7 / 8 | 0.812 | 2 / 12 |

* The old method merged the two close voices into one person in all three close-voice
  meetings. The new one keeps them apart: accuracy 0.97 to 1.00.
* On the real clips the gain is smaller and not uniform. The new method is better on 6
  clips, equal on 2, and worse on 4. On those 4 it splits one person into several
  groups. Labels therefore stay marked "approximate" in the interface.
* Embedding time: about 4 s of CPU for 643 s of audio.
* The front-end (Kaldi 80-bin fbank, written with numpy) gives the same embeddings as
  sherpa-onnx's reference front-end: cosine 1.0000 on 58 real segments. No new Python
  dependency was added; onnxruntime was already installed for Kokoro.

Not tested yet: Tunisian Darija meetings, laptop microphones, meetings longer than a few
minutes. The model is downloaded once, on request, from Settings (26 MB). Without it,
voices are not separated and the meeting says so; the weak method is not used silently.
