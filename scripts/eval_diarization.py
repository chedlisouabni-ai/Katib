"""Compare Katib's speaker grouping methods on audio with a known speaker per segment.

Each scene is <name>.wav (16 kHz mono) + <name>.json {"segments": [{t_start, t_end, truth}]}.
Accuracy = share of speech given to the right speaker after the best one-to-one matching
of found groups to true speakers (duration weighted). Nothing is downloaded or modified.

    python scripts/eval_diarization.py DIR [DIR ...] [--model PATH] [--thresholds 0.2,0.45]

The comparison behind the neural default (docs/BENCHMARKS.md) used 8 synthetic meetings
(Kokoro voices, incl. close voices) to choose thresholds, then 12 real 30 s meeting clips
with reference speaker turns (pyannote-audio test data, overlaps removed) to test them.
"""

from __future__ import annotations

import argparse
import json
import sys
from itertools import permutations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from katib import diarize as D  # noqa: E402
from katib.audio import load_wav  # noqa: E402


def best_match_accuracy(truth: list[str], labels: list[str], weights: list[float]) -> float:
    ts, hs = sorted(set(truth)), sorted(set(labels))
    C = np.zeros((len(ts), len(hs)))
    for t, h, w in zip(truth, labels, weights):
        C[ts.index(t), hs.index(h)] += w
    if len(hs) < len(ts):
        C = np.hstack([C, np.zeros((len(ts), len(ts) - len(hs)))])
    best = 0.0
    if C.shape[1] <= 8:
        for perm in permutations(range(C.shape[1]), len(ts)):
            best = max(best, sum(C[i, j] for i, j in enumerate(perm)))
    else:  # greedy fallback for many groups
        used: set[int] = set()
        for i in np.argsort(-C.max(axis=1)):
            j = max((j for j in range(C.shape[1]) if j not in used), key=lambda j: C[i, j])
            used.add(j)
            best += C[i, j]
    return best / max(C.sum(), 1e-9)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--model", help="WeSpeaker ONNX file (default: data/models/diarize/...)")
    ap.add_argument("--thresholds", default="0.2,0.45", help="mfcc,neural distance thresholds")
    args = ap.parse_args()
    th_mfcc, th_neural = (float(x) for x in args.thresholds.split(","))
    model = Path(args.model) if args.model else D.voice_model_path(ROOT / "data" / "models")
    methods = [("mfcc", th_mfcc)] + ([("neural", th_neural)] if model.exists() else [])
    if not model.exists():
        print(f"(voice model not found at {model}: neural method skipped)")
    rows = []
    for d in args.dirs:
        for wav in sorted(Path(d).glob("*.wav")):
            ref = json.loads(wav.with_suffix(".json").read_text(encoding="utf-8"))["segments"]
            samples = load_wav(wav)
            segs = [{"id": i, "t_start": s["t_start"], "t_end": s["t_end"], "text": "", "speaker": None} for i, s in enumerate(ref)]
            truth = [s["truth"] for s in ref]
            weights = [s["t_end"] - s["t_start"] for s in ref]
            row = {"scene": wav.stem, "true_speakers": len(set(truth))}
            for name, th in methods:
                out, people = D.diarize(samples, segs, th, 8, method=name, model_path=model)
                row[name] = (round(best_match_accuracy(truth, [s["speaker"] for s in out], weights), 3), len(people))
            rows.append(row)
    print(f"{'scene':32s} true  " + "  ".join(f"{m:>16s}" for m, _ in methods))
    for r in rows:
        print(f"{r['scene']:32s} {r['true_speakers']:>4d}  " + "  ".join(f"acc {r[m][0]:.3f} / {r[m][1]} spk" for m, _ in methods))
    for m, th in methods:
        acc = np.mean([r[m][0] for r in rows])
        exact = sum(r[m][1] == r["true_speakers"] for r in rows)
        print(f"{m} (threshold {th}): mean accuracy {acc:.3f}, right number of speakers {exact}/{len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
