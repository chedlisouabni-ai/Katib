"""The demo speaks for a minute on a slow computer: it has to say so and be stoppable."""

import json

import numpy as np
import pytest

from katib import demo, i18n, tts


class _Voice:
    def __init__(self):
        self.calls = 0

    def create(self, *_a, **_k):
        self.calls += 1
        return np.zeros(1600, dtype=np.float32), 16000


@pytest.fixture
def voice(monkeypatch):
    v = _Voice()
    monkeypatch.setattr(tts, "status", lambda _s: (True, ""))
    monkeypatch.setattr(tts, "_engine", lambda _s: v)
    return v


def test_demo_reports_each_line_in_both_languages(settings, voice):
    seen = []
    _, gold = demo.generate_demo_audio(settings, force=True, progress=lambda p, m: seen.append(m))
    total = len(json.loads(gold.read_text(encoding="utf-8"))["segments"])
    assert seen[0] == f"demo:1/{total}" and seen[-1] == f"demo:{total}/{total}"
    assert i18n.progress_text(seen[0], "en").startswith("Recording the demo voices")
    assert i18n.progress_text(seen[0], "fr").startswith("Enregistrement des voix")


def test_demo_can_be_stopped_while_the_voices_are_recorded(settings, voice):
    def stop(_p, message):
        if message.startswith("demo:3/"):
            raise InterruptedError

    with pytest.raises(InterruptedError):
        demo.generate_demo_audio(settings, force=True, progress=stop)
    assert voice.calls == 2 and not demo.demo_paths(settings)[1].exists()
