"""Microphone listing and selection (sounddevice replaced by a fake: no audio hardware here)."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import numpy as np
import pytest

from katib import audio
from katib.cli import main


class FakeSD:
    def __init__(self, level: float = 0.3):
        self.level = level
        self.default = SimpleNamespace(device=(2, 0))
        self.recorded: list[dict] = []

    def query_hostapis(self):
        return [{"name": "MME"}, {"name": "Windows WASAPI"}]

    def query_devices(self, device=None, kind=None):
        devices = [
            {"name": "Speakers (Realtek)", "max_input_channels": 0, "hostapi": 0},
            {"name": "Micro casque USB – µ", "max_input_channels": 1, "hostapi": 1},
            {"name": "Microphone Array (Intel)", "max_input_channels": 2, "hostapi": 0},
        ]
        if kind == "input":
            idx = self.default.device[0] if device is None else int(device)
            return devices[idx]
        return devices

    def rec(self, n, samplerate, channels, dtype, device=None):
        self.recorded.append({"n": n, "device": device})
        return np.full((n, channels), self.level, dtype=np.float32)

    def wait(self):
        return None


@pytest.fixture
def fake_sd(monkeypatch):
    sd = FakeSD()
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    return sd


def test_input_devices_lists_only_microphones(fake_sd):
    devices = audio.input_devices()
    assert [d["index"] for d in devices] == [1, 2]
    assert devices[0]["name"] == "Micro casque USB – µ" and devices[0]["hostapi"] == "Windows WASAPI"
    assert devices[1]["default"] is True


def test_device_by_number_or_name(fake_sd):
    assert audio.resolve_device(None) is None
    assert audio.resolve_device("1") == 1
    assert audio.resolve_device("usb") == 1
    with pytest.raises(audio.AudioError) as err:
        audio.resolve_device("Blue Yeti")
    assert err.value.key == "err.mic_not_found"


def test_record_uses_the_chosen_device(fake_sd, tmp_path):
    out = audio.record(0.5, tmp_path / "a.wav", device="intel")
    assert out.exists() and fake_sd.recorded[-1]["device"] == 2


def test_level_check_flags_silence(fake_sd):
    assert audio.level_check(0.2)["silent"] is False
    fake_sd.level = 0.0
    assert audio.level_check(0.2)["silent"] is True


def test_cli_mic_lists_and_tests(fake_sd, settings, capsys):
    assert main(["--lang", "en", "mic", "--test", "0.2", "--device", "usb"]) == 0
    out = capsys.readouterr().out
    assert "Micro casque USB – µ" in out and "*   2" in out and "Peak level 30 %" in out


def test_missing_portaudio_is_a_clear_message(monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", None)  # import raises ImportError
    ok, msg = audio.microphone_status()
    assert not ok and msg.startswith("err.sounddevice_missing")
