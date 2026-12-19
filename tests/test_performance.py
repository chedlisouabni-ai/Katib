"""Speed foundations: measured stage timings, time estimates from history, GPU memory
policy, Whisper parking in RAM, targeted re-decode, Ollama context size, Kokoro reuse."""

from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest

from katib import asr, llm, perf, resources, tts
from katib.pipeline import Pipeline

from .conftest import FakeOllama


# ------------------------------------------------------------------ perf
def test_stage_clock_accumulates_and_reports_measured_seconds():
    clock = perf.StageClock()
    with clock.stage("transcription"):
        pass
    clock.add("transcription", 1.5)
    clock.add("model_load", 2.0)
    clock.mark_cold("whisper", True)
    d = clock.to_dict(79.0, {"device": "cuda"})
    assert d["stages_s"]["transcription"] >= 1.5
    assert list(d["stages_s"]) == [k for k in perf.STAGES if k in d["stages_s"]]
    assert d["cold"] == {"whisper": True} and d["device"] == "cuda" and d["audio_s"] == 79.0


def test_estimates_come_only_from_history(tmp_path):
    assert perf.estimate_stages(tmp_path, 600) == {}, "no history: no invented remaining time"
    for audio_s, tr in ((60, 6.0), (120, 12.0), (100, 10.0)):
        perf.record(tmp_path, {"audio_s": audio_s, "device": "cuda", "stages_s": {"transcription": tr, "model_load": 7.0, "extraction": audio_s / 4}})
    est = perf.estimate_stages(tmp_path, 600, device="cuda", cold={"whisper": True})
    assert est["transcription"] == pytest.approx(60.0)
    assert est["extraction"] == pytest.approx(150.0)
    assert est["model_load"] == pytest.approx(7.0)
    assert "tts" not in est
    warm = perf.estimate_stages(tmp_path, 600, device="cuda", cold={"whisper": False, "llm": False})
    assert "model_load" not in warm


def test_history_is_bounded(tmp_path):
    for i in range(perf.HISTORY_KEEP + 5):
        perf.record(tmp_path, {"audio_s": 10, "stages_s": {"tts": i}})
    assert len(perf.load_history(tmp_path)) == perf.HISTORY_KEEP


# ------------------------------------------------------------- resources
def _mem(monkeypatch, free_mb, total_mb=6141):
    info = None if free_mb is None else resources.GpuMemory("RTX", total_mb, total_mb - free_mb, free_mb)
    monkeypatch.setattr(resources, "gpu_memory", lambda max_age_s=1.0: info)


def test_memory_policy_on_a_6gb_card(settings, monkeypatch):
    # Qwen fills the card: it must leave before Whisper, and Whisper is parked before Qwen.
    _mem(monkeypatch, 700)
    assert resources.unload_llm_before_asr(settings, True, False).act
    assert resources.release_asr_after(settings, "cuda", False).act
    # big card: both stay
    _mem(monkeypatch, 14000, 24000)
    assert not resources.unload_llm_before_asr(settings, True, False).act
    assert not resources.release_asr_after(settings, "cuda", False).act


def test_memory_policy_modes_and_cpu(settings, monkeypatch):
    _mem(monkeypatch, None)
    assert resources.unload_llm_before_asr(settings, True, False).act, "unknown VRAM: be safe"
    assert not resources.release_asr_after(settings, "cpu", False).act, "Whisper on CPU uses RAM, keep it"
    always = settings.with_overrides(resources={"keep_models": "always"})
    assert not resources.unload_llm_before_asr(always, True, False).act
    never = settings.with_overrides(resources={"keep_models": "never"})
    _mem(monkeypatch, 20000, 24000)
    assert resources.release_asr_after(never, "cuda", True).act


def test_learned_vram_size_overrides_config(settings, monkeypatch):
    _mem(monkeypatch, 3000)
    assert resources.unload_llm_before_asr(settings, True, False).act is False  # 3000 >= 2000 + 600
    resources.remember(settings.paths.data_dir, "asr", 2800)
    assert resources.unload_llm_before_asr(settings, True, False).act is True  # 3000 < 2800 + 600


# ------------------------------------------------------------------- asr
class _Inner:
    is_multilingual = True

    def __init__(self):
        self.events = []

    def unload_model(self, to_cpu=False):
        self.events.append(("unload", to_cpu))

    def load_model(self, keep_cache=False):
        self.events.append(("load", keep_cache))


