from katib.chunking import chunk_segments, format_segment


def segs(n, dur=60.0, text="word " * 20):
    return [{"id": i, "t_start": i * dur, "t_end": (i + 1) * dur, "text": text.strip(), "speaker": "A", "lang": "en"} for i in range(n)]


def test_single_chunk_for_short_meetings():
    chunks = chunk_segments(segs(5), 600, 6000)
    assert len(chunks) == 1 and chunks[0].first_id == 0 and chunks[0].last_id == 4


def test_ten_minute_chunks_with_one_segment_overlap():
    chunks = chunk_segments(segs(30), 600, 100000)
    assert len(chunks) >= 3
    for a, b in zip(chunks, chunks[1:]):
        assert b.first_id == a.last_id, "consecutive chunks share exactly one segment"
    covered = {s["id"] for c in chunks for s in c.segments}
    assert covered == set(range(30))


def test_character_budget_also_splits():
    chunks = chunk_segments(segs(10, dur=5, text="x" * 900), 600, 2000)
    assert len(chunks) > 1
    assert all(sum(len(s["text"]) for s in c.segments) <= 2000 + 900 for c in chunks)


def test_segment_format_carries_id_time_speaker_language():
    line = format_segment({"id": 12, "t_start": 58.4, "t_end": 60, "speaker": "Amina", "lang": "en", "text": "Hi"})
    assert line.startswith("[S12 00:58 | Amina | en]") and line.endswith("Hi")
