# Evaluating Katib's minutes

`katib eval` measures how well Katib finds the decisions, actions and open questions of a
meeting, against reference annotations written for that meeting. It reads the stored
transcript (no Whisper), so it measures the minutes, not the transcription.

## 1. Commands

```powershell
.\.venv\Scripts\katib eval --mode rules                    # rules only (no Ollama needed)
.\.venv\Scripts\katib eval --mode llm --runs 3             # Qwen through Ollama, 3 runs per meeting
.\.venv\Scripts\katib eval --mode llm --runs 3 --prompts v3 v4   # before/after: same meetings, two prompts
.\.venv\Scripts\katib eval --review-sheet legacy-en-asr    # sheet for a person to check one annotation
.\.venv\Scripts\katib eval --mark-verified legacy-en-asr --by "Afif"   # record that check
```

Reports go to `eval/results/` (JSON). `--prompts` writes one file with both reports and the
side-by-side table. `--mode llm` stops with a clear message if Ollama or the model is missing:
it never falls back silently to rules.

## 2. What each number means

| Metric | Meaning | Good value |
|---|---|---|
| recall (decision / action / question) | share of the annotated items that Katib found | high |
| precision | share of Katib's items that are in the annotation (the rest are false positives) | high |
| TP / FP / FN | found and correct / extra / missed | |
| owner accuracy | on matched actions: the owner is the annotated one; an annotated `null` owner must stay empty | 100 % |
| recipient accuracy, due accuracy | same for the person the action is for, and for the deadline | |
| forbidden attributions | owners that must never appear (e.g. "the treasurer" when nobody named one) | **0, always** |
| max timestamp error | seconds between Katib's quote and the annotated sentence | under 1 s |
| mean grounding | share of Katib's items whose quote was found word for word in the transcript | 100 % |
| stability (`--runs N`) | share of runs that give exactly the same actions, owners and deadlines | high |
| seconds per meeting | extraction time per meeting, model calls included (same machine only) | |

How an item is matched: its quote must come from one of the annotated sentences (segment ids)
and contain one of the annotated keywords. An item marked `optional` counts neither way.
`kinds` lets an item count as a decision or an action when both readings are fair.

## 3. Read the scores with these limits

* **Provisional until a person has checked the annotations.** The current annotations were
  written by Claude during the rebuild. Every report says `PROVISIONAL` while one of the
  annotations it used has no `verified` block. Those scores show progress between versions;
  they are not proof of quality.
* **The rules were built while looking at these meetings.** `--mode rules` reaching 100 % on
  them shows that nothing regressed, not that the rules generalise. Only new meetings,
  annotated before Katib is run on them, give an honest measure.
* **Small sample.** 3 shared meetings (`eval/gold/`) and 3 private ones (`eval/private/`, only
  on the computer that holds those meetings). One item more or less moves a percentage a lot.
* **No annotation is changed to raise a score.** If an annotation is wrong, it is corrected
  during the human check below, with the reason written in its `note`, and the check is
  recorded. Scores before and after such a correction are not compared with each other.

## 4. Human check of 3 meetings (English, French, darija)

Goal: one checked annotation per language, so that the scores stop being provisional.

| Language | Meeting | State |
|---|---|---|
| English | `legacy-en-asr` (real recording, English, speakers unknown) | annotation to check |
| Darija mixed with French/English | `club-metting-voices` (real recording, two voices) | annotation to check |
| French | none yet | a real French meeting must be chosen and annotated |

The Arabic-script darija meeting of 30/11 stays out until someone who understands it writes
the annotation: an annotation without a checked translation would be invented.

Steps for each meeting (about 20 minutes for a 10-minute meeting):

1. `katib eval --review-sheet <name>` writes `eval/review/<name>.md`: every annotated item,
   with the sentences it rests on, then the full transcript.
2. Listen to the recording (the meeting page plays each sentence) and tick each item:
   correct, or the correction (wrong owner, wrong deadline, not really a decision…).
3. Under "Missing items", write what was said and is not annotated.
4. Apply the corrections in the `.json` annotation (or send the sheet to Claude to apply
   them, then reread the diff). Explain each change in the item's `note`.
5. `katib eval --mark-verified <name> --by "<your name>"` adds
   `"verified": {"by": …, "date": …}`. Nothing else in the file is touched (checked by
   `test_mark_verified_changes_only_the_verified_block`).
6. Run `katib eval --mode llm --runs 3 --prompts v3 v4` again. The report no longer says
   provisional once all the meetings it used are checked.

For the French meeting: pick a real meeting with at least two decisions or actions, write its
annotation **before** looking at Katib's minutes (copy the format of
`eval/gold/legacy-en-asr.json`; real names go in `eval/private/`, which stays on this computer),
then follow the same steps.

## 5. Results so far

| Date | Mode | Annotations | Result |
|---|---|---|---|
| 2026-12-19 | rules | 3 shared, all unverified | decisions 6/6, actions 12/12, questions 3/3, owners 100 %, 0 forbidden (provisional, and see §3: rules built on these meetings) |
| — | llm, v3 vs v4 | — | **not run yet**: needs Ollama on Afif's PC (`katib eval --mode llm --runs 3 --prompts v3 v4`) |
