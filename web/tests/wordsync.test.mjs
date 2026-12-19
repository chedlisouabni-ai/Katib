// Run with: node --test web/tests/   (no dependency needed)
import assert from "node:assert/strict";
import { test } from "node:test";

import { buildIndex, lastStartedAt, locate } from "../src/wordsync.js";

const SEGMENTS = [
  {
    t_start: 0.48,
    t_end: 2.913,
    words: [
      { w: "Je", s: 0.48, e: 0.62 },
      { w: "pensais", s: 0.62, e: 1.04 },
      { w: "au", s: 1.04, e: 1.18 },
      { w: "vingt-deux", s: 1.2, e: 1.86 },
      { w: "novembre.", s: 1.9, e: 2.913 },
    ],
  },
  // a pause of 3 s, then a second window (absolute times, as stored)
  {
    t_start: 5.92,
    t_end: 7.5,
    words: [
      { w: "OK.", s: 5.92, e: 6.1 },
      { w: "Done", s: 6.9, e: 7.5 },
    ],
  },
  // a segment with no word times (transliterated darija): segment-level only
  { t_start: 31.007, t_end: 33.2, words: [] },
];

test("no flooring: a word starting at 1.2 s is heard at 1.2 s, not at 1 s", () => {
  const index = buildIndex(SEGMENTS);
  assert.equal(locate(index, 1.19).word, 2); // "au" (ends 1.18, within the gap)
  assert.equal(locate(index, 1.2).word, 3); // "vingt-deux"
  assert.equal(locate(index, 1.0).word, 1); // "pensais"
});

test("segment boundaries", () => {
  const index = buildIndex(SEGMENTS);
  assert.deepEqual(locate(index, 0.47), { seg: -1, word: -1, wordSeg: -1 });
  assert.equal(locate(index, 0.48).seg, 0);
  assert.equal(locate(index, 2.913).word, 4);
  assert.equal(locate(index, 5.92).seg, 1);
  assert.equal(locate(index, 5.92).word, 0);
});

test("pauses: no word is highlighted, the segment is held briefly then released", () => {
  const index = buildIndex(SEGMENTS);
  const inPause = locate(index, 3.5);
  assert.equal(inPause.word, -1);
  assert.equal(inPause.seg, 0); // held (2.913 + 1.5 >= 3.5)
  assert.equal(locate(index, 5.0).seg, -1); // long silence
  assert.equal(locate(index, 6.5).word, -1); // gap between "OK." and "Done"
  assert.equal(locate(index, 6.5).seg, 1);
});

test("short words are not skipped", () => {
  const index = buildIndex([{ t_start: 0, t_end: 1, words: [{ s: 0.1, e: 0.14 }, { s: 0.14, e: 0.16 }, { s: 0.16, e: 0.9 }] }]);
  assert.equal(locate(index, 0.15).word, 1);
  assert.equal(locate(index, 0.141).word, 1);
  assert.equal(locate(index, 0.139).word, 0);
});

test("segment without word times is still followed", () => {
  const index = buildIndex(SEGMENTS);
  const at = locate(index, 32.0);
  assert.equal(at.seg, 2);
  assert.equal(at.word, -1);
});

test("multi-window audio and overlapping segments", () => {
  // window 2 starts before window 1 ends (overlap at 29.8–30.4)
  const segs = [
    { t_start: 27.0, t_end: 30.4, words: [{ s: 27.0, e: 29.9 }, { s: 29.9, e: 30.4 }] },
    { t_start: 29.8, t_end: 33.0, words: [{ s: 30.5, e: 31.0 }, { s: 31.0, e: 33.0 }] },
  ];
  const index = buildIndex(segs);
  assert.equal(locate(index, 30.0).seg, 0); // the word being said decides
  assert.equal(locate(index, 30.0).word, 1);
  assert.equal(locate(index, 30.6).seg, 1);
  assert.equal(locate(index, 31.5).word, 1);
  assert.equal(locate(index, 31.5).wordSeg, 1);
});

test("binary search", () => {
  const items = [{ s: 0 }, { s: 1 }, { s: 1 }, { s: 5 }];
  assert.equal(lastStartedAt(items, -1), -1);
  assert.equal(lastStartedAt(items, 1), 2);
  assert.equal(lastStartedAt(items, 4.999), 2);
  assert.equal(lastStartedAt(items, 100), 3);
});
