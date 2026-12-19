"""Audio conversion, exports, live captions, voice grouping, TTS fallbacks, simulated ASR."""

import json
import wave

import numpy as np
import pytest
import soundfile as sf

from katib import asr, audio, diarize, export, tts
from katib.live import LiveTranscriber
from katib.pipeline import Pipeline


# ---------------------------------------------------------------- audio
def test_any_audio_becomes_16k_mono_wav(tmp_path):
    rate = 44100
    t = np.arange(rate * 2) / rate
    stereo = np.stack([np.sin(2 * np.pi * 440 * t), np.sin(2 * np.pi * 330 * t)], axis=1) * 0.3
    src = tmp_path / "stereo.flac"
    sf.write(src, stereo, rate)
    dst = audio.convert_to_wav16k(src, tmp_path / "out.wav")
    with wave.open(str(dst)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
    assert abs(audio.duration_of(dst) - 2.0) < 0.05


def test_mp3_and_ogg_inputs(tmp_path, wav_file):
    src = wav_file(2.0)
    ogg = audio.encode_ogg(src, tmp_path / "x.ogg")
    assert ogg.stat().st_size > 500
    back = audio.convert_to_wav16k(ogg, tmp_path / "back.wav")
    assert abs(audio.duration_of(back) - 2.0) < 0.1


def test_corrupt_audio_gives_a_clear_error(tmp_path):
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"not audio at all")
    with pytest.raises(audio.AudioError):
        audio.convert_to_wav16k(bad, tmp_path / "o.wav")


def test_pcm16_roundtrip():
    pcm = (np.array([0, 16384, -16384, 32767], dtype=np.int16)).tobytes()
    f = audio.pcm16_to_float(pcm)
    assert f.dtype == np.float32 and abs(f[1] - 0.5) < 1e-3


# ------------------------------------------------------------------- ASR
def test_simulated_whisper_transliterates_arabic_script_darija(settings, fake_whisper):
    fake_whisper([(0.0, 3.0, "كان تعطينا API key متاع كلود", "ar"), (3.2, 6.0, "Okay, merci.", "fr")])
    samples = np.zeros(16000 * 7, dtype=np.float32)
    tr = asr.transcribe(samples, settings=settings, language="auto")
    seg = tr["segments"][0]
    assert seg["lang"] == "aeb"
    assert seg["text_original"].startswith("كان") and "API" in seg["text"]
    assert tr["segments"][1]["lang"] == "fr"


def test_forced_language_skips_per_segment_detection(settings, fake_whisper):
    model = fake_whisper([(0.0, 2.0, "Bonjour à tous.", "fr")])
    asr.transcribe(np.zeros(16000 * 3, dtype=np.float32), settings=settings, language="fr")
    assert model.calls[0]["language"] == "fr"


def test_missing_whisper_model_never_downloads(settings, monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    s = settings.with_overrides(asr={"device": "cpu", "model": "tiny"})
    asr.MODELS.release()
    with pytest.raises(asr.ASRError) as err:
        asr.MODELS.get(s)
    assert "download_whisper.py" in str(err.value)


def test_too_short_audio(settings, fake_whisper):
    fake_whisper([(0.0, 0.1, "x", "en")])
    with pytest.raises(asr.ASRError):
        asr.transcribe(np.zeros(100, dtype=np.float32), settings=settings)


# ------------------------------------------------------------- diarize
def _voice(freqs, seconds, rate=16000, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * rate)) / rate
    sig = sum(np.sin(2 * np.pi * f * t + rng.uniform(0, 6)) / (i + 1) for i, f in enumerate(freqs))
    return (0.2 * sig + 0.01 * rng.standard_normal(len(t))).astype(np.float32)


