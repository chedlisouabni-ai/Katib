"""Speaker grouping: neural (WeSpeaker) front-end, method choice, model download, close voices."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from katib import diarize as D
from katib.pipeline import Pipeline
from katib.storage import Storage

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).parent / "data"
REAL_MODEL = D.voice_model_path(ROOT / "data" / "models")


def test_fbank_matches_the_kaldi_layout():
    x = np.random.default_rng(0).normal(0, 0.1, 16000).astype(np.float32)
    f = D.fbank(x)
    assert f.shape == ((16000 + 80) // 160, 80)  # centred frames, no snipped edges
    assert np.allclose(f.mean(axis=0), 0, atol=1e-4)  # mean over time removed
    assert D.fbank(np.zeros(1, dtype=np.float32)).shape == (0, 80)


def test_method_choice(tmp_path):
    assert D.resolve_method("auto", tmp_path) == "none"  # no model: no guessing
    assert D.resolve_method("neural", tmp_path) == "none"
    assert D.resolve_method("mfcc", tmp_path) == "mfcc"
    D.voice_model_path(tmp_path).parent.mkdir(parents=True)
    D.voice_model_path(tmp_path).write_bytes(b"x")
    pytest.importorskip("onnxruntime")
    assert D.resolve_method("auto", tmp_path) == "neural"


def test_download_writes_the_model_only_when_complete(tmp_path):
    with pytest.raises(Exception):
        D.download_voice_model(tmp_path, fetch=lambda url: b"too small")
    assert not D.voice_model_path(tmp_path).exists()
    assert not list(D.voice_model_path(tmp_path).parent.glob("*.part"))
    out = D.download_voice_model(tmp_path, fetch=lambda url: b"\0" * 2_000_000)
    assert D.voice_model_path(tmp_path).stat().st_size == 2_000_000 and out["model"] == D.VOICE_MODEL
    assert D.download_voice_model(tmp_path)["already"] is True  # never downloaded twice


def test_on_by_default_but_honest_without_the_model(settings, fake_whisper, wav_file):
    from .test_pipeline import SCRIPT

    assert settings.diarize.enabled and settings.diarize.method == "auto"
    fake_whisper(SCRIPT)
    pipe = Pipeline(Storage(settings), settings)
    mid = pipe.create_from_audio(wav_file(12.0), title="x")
    tr = pipe.transcribe(mid)
    assert tr["diarization"]["method"] == "none" and tr["diarization"]["reason"] == "voice_model_missing"
    assert "info.voice_model_missing" in tr["warnings"]
    assert all(s.get("speaker") is None for s in tr["segments"])  # no invented voice labels
    assert pipe.transcribe(mid, diarize_voices=False) is not None  # can be switched off


def test_close_embeddings_are_not_merged_at_the_neural_threshold():
    rng = np.random.default_rng(1)
    a = rng.normal(size=256)
    b = a + rng.normal(size=256) * 2.0  # a different but similar voice
    cos_dist = 1 - a @ b / np.linalg.norm(a) / np.linalg.norm(b)
    assert 0.45 < cos_dist < 0.7
    embs = np.array([a + rng.normal(size=256) * 0.2 if i % 2 == 0 else b + rng.normal(size=256) * 0.2 for i in range(8)])
    labels = D.cluster(embs, np.ones(8), threshold=0.45, max_speakers=8)
    assert labels[0::2] == [labels[0]] * 4 and labels[1::2] == [labels[1]] * 4 and labels[0] != labels[1]


@pytest.mark.skipif(not REAL_MODEL.exists(), reason="voice model not installed (Settings → Models)")
def test_two_close_real_voices_stay_apart():
    """Kokoro af_heart / af_bella: the old MFCC method merged them into one person."""
    from katib.audio import load_wav

    ref = json.loads((DATA / "close_voices.json").read_text(encoding="utf-8"))["segments"]
    samples = load_wav(DATA / "close_voices.wav")
    segs = [{"id": s["id"], "t_start": s["t_start"], "t_end": s["t_end"], "text": s["text"], "speaker": None} for s in ref]
    out, people = D.diarize(samples, segs, 0.45, 8, method="neural", model_path=REAL_MODEL)
    assert len(people) == 2
    agree = {}
    for o, r in zip(out, ref):
        agree[(o["speaker"], r["truth"])] = agree.get((o["speaker"], r["truth"]), 0.0) + r["t_end"] - r["t_start"]
    total = sum(agree.values())
    labels = sorted({o["speaker"] for o in out})
    truths = sorted({r["truth"] for r in ref})
    best = max(agree.get((labels[0], truths[i]), 0) + agree.get((labels[1], truths[1 - i]), 0) for i in (0, 1))
    assert best / total >= 0.9  # measured 0.972 (one short "Okay." mislabelled)
    old, old_people = D.diarize(samples, segs, 0.2, 8, method="mfcc")
    assert len(old_people) == 1  # documents the defect the neural method fixes