def test_whisper_is_parked_in_ram_and_resumed(settings, monkeypatch):
    inner = _Inner()
    model = SimpleNamespace(model=inner)
    loads = []
    monkeypatch.setattr(asr, "_load_model", lambda s, name: loads.append(name) or asr.LoadedModel(model, name, "cuda", "int8_float16"))
    cache = asr.ModelCache()
    cache.get(settings)
    assert cache.is_loaded(settings)
    assert cache.park() == [settings.asr.model]
    assert not cache.is_loaded(settings) and cache.is_parked(settings)
    cache.get(settings)
    assert loads == [settings.asr.model], "resumed from RAM, not read again from disk"
    assert inner.events == [("unload", True), ("load", False)]
    assert cache.is_loaded(settings)


def test_cpu_models_are_not_parked(settings, monkeypatch):
    monkeypatch.setattr(asr, "_load_model", lambda s, name: asr.LoadedModel(SimpleNamespace(model=_Inner()), name, "cpu", "int8"))
    cache = asr.ModelCache()
    cache.get(settings)
    assert cache.park() == [] and cache.is_loaded(settings)


class _CodeSwitchWhisper:
    """First pass hears a French sentence as English gibberish; a French re-decode fixes it."""

    def __init__(self):
        self.model = SimpleNamespace(is_multilingual=True)
        self.calls = []

    def _seg(self, start, end, text, p):
        toks = text.split()
        step = (end - start) / len(toks)
        words = [SimpleNamespace(word=" " + t, start=start + i * step, end=start + (i + 1) * step, probability=p) for i, t in enumerate(toks)]
        return SimpleNamespace(start=start, end=end, text=" " + text, words=words)

    def transcribe(self, samples, **kw):
        self.calls.append(kw)
        if kw.get("language") == "fr":  # the forced re-decode of the clip (times relative to the clip)
            return iter([self._seg(0.1, 1.95, "Je pensais au vingt-deux novembre.", 0.93)]), SimpleNamespace(language="fr", language_probability=1.0)
        segs = [
            self._seg(0.0, 3.0, "Good evening, everyone. Let's start.", 0.97),
            self._seg(7.64, 9.56, "G pen size au vinque du novembre.", 0.5),
        ]
        return iter(segs), SimpleNamespace(language="en", language_probability=0.95)

    def detect_language(self, audio=None, **kw):
        n = len(audio) / 16000
        return ("fr", 0.6, []) if n < 2.5 else ("en", 0.99, [])


def _install(monkeypatch, model):
    loaded = asr.LoadedModel(model, "fake", "cuda", "int8_float16")
    monkeypatch.setattr(asr.MODELS, "get", lambda settings, name=None: loaded)


def test_unsure_segment_is_decoded_again_in_its_language(settings, monkeypatch):
    model = _CodeSwitchWhisper()
    _install(monkeypatch, model)
    tr = asr.transcribe(np.zeros(16000 * 11, dtype=np.float32), settings=settings)
    seg = tr["segments"][1]
    assert seg["text"] == "Je pensais au vingt-deux novembre."
    assert seg["text_first_pass"].startswith("G pen size")
    assert seg["redecode"]["lang"] == "fr" and seg["redecode"]["p_after"] > seg["redecode"]["p_before"]
    assert seg["lang"] == "fr"
    # word times are shifted back to the recording (clip started 0.1 s before the segment)
    assert seg["words"][0]["s"] == pytest.approx(7.64, abs=0.01)
    assert tr["segments"][0]["text"].startswith("Good evening"), "confident segments are not decoded twice"
    assert sum(1 for c in model.calls if c.get("language") == "fr") == 1
    assert tr["timings"]["redecoded_segments"] == 1


def test_redecode_is_kept_only_when_clearly_better(settings, monkeypatch):
    model = _CodeSwitchWhisper()
    orig = model._seg
    model._seg = lambda s, e, t, p: orig(s, e, t, 0.52 if "pensais" in t else p)  # forced decode no better
    _install(monkeypatch, model)
    tr = asr.transcribe(np.zeros(16000 * 11, dtype=np.float32), settings=settings)
    assert tr["segments"][1]["text"].startswith("G pen size")
    assert "redecode" not in tr["segments"][1]


def test_redecode_can_be_disabled_and_word_times_keep_milliseconds(settings, monkeypatch):
    model = _CodeSwitchWhisper()
    _install(monkeypatch, model)
    s = settings.with_overrides(asr={"redecode": False})
    tr = asr.transcribe(np.zeros(16000 * 11, dtype=np.float32), settings=s)
    assert all(c.get("language") != "fr" for c in model.calls)
    w = tr["segments"][1]["words"][1]
    assert w["s"] == 7.914, "3 decimals (7.64 + 1.92 / 7 = 7.9143), never floored to the second"


