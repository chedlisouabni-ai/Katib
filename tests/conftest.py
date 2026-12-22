"""Shared fixtures. Everything runs offline: no GPU, no Ollama, no Kokoro, no network.

* ``settings``  isolated data directory, LLM and TTS disabled unless a test enables them;
* ``FakeOllama`` a scripted stand-in for the Ollama HTTP API (records every request);
* ``fake_whisper`` a stand-in for faster-whisper that "hears" a scripted list of segments.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import numpy as np
import pytest

from katib import asr
from katib.config import load_settings, set_settings
from katib.llm import OllamaClient
from katib.storage import Storage

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / "eval" / "gold"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    env = {
        "KATIB_HOME": str(ROOT),
        "KATIB_DATA_DIR": str(tmp_path / "data"),
        "KATIB_CONFIG": str(tmp_path / "absent.toml"),
        "KATIB_LLM_ENABLED": "0",
        "KATIB_TTS_ENABLED": "0",
    }
    s = load_settings(environ=env)
    s.paths.ensure()
    set_settings(s)
    yield s
    set_settings(None)


@pytest.fixture
def storage(settings):
    return Storage(settings)


def load_gold_transcript(name: str) -> dict:
    return json.loads((GOLD / "transcripts" / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture
def demo_transcript() -> dict:
    return load_gold_transcript("demo-multilingual")


@pytest.fixture
def demo_meta() -> dict:
    return {"meeting_id": "demo", "title": "Démo", "started_at": "2026-11-09T18:00:00", "participants": [], "output_language": "fr"}


# --------------------------------------------------------------------- Ollama
class FakeOllama:
    """Answers /api/chat according to the requested JSON schema (extract, minutes, brief, qa)."""

    MODEL = "qwen2.5:7b-instruct"

    def __init__(self, **handlers: Any):
        self.handlers: dict[str, Any] = handlers
        self.calls: list[dict] = []
        self.server_up = True

    @staticmethod
    def kind_of(payload: dict) -> str:
        props = set((payload.get("format") or {}).get("properties", {}))
        if "items" in props:
            return "extract"
        if "found" in props:
            return "qa"
        if "summary" in props:
            return "minutes"
        if "text" in props:
            return "brief"
        return "other"

    def post(self, url: str, payload: dict, timeout: float) -> dict:
        if not self.server_up:
            import httpx

            raise httpx.ConnectError("connection refused")
        if url.endswith("/api/generate"):
            return {}
        self.calls.append(payload)
        kind = self.kind_of(payload)
        handler = self.handlers.get(kind)
        if handler is None:
            raise AssertionError(f"unexpected {kind} call")
        data = handler(payload) if callable(handler) else handler
        required = (payload.get("format") or {}).get("required", [])
        if isinstance(data, dict) and "key_points" in required:
            data = {"key_points": [], **data}  # the real model is forced to give it by the schema
        content = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        return {"message": {"role": "assistant", "content": content}}

    def get(self, url: str, timeout: float) -> dict:
        if not self.server_up:
            raise ConnectionError("down")
        return {"models": [{"name": self.MODEL}]}

    def client(self, settings) -> OllamaClient:
        return OllamaClient(settings.llm, transport=self.post, getter=self.get)

    def calls_of(self, kind: str) -> list[dict]:
        return [c for c in self.calls if self.kind_of(c) == kind]


@pytest.fixture
def llm_settings(settings):
    return settings.with_overrides(llm={"enabled": True})


def user_message(payload: dict) -> str:
    return next(m["content"] for m in payload["messages"] if m["role"] == "user")


# -------------------------------------------------------------------- Whisper
class _FakeInnerModel:
    is_multilingual = True


class FakeWhisper:
    """Mimics faster_whisper.WhisperModel.transcribe / detect_language."""

    def __init__(self, script: list[tuple[float, float, str, str]]):
        self.script = script  # (start, end, text, language)
        self.model = _FakeInnerModel()
        self.calls: list[dict] = []

    def transcribe(self, samples, **kwargs):
        self.calls.append(kwargs)
        segs = []
        for start, end, text, _lang in self.script:
            words = []
            toks = text.split()
            step = (end - start) / max(1, len(toks))
            for i, tok in enumerate(toks):
                words.append(SimpleNamespace(word=" " + tok, start=start + i * step, end=start + (i + 1) * step, probability=0.9))
            segs.append(SimpleNamespace(start=start, end=end, text=" " + text, words=words))
        info = SimpleNamespace(language=self.script[0][3] if self.script else "en", language_probability=0.9)
        return iter(segs), info

    def detect_language(self, audio=None, **kwargs):
        n = len(audio) / 16000.0
        # Pick the scripted segment whose duration matches the clip.
        best = min(self.script, key=lambda s: abs((s[1] - s[0]) - n))
        return best[3], 0.8, []


@pytest.fixture
def fake_whisper(monkeypatch) -> Callable[[list], FakeWhisper]:
    def install(script):
        model = FakeWhisper(script)
        loaded = asr.LoadedModel(model, "fake-whisper", "cpu", "int8", None)
        monkeypatch.setattr(asr.MODELS, "get", lambda settings, name=None: loaded)
        return model

    return install


@pytest.fixture
def wav_file(tmp_path) -> Callable[[float], Path]:
    from katib import audio

    def make(seconds: float = 6.0, name: str = "meeting.wav", rate: int = 16000) -> Path:
        t = np.arange(int(seconds * rate)) / rate
        samples = 0.2 * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.5 * t))
        path = tmp_path / name
        audio.save_wav(path, samples.astype(np.float32), rate)
        return path

    return make
