// Word-level sync between the audio and the transcript.
//
// Times come from the transcript with full decimal precision (Whisper word timestamps,
// already shifted to the position in the whole recording). Nothing is floored here:
// the display of mm:ss is the only place where seconds are rounded down.

/** Flat, time-sorted index of the words of every segment. */
export function buildIndex(segments) {
  const words = [];
  const segs = [];
  (segments || []).forEach((seg, segIndex) => {
    const t0 = Number(seg.t_start);
    const t1 = Number(seg.t_end);
    if (Number.isFinite(t0) && Number.isFinite(t1)) segs.push({ s: t0, e: Math.max(t0, t1), seg: segIndex });
    (seg.words || []).forEach((w, wordIndex) => {
      const s = Number(w.s);
      const e = Number(w.e);
      if (Number.isFinite(s) && Number.isFinite(e)) words.push({ s, e: Math.max(s, e), seg: segIndex, word: wordIndex });
    });
  });
  const byStart = (a, b) => a.s - b.s || a.e - b.e;
  words.sort(byStart);
  segs.sort(byStart);
  return { words, segs };
}

/** Index of the last item whose start is <= t (binary search), or -1. */
export function lastStartedAt(items, t) {
  let lo = 0;
  let hi = items.length - 1;
  let found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (items[mid].s <= t) {
      found = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return found;
}

/**
 * Word and segment being heard at time t.
 * - word: the last word that has started, while it is still sounding (plus a small
 *   tolerance for the gap Whisper leaves between words); -1 during a pause.
 * - seg: the last segment that has started, kept highlighted through a short pause so the
 *   eye does not jump; -1 after a long silence or before the first segment.
 */
export function locate(index, t, { wordGap = 0.2, segmentHold = 1.5 } = {}) {
  const out = { seg: -1, word: -1, wordSeg: -1 };
  if (!index || !Number.isFinite(t)) return out;
  const si = lastStartedAt(index.segs, t);
  if (si >= 0) {
    // overlapping segments: prefer the latest one that still covers t
    let pick = si;
    for (let k = si; k >= 0 && k >= si - 3; k -= 1) {
      if (index.segs[k].e >= t) {
        pick = k;
        break;
      }
    }
    if (t <= index.segs[pick].e + segmentHold) out.seg = index.segs[pick].seg;
  }
  const wi = lastStartedAt(index.words, t);
  if (wi >= 0 && t <= index.words[wi].e + wordGap) {
    out.word = index.words[wi].word;
    out.wordSeg = index.words[wi].seg;
    out.seg = index.words[wi].seg; // the word decides when segments overlap
  }
  return out;
}