# ------------------------------------------------------------------- llm
def test_context_size_fits_the_card(settings, monkeypatch):
    monkeypatch.setattr(resources, "gpu_memory", lambda max_age_s=1.0: resources.GpuMemory("RTX 4050", 6141, 0, 6141))
    assert llm.effective_num_ctx(settings.llm) == 4096
    monkeypatch.setattr(resources, "gpu_memory", lambda max_age_s=1.0: resources.GpuMemory("RTX 4090", 24564, 0, 24564))
    assert llm.effective_num_ctx(settings.llm) == 8192
    fixed = settings.with_overrides(llm={"num_ctx": 16384})
    assert llm.effective_num_ctx(fixed.llm) == 16384


def test_chunks_are_smaller_with_a_small_context(settings, monkeypatch):
    from katib.extraction import chunk_chars_for

    monkeypatch.setattr(resources, "gpu_memory", lambda max_age_s=1.0: resources.GpuMemory("RTX 4050", 6141, 0, 6141))
    small = chunk_chars_for(settings)
    monkeypatch.setattr(resources, "gpu_memory", lambda max_age_s=1.0: resources.GpuMemory("RTX 4090", 24564, 0, 24564))
    assert small < chunk_chars_for(settings) <= settings.app.chunk_chars


def test_every_request_is_measured_and_bounded(llm_settings):
    fake = FakeOllama(brief={"text": "Voici le résumé de la réunion. Rien n'a été décidé."})

    def post(url, payload, timeout):
        out = fake.post(url, payload, timeout)
        out.update(load_duration=3_200_000_000, prompt_eval_count=900, eval_count=120, eval_duration=2_000_000_000)
        return out

    client = llm.OllamaClient(llm_settings.llm, transport=post, getter=fake.get)
    from katib.prompts import load_prompt

    client.generate(load_prompt("tts_brief"), {"title": "t", "minutes": "m", "output_language_name": "French"})
    calls = client.take_calls()
    assert calls[0]["load_s"] == pytest.approx(3.2) and calls[0]["output_tokens"] == 120
    assert client.take_calls() == []
    opts = fake.calls[0]["options"]
    assert opts["num_predict"] == llm_settings.llm.max_output_tokens and opts["num_ctx"] in (4096, 8192)
    assert fake.calls[0]["keep_alive"] == "30m"


# ------------------------------------------------------------------- tts
def test_numbers_are_spelled_before_espeak():
    assert tts.normalize_for_speech("plafonné à 300 dinars, 3 actions", "fr") == "plafonné à trois cents dinars, trois actions"
    assert tts.normalize_for_speech("capped at 300 dinars", "en") == "capped at three hundred dinars"
    assert "4.5" in tts.normalize_for_speech("4.5 points", "en"), "decimals untouched"
    assert tts.number_words(80, "fr") == "quatre-vingts" and tts.number_words(71, "fr") == "soixante-et-onze"


def test_each_sentence_gets_the_voice_of_its_language(settings):
    assert tts._voice_for("Yes, I'll book the venue by November twentieth.", "fr", settings) == (settings.tts.voice, "en-us")
    assert tts._voice_for("Sami réserve la salle avant le vingt novembre.", "fr", settings) == (settings.tts.voice_fr, "fr-fr")
    assert tts._voice_for("OK.", "fr", settings)[1] == "fr-fr", "unclear sentence: brief language"


def _tokenizer():
    pytest.importorskip("kokoro_onnx")
    from kokoro_onnx.tokenizer import Tokenizer

    try:
        return Tokenizer(tts._espeak_config())
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"espeak-ng not usable here: {exc}")


def test_foreign_words_do_not_leak_language_flags_into_the_voice(caplog):
    tok = _tokenizer()
    text = tts.normalize_for_speech("On a décidé de déplacer le workshop au 5 décembre. There are 3 decisions.", "fr")
    with caplog.at_level("WARNING"):
        ph = tts.phonemes_for(text, "fr-fr", tok.vocab)
    assert "(en)" not in ph and "(fr)" not in ph  # kokoro-onnx's own path kept them: "e n" was spoken
    assert "wˈɜːkʃɒp" in ph  # the English word keeps its English pronunciation
    assert not [r for r in caplog.records if r.name == "phonemizer" or "mismatch" in r.getMessage()]


def test_ordinals_are_spoken_as_ordinals():
    assert tts.normalize_for_speech("December 5th and November 22nd", "en") == "December fifth and November twenty-second"
    assert tts.normalize_for_speech("le 1er mars et le 2e étage", "fr") == "le premier mars et le deuxième étage"