def test_two_voices_are_grouped(settings):
    low, high = [110, 220, 330, 440], [600, 1200, 1800, 2400]
    parts, segs, t = [], [], 0.0
    for i, freqs in enumerate([low, high, low, high, low, high]):
        clip = _voice(freqs, 2.0, seed=i)
        parts.append(clip)
        segs.append({"id": i, "t_start": t, "t_end": t + 2.0, "text": f"s{i}", "speaker": None})
        t += 2.0
    out, people = diarize.diarize(np.concatenate(parts), segs, threshold=0.2, max_speakers=8)
    labels = [s["speaker"] for s in out]
    assert len(set(labels)) == 2
    assert labels[0] == labels[2] == labels[4] and labels[1] == labels[3] == labels[5]
    assert all(lbl.startswith("Pers ") for lbl in labels)


# ----------------------------------------------------------------- live
def test_live_captions_commit_only_stable_words():
    words = [(0.0, 0.4, "Hello"), (0.5, 0.9, "everyone."), (1.0, 1.4, "Let's"), (1.5, 1.9, "start.")]

    def decode(window):
        # Each sample stores its own absolute time / 100, so the fake "hears" the right words.
        start = float(window[0]) * 100
        end = start + len(window) / 16000
        return [(s - start, e - start, w) for s, e, w in words if s >= start - 0.01 and e <= end + 0.01]

    live = LiveTranscriber(decode, window_s=12, step_s=1)
    t = np.arange(32000, dtype=np.float32) / 16000 / 100
    first = live.feed(t[:16000])
    assert first is not None and first.committed == [], "one hypothesis alone is never committed"
    upd = live.feed(t[16000:])
    assert upd.committed and upd.committed[0]["text"] == "Hello everyone."
    live.finish()
    texts = [line["text"] for line in live.lines]
    assert texts == ["Hello everyone.", "Let's start."]
    assert live.duration == pytest.approx(2.0)


# -------------------------------------------------------------- exports
@pytest.fixture
def minutes_doc(storage, settings, demo_transcript):
    pipe = Pipeline(storage, settings)
    mid = pipe.create_from_transcript(demo_transcript, title="Démo export", started_at="2026-11-09", output_language="fr")
    return pipe.minutes(mid)


def test_text_exports(minutes_doc):
    md = export.export_text(minutes_doc, "md")
    assert md.startswith("# ") and "[00:" in md
    wa = export.export_text(minutes_doc, "whatsapp")
    assert "*" in wa and "#" not in wa.splitlines()[0]
    txt = export.export_text(minutes_doc, "txt")
    assert "Nour" in txt
    data = json.loads(export.export_text(minutes_doc, "json"))
    assert data["meeting_id"] == minutes_doc["meeting_id"]


def test_docx_and_pdf_exports(minutes_doc, tmp_path):
    from docx import Document

    docx_path = export.export_docx(minutes_doc, tmp_path / "m.docx")
    doc = Document(str(docx_path))
    text = "\n".join(p.text for p in doc.paragraphs) + "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    assert "Nour" in text
    pdf = export.export_pdf(minutes_doc, tmp_path / "m.pdf")
    assert pdf.read_bytes()[:4] == b"%PDF"


def test_ogg_export_needs_a_brief(tmp_path, wav_file):
    with pytest.raises(export.ExportError):
        export.export_brief_ogg(tmp_path / "absent.wav", tmp_path / "b.ogg")
    out = export.export_brief_ogg(wav_file(1.5), tmp_path / "b.ogg")
    assert out.read_bytes()[:4] == b"OggS"


# ------------------------------------------------------------------ TTS
def test_tts_without_kokoro_files_is_reported(settings):
    ok, msg = tts.status(settings)
    assert not ok and msg
    with pytest.raises(tts.TTSUnavailable):
        tts.synthesize("Bonjour.", "fr", settings.paths.data_dir / "x.wav", settings.with_overrides(tts={"enabled": True}))


def test_tts_refuses_arabic_instead_of_mispronouncing(settings):
    with pytest.raises(tts.TTSUnavailable):
        tts.synthesize("مرحبا", "ar", settings.paths.data_dir / "x.wav", settings.with_overrides(tts={"enabled": True}))


def test_speech_normalisation():
    said = tts.normalize_for_speech("Échéance : 2026-11-20 [00:25] **Sami**", "fr")
    assert "[" not in said and "*" not in said and "2026-11-20" not in said
