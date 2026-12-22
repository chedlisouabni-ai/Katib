"""Audio I/O: decode anything ffmpeg reads (WAV, MP3, M4A, OGG, WEBM…) to 16 kHz mono,
record from the microphone, play, and encode OGG/Opus.

ffmpeg comes from ``imageio-ffmpeg`` (no system package needed); a system ``ffmpeg``
is used when the bundled one is missing.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

from .i18n import LocalizedError, encode
from .util import IS_WINDOWS, replace_file, script_cmd

SAMPLE_RATE = 16000
SUPPORTED_EXTENSIONS = {".wav", ".mp3", ".m4a", ".ogg", ".oga", ".opus", ".webm", ".flac", ".aac", ".mp4", ".mkv", ".wma"}


class AudioError(LocalizedError):
    pass


def ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            return exe
    except Exception:  # noqa: BLE001
        pass
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    raise AudioError("err.ffmpeg_missing", cmd=script_cmd("bootstrap"))


def _run_ffmpeg(args: list[str]) -> None:
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args]
    try:
        # No console window flashing on Windows when Katib runs from the web interface.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0
        proc = subprocess.run(cmd, capture_output=True, timeout=1800, creationflags=flags)
    except subprocess.TimeoutExpired as exc:
        raise AudioError("err.ffmpeg_timeout") from exc
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        text = " ".join(msg).lower()
        if "does not contain any stream" in text or "output file is empty" in text or "matches no streams" in text:
            raise AudioError("err.audio_no_track")
        if "no space left" in text:
            raise AudioError("err.disk_full")
        if "invalid data found" in text or "moov atom not found" in text or "could not find codec" in text or "failed to read" in text or "error opening input" in text:
            raise AudioError("err.audio_unreadable")
        raise AudioError("err.ffmpeg", error=msg[-1] if msg else f"code {proc.returncode}")


def convert_to_wav16k(src: str | Path, dst: str | Path) -> Path:
    """Decode ``src`` and write a 16 kHz mono 16-bit WAV to ``dst``."""
    src, dst = Path(src), Path(dst)
    if not src.exists():
        raise AudioError("err.audio_not_found", path=src)
    if src.stat().st_size == 0:
        raise AudioError("err.audio_empty")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".tmp.wav")
    try:
        _run_ffmpeg(["-i", str(src), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-sample_fmt", "s16", str(tmp)])
        if duration_of(tmp) < 0.2:
            raise AudioError("err.audio_no_signal")
        replace_file(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)
    return dst


def load_wav(path: str | Path) -> np.ndarray:
    """Float32 mono samples at 16 kHz. Converts through ffmpeg when needed."""
    path = Path(path)
    try:
        info = sf.info(str(path))
        if info.samplerate == SAMPLE_RATE and info.channels == 1:
            data, _ = sf.read(str(path), dtype="float32", always_2d=False)
            return np.asarray(data, dtype=np.float32)
    except RuntimeError:
        pass
    tmp = path.with_name(path.stem + ".16k.tmp.wav")
    try:
        convert_to_wav16k(path, tmp)
        data, _ = sf.read(str(tmp), dtype="float32", always_2d=False)
        return np.asarray(data, dtype=np.float32)
    finally:
        tmp.unlink(missing_ok=True)


def save_wav(path: str | Path, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.clip(samples, -1.0, 1.0), sample_rate, subtype="PCM_16")
    return path


def duration_of(path: str | Path) -> float:
    try:
        info = sf.info(str(path))
        return float(info.frames) / float(info.samplerate)
    except RuntimeError:
        return 0.0


def pcm16_to_float(data: bytes) -> np.ndarray:
    if len(data) % 2:
        data = data[:-1]
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0


def clip(samples: np.ndarray, t_start: float, t_end: float, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    a = max(0, int(t_start * sample_rate))
    b = min(len(samples), int(t_end * sample_rate))
    return samples[a:b]


def encode_ogg(src: str | Path, dst: str | Path) -> Path:
    """Encode to OGG/Opus (voice, 32 kb/s) — the format WhatsApp plays as a voice note."""
    dst = Path(dst)
    try:
        _run_ffmpeg(["-i", str(src), "-c:a", "libopus", "-b:a", "32k", "-application", "voip", str(dst)])
    except AudioError:
        _run_ffmpeg(["-i", str(src), "-c:a", "libvorbis", "-q:a", "3", str(dst)])
    return dst


def _sounddevice():
    try:
        import sounddevice as sd  # type: ignore
    except Exception as exc:  # noqa: BLE001 - OSError when PortAudio is missing
        raise AudioError("err.sounddevice_missing", error=type(exc).__name__) from exc
    return sd


def microphone_status(device: int | str | None = None) -> tuple[bool, str]:
    try:
        sd = _sounddevice()
    except AudioError as exc:
        return False, exc.code
    try:
        dev = sd.query_devices(device, kind="input") if device is not None else sd.query_devices(kind="input")
        return True, str(dev.get("name", "micro"))
    except Exception as exc:  # noqa: BLE001
        return False, encode("err.no_microphone", error=exc)


def input_devices() -> list[dict]:
    """Microphones PortAudio can open: index, name, channels, host API, default flag."""
    sd = _sounddevice()
    try:
        default_in = sd.default.device[0]
    except Exception:  # noqa: BLE001
        default_in = None
    try:
        apis = [a.get("name", "") for a in sd.query_hostapis()]
    except Exception:  # noqa: BLE001
        apis = []
    out = []
    for i, dev in enumerate(sd.query_devices()):
        if int(dev.get("max_input_channels", 0) or 0) <= 0:
            continue
        api_idx = dev.get("hostapi")
        out.append(
            {
                "index": i,
                "name": str(dev.get("name", f"#{i}")),
                "channels": int(dev["max_input_channels"]),
                "hostapi": apis[api_idx] if isinstance(api_idx, int) and api_idx < len(apis) else "",
                "default": i == default_in,
            }
        )
    return out


def resolve_device(device: int | str | None) -> int | None:
    """A device index from an index, a name fragment (case-insensitive) or None (default)."""
    if device is None or str(device).strip() == "":
        return None
    text = str(device).strip()
    if text.isdigit():
        return int(text)
    matches = [d for d in input_devices() if text.lower() in d["name"].lower()]
    if not matches:
        raise AudioError("err.mic_not_found", device=text)
    return matches[0]["index"]


def level_check(seconds: float = 3.0, device: int | str | None = None) -> dict:
    """Record a few seconds (kept in memory only) and report the peak and RMS levels."""
    sd = _sounddevice()
    idx = resolve_device(device)
    frames = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=idx)
    sd.wait()
    x = np.asarray(frames[:, 0], dtype=np.float32)
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    rms = float(np.sqrt(np.mean(x**2))) if x.size else 0.0
    return {"device": idx, "peak": round(peak, 4), "rms": round(rms, 4), "silent": peak < 0.01}


def record(seconds: float, dst: str | Path, device: int | str | None = None) -> Path:
    sd = _sounddevice()
    idx = resolve_device(device)
    ok, msg = microphone_status(idx)
    if not ok:
        raise AudioError(msg)  # already a stored message: shown translated
    frames = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=idx)
    sd.wait()
    return save_wav(dst, frames[:, 0])


def play(path: str | Path) -> None:
    ok, msg = microphone_status()
    data, sr = sf.read(str(path), dtype="float32")
    try:
        import sounddevice as sd  # type: ignore

        sd.play(data, sr)
        sd.wait()
    except Exception as exc:  # noqa: BLE001
        raise AudioError("err.audio_play", error=exc, path=path) from exc