def test_kokoro_provider_choice(settings, monkeypatch):
    import onnxruntime as rt

    monkeypatch.setattr(rt, "get_available_providers", lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"])
    assert tts.providers(settings) == ["CUDAExecutionProvider", "CPUExecutionProvider"]
    assert tts.providers(settings.with_overrides(tts={"device": "cpu"})) == ["CPUExecutionProvider"]
    monkeypatch.setattr(rt, "get_available_providers", lambda: ["CPUExecutionProvider"])
    assert tts.providers(settings) == ["CPUExecutionProvider"]


# --------------------------------------------------------------- pipeline
def test_process_stores_measured_timings_and_history(storage, settings, fake_whisper, wav_file):
    from .test_pipeline import SCRIPT

    fake_whisper(SCRIPT)
    pipe = Pipeline(storage, settings)
    mid = pipe.create_from_audio(wav_file(12.0), title="Mesure", started_at="2026-11-09")
    pipe.process(mid, speak=False)
    t = storage.load_meta(mid)["timings"]
    for stage in ("audio_prep", "transcription", "extraction", "grounding", "writing"):
        assert stage in t["stages_s"], stage
    assert t["audio_s"] == pytest.approx(12.0, abs=0.1) and t["complete"] is True
    assert t["asr_detail_s"]["decode_s"] >= 0
    hist = perf.load_history(settings.paths.data_dir)
    assert hist and hist[-1]["stages_s"] == t["stages_s"]
    assert json.dumps(t)  # serialisable


def test_progress_reports_stage_codes(storage, settings, fake_whisper, wav_file):
    from .test_pipeline import SCRIPT

    fake_whisper(SCRIPT)
    pipe = Pipeline(storage, settings)
    mid = pipe.create_from_audio(wav_file(12.0), title="Codes", started_at="2026-11-09")
    seen = []
    pipe.process(mid, lambda p, m: seen.append(m), speak=False)
    stages = [m.split(":")[0] for m in seen]
    for code in ("audio_prep", "model_load", "transcription", "extraction", "grounding", "writing", "done"):
        assert code in stages, code
    assert all(" " not in m.split(":")[0] for m in seen), "codes, not sentences: the UI translates them"


# ------------------------------------------------------------- batched language detection
class _LangFeatures:
    """Feature extractor stand-in: one 'mel' row whose value is the clip's mean sample."""

    n_samples = 30 * 16000
    nb_max_frames = 3000

    def __call__(self, audio):
        return np.full((4, max(1, len(audio) // 160)), float(np.mean(audio)), dtype=np.float32)


class _LangInner:
    is_multilingual = True

    def __init__(self):
        self.batches = []

    def detect_language(self, encoded):
        self.batches.append(len(encoded))
        return [[("<|fr|>", 0.91)] if row.mean() > 0 else [("<|en|>", 0.87)] for row in encoded]


class _LangModel:
    def __init__(self):
        self.feature_extractor = _LangFeatures()
        self.model = _LangInner()
        self.single_calls = 0

    def encode(self, feats):
        assert feats.ndim == 3 and feats.shape[-1] == 3000  # padded like detect_language does
        return feats

    def detect_language(self, audio=None, **kw):
        self.single_calls += 1
        return ("fr", 0.91, []) if float(np.mean(audio)) > 0 else ("en", 0.87, [])


def test_segment_languages_batches_the_encoder_and_matches_one_by_one():
    from katib import asr

    rate = 16000
    samples = np.concatenate([np.full(2 * rate, 0.1 if i % 3 else -0.1, dtype=np.float32) for i in range(19)])
    spans = [(2.0 * i, 2.0 * i + 2.0) for i in range(19)]
    model = _LangModel()
    batched = asr.segment_languages(model, samples, spans)
    assert asr.LANGUAGE_BATCH.last_mode == "batched"
    assert model.model.batches == [8, 8, 3] and model.single_calls == 0
    one_by_one = [model.detect_language(audio=asr.clip(samples, a, b))[:2] for a, b in spans]
    assert batched == one_by_one


def test_segment_languages_falls_back_when_batching_is_unavailable():
    from katib import asr

    class Old:
        def detect_language(self, audio=None, **kw):
            return "ar", 0.7, []

    assert asr.segment_languages(Old(), np.zeros(32000, dtype=np.float32), [(0.0, 1.0), (1.0, 2.0)]) == [("ar", 0.7), ("ar", 0.7)]
    assert asr.LANGUAGE_BATCH.last_mode == "sequential"
