"""Approximate speaker grouping ("Pers A", "Pers B", …) computed locally.

Two embedding methods share the same clustering:

* ``neural`` (default when its 26 MB model is installed): WeSpeaker ResNet34 speaker
  embeddings (VoxCeleb, ONNX, run with onnxruntime) on Kaldi-style 80-bin log-mel
  features computed here with numpy (checked identical to sherpa-onnx's front-end:
  cosine 1.0000 on real speech). Chosen after a comparison on 12 real meeting clips and
  8 synthetic meetings (docs/BENCHMARKS.md, scripts/eval_diarization.py).
* ``mfcc`` (previous method, no model): MFCC statistics per transcript segment (mean and standard deviation of 19
cepstral coefficients after per-recording normalisation), cosine distance,
average-linkage agglomerative clustering with a distance threshold, then tiny clusters
are merged into their nearest neighbour. No model download, CPU only.

This groups similar voices; it does not identify people. Two similar voices can be
merged and one voice can be split when the recording changes. The UI presents labels
as approximate and lets the user rename or correct them.
"""

from __future__ import annotations

import numpy as np

from pathlib import Path
from threading import Lock

from .audio import SAMPLE_RATE, clip

VOICE_MODEL = "wespeaker_en_voxceleb_resnet34.onnx"
VOICE_MODEL_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/" + VOICE_MODEL
VOICE_MODEL_MB = 26
NEURAL_MIN_SECONDS = 0.5  # shorter segments take the label of their neighbour

N_FFT = 512
HOP = 160  # 10 ms
WIN = 400  # 25 ms
N_MELS = 40
N_MFCC = 20


def _mel_filterbank(sr: int = SAMPLE_RATE, n_fft: int = N_FFT, n_mels: int = N_MELS) -> np.ndarray:
    def hz_to_mel(f: np.ndarray | float) -> np.ndarray | float:
        return 2595.0 * np.log10(1.0 + np.asarray(f) / 700.0)

    def mel_to_hz(m: np.ndarray) -> np.ndarray:
        return 700.0 * (10 ** (m / 2595.0) - 1.0)

    mels = np.linspace(hz_to_mel(60.0), hz_to_mel(sr / 2 - 200), n_mels + 2)
    bins = np.floor((n_fft + 1) * mel_to_hz(mels) / sr).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        a, b, c = bins[m - 1], bins[m], bins[m + 1]
        if b > a:
            fb[m - 1, a:b] = (np.arange(a, b) - a) / (b - a)
        if c > b:
            fb[m - 1, b:c] = (c - np.arange(b, c)) / (c - b)
    return fb


_FB = _mel_filterbank()
_DCT = np.cos(np.pi / N_MELS * (np.arange(N_MELS)[None, :] + 0.5) * np.arange(N_MFCC)[:, None]).astype(np.float32)


def mfcc(samples: np.ndarray) -> np.ndarray:
    """(frames, N_MFCC) MFCC matrix."""
    if len(samples) < WIN:
        return np.zeros((0, N_MFCC), dtype=np.float32)
    emphasized = np.append(samples[0], samples[1:] - 0.97 * samples[:-1]).astype(np.float32)
    n_frames = 1 + (len(emphasized) - WIN) // HOP
    idx = np.arange(WIN)[None, :] + HOP * np.arange(n_frames)[:, None]
    frames = emphasized[idx] * np.hamming(WIN).astype(np.float32)
    spec = np.abs(np.fft.rfft(frames, n=N_FFT)) ** 2
    mel = np.log(spec @ _FB.T + 1e-8)
    return mel @ _DCT.T


def segment_embeddings(samples: np.ndarray, segments: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """Embeddings (n, 38) and a validity mask (segments with enough voiced frames)."""
    feats = mfcc(samples)
    if len(feats) == 0:
        return np.zeros((len(segments), 2 * (N_MFCC - 1))), np.zeros(len(segments), dtype=bool)
    # energy-based voice activity: keep the louder 60% of frames
    energy = feats[:, 0]
    voiced = energy > np.percentile(energy, 40)
    mu = feats[voiced, 1:].mean(axis=0)
    sd = feats[voiced, 1:].std(axis=0) + 1e-6
    embs, mask = [], []
    for seg in segments:
        a = int(float(seg["t_start"]) * SAMPLE_RATE / HOP)
        b = int(float(seg["t_end"]) * SAMPLE_RATE / HOP)
        sel = feats[a:b]
        v = voiced[a:b]
        sel = sel[v] if v.sum() >= 30 else sel
        if len(sel) < 30:
            embs.append(np.zeros(2 * (N_MFCC - 1)))
            mask.append(False)
            continue
        z = (sel[:, 1:] - mu) / sd
        embs.append(np.concatenate([z.mean(axis=0), z.std(axis=0)]))
        mask.append(True)
    return np.asarray(embs, dtype=np.float64), np.asarray(mask, dtype=bool)


def _cosine_dist(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na == 0 or nb == 0:
        return 1.0
    return float(1.0 - np.dot(a, b) / (na * nb))


SMALL_SHARE = 0.08  # a group with less than this share of the speech is suspect…
SMALL_SECONDS = 6.0  # …unless it holds this many seconds: then it is a person who spoke little
SMALL_MARGIN = 0.15  # its distance to the nearest voice must exceed the threshold by this much


def _unit(embs: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(embs, axis=1, keepdims=True)
    return np.divide(embs, norms, out=np.zeros_like(embs, dtype=np.float64), where=norms > 0)


def cluster(embs: np.ndarray, weights: np.ndarray, threshold: float, max_speakers: int) -> list[int]:
    """Average-linkage agglomerative clustering. Returns a cluster index per row.

    Works on one matrix of summed pair distances, updated at each merge, so an hour of
    meeting (about 800 segments) takes a second; recomputing every pair of groups at each
    step took 39 s for 200 segments and grew with the cube of their number."""
    n = len(embs)
    if n == 0:
        return []
    unit = _unit(np.asarray(embs, dtype=np.float64))
    dist = 1.0 - unit @ unit.T
    members: dict[int, list[int]] = {i: [i] for i in range(n)}
    size = np.ones(n)
    total = dist.copy()  # total[i, j]: sum of the distances between the rows of groups i and j
    mean = dist.copy()
    np.fill_diagonal(mean, np.inf)
    while len(members) > 1:
        i, j = divmod(int(np.argmin(mean)), n)
        if mean[i, j] > threshold and len(members) <= max_speakers:
            break
        i, j = min(i, j), max(i, j)
        members[i] += members.pop(j)
        size[i] += size[j]
        total[i] += total[j]
        total[:, i] = total[i]
        mean[j] = mean[:, j] = np.inf
        alive = [k for k in members if k != i]
        mean[i, alive] = mean[alive, i] = total[i, alive] / (size[i] * size[alive])
        mean[i, i] = np.inf

    clusters = list(members.values())

    def centroid(c: list[int]) -> np.ndarray:
        w = weights[c]
        return (embs[c] * w[:, None]).sum(axis=0) / max(w.sum(), 1e-9)

    # A small group is usually a stray fragment of a longer voice: it joins the nearest one,
    # unless it is long enough, and different enough, to be somebody who spoke little.
    limit = SMALL_SHARE * weights.sum()
    kept: list[list[int]] = []
    while len(clusters) > 1:
        c = next((c for c in clusters if weights[c].sum() < limit and c not in kept), None)
        if c is None:
            break
        others = [o for o in clusters if o is not c]
        cen = centroid(c)
        target = min(others, key=lambda o: _cosine_dist(cen, centroid(o)))
        if weights[c].sum() >= SMALL_SECONDS and _cosine_dist(cen, centroid(target)) > threshold + SMALL_MARGIN:
            kept.append(c)
            continue
        target += c
        clusters = others
    labels = [0] * n
    for k, c in enumerate(clusters):
        for i in c:
            labels[i] = k
    return labels


def uncertain_rows(embs: np.ndarray, weights: np.ndarray, labels: list[int], margin: float = 0.05) -> list[bool]:
    """Rows whose voice is about as close to another group as to their own."""
    groups = sorted(set(labels))
    if len(groups) < 2:
        return [False] * len(labels)
    arr = np.asarray(labels)
    out = []
    for i, own in enumerate(labels):
        dists = {}
        for g in groups:
            rows = np.where(arr == g)[0]
            if g == own and len(rows) > 1:
                rows = rows[rows != i]  # compare with the rest of the group, not with itself
            w = weights[rows]
            dists[g] = _cosine_dist(embs[i], (embs[rows] * w[:, None]).sum(axis=0) / max(w.sum(), 1e-9))
        alone = int((arr == own).sum()) == 1
        out.append(not alone and dists[own] > min(d for g, d in dists.items() if g != own) - margin)
    return out


# --------------------------------------------------------------------------- neural
def _kaldi_mel_banks(n_mels: int = 80, nfft: int = 512, sr: int = SAMPLE_RATE, low: float = 20.0, high: float = 7600.0) -> np.ndarray:
    """Kaldi mel filterbank (triangles in mel space; the Nyquist bin gets no weight)."""
    mel = lambda f: 1127.0 * np.log(1.0 + np.asarray(f, dtype=np.float64) / 700.0)  # noqa: E731
    nb = nfft // 2
    fft_mel = mel(np.arange(nb) * sr / nfft)
    lo, hi = float(mel(low)), float(mel(high))
    step = (hi - lo) / (n_mels + 1)
    banks = np.zeros((n_mels, nb + 1))
    for m in range(n_mels):
        left, centre, right = lo + m * step, lo + (m + 1) * step, lo + (m + 2) * step
        banks[m, :nb] = np.maximum(0.0, np.minimum((fft_mel - left) / (centre - left), (right - fft_mel) / (right - centre)))
    return banks


_BANKS = _kaldi_mel_banks()
_POVEY = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85


def fbank(samples: np.ndarray) -> np.ndarray:
    """80-dim log-mel features (25 ms / 10 ms, Povey window, pre-emphasis 0.97, frames
    centred with reflected edges, 20-7600 Hz) minus their mean over time — the input
    the WeSpeaker model was trained on. Samples in [-1, 1] at 16 kHz."""
    x = np.asarray(samples, dtype=np.float64) * 32768.0
    n_samples = len(x)
    n_frames = (n_samples + 80) // 160
    if n_samples < 2 or n_frames < 1:
        return np.zeros((0, 80), dtype=np.float32)
    idx = (np.arange(n_frames)[:, None] * 160 + 80 - 200) + np.arange(400)[None, :]
    idx = np.where(idx < 0, -idx - 1, idx)
    idx = np.where(idx >= n_samples, 2 * n_samples - 1 - idx, idx)
    idx = np.clip(idx, 0, n_samples - 1)
    frames = x[idx]
    frames = frames - frames.mean(axis=1, keepdims=True)
    frames = np.concatenate([frames[:, :1] * (1 - 0.97), frames[:, 1:] - 0.97 * frames[:, :-1]], axis=1)
    power = np.abs(np.fft.rfft(frames * _POVEY, 512)) ** 2
    feats = np.log(np.maximum(power @ _BANKS.T, np.finfo(np.float32).eps))
    return (feats - feats.mean(axis=0)).astype(np.float32)


_SESSIONS: dict[str, object] = {}
_SESSION_LOCK = Lock()


def voice_model_path(models_dir: Path) -> Path:
    return Path(models_dir) / "diarize" / VOICE_MODEL


def neural_available(models_dir: Path) -> bool:
    if not voice_model_path(models_dir).exists():
        return False
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


def _session(model_path: Path):
    key = str(model_path)
    with _SESSION_LOCK:
        if key not in _SESSIONS:
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            _SESSIONS[key] = ort.InferenceSession(key, sess_options=opts, providers=["CPUExecutionProvider"])
        return _SESSIONS[key]


def neural_embeddings(samples: np.ndarray, segments: list[dict], model_path: Path) -> tuple[np.ndarray, np.ndarray]:
    """WeSpeaker embeddings (n, 256) and a mask of segments long enough to embed."""
    sess = _session(model_path)
    name = sess.get_inputs()[0].name
    embs, mask = [], []
    for seg in segments:
        piece = clip(samples, float(seg["t_start"]), float(seg["t_end"]))
        if len(piece) < NEURAL_MIN_SECONDS * SAMPLE_RATE:
            embs.append(None)
            mask.append(False)
            continue
        out = sess.run(None, {name: fbank(piece)[None]})[0][0]
        embs.append(np.asarray(out, dtype=np.float64))
        mask.append(True)
    dim = next((len(e) for e in embs if e is not None), 256)
    return np.asarray([e if e is not None else np.zeros(dim) for e in embs]), np.asarray(mask, dtype=bool)


def download_voice_model(models_dir: Path, progress=None, *, fetch=None) -> dict:
    """Download the 26 MB voice model on explicit request (Settings → Download), never
    while a meeting is processed. Written to a .part file, renamed when complete."""
    progress = progress or (lambda p, m: None)
    target = voice_model_path(models_dir)
    if target.exists():
        progress(1.0, "download_done")
        return {"model": VOICE_MODEL, "already": True}
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    try:
        if fetch is not None:  # tests
            part.write_bytes(fetch(VOICE_MODEL_URL))
        else:
            import httpx

            with httpx.stream("GET", VOICE_MODEL_URL, follow_redirects=True, timeout=httpx.Timeout(60.0, connect=15.0)) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length") or VOICE_MODEL_MB * 1_000_000)
                done = 0
                with part.open("wb") as fh:
                    for chunk in r.iter_bytes(1 << 16):
                        fh.write(chunk)
                        done += len(chunk)
                        progress(min(0.99, done / total), f"download:{done // 1_000_000}/{total // 1_000_000}")
        if part.stat().st_size < 1_000_000:
            raise RuntimeError(f"incomplete file ({part.stat().st_size} bytes)")
        part.replace(target)
    except Exception as exc:  # noqa: BLE001
        part.unlink(missing_ok=True)
        from .i18n import LocalizedError

        raise LocalizedError("err.download_failed", model=VOICE_MODEL, error=str(exc)[:300]) from exc
    progress(1.0, "download_done")
    return {"model": VOICE_MODEL, "size_mb": round(target.stat().st_size / 1e6)}


def resolve_method(method: str, models_dir: Path) -> str:
    """auto -> neural when the voice model is installed, else none (no guessing)."""
    if method == "auto":
        return "neural" if neural_available(models_dir) else "none"
    if method == "neural" and not neural_available(models_dir):
        return "none"
    return method


def label_name(index: int) -> str:
    return f"Pers {chr(ord('A') + index)}" if index < 26 else f"Pers {index + 1}"


def diarize(
    samples: np.ndarray,
    segments: list[dict],
    threshold: float = 0.2,
    max_speakers: int = 8,
    *,
    method: str = "mfcc",
    model_path: Path | None = None,
) -> tuple[list[dict], list[dict]]:
    """Return (segments with speaker labels, participants). ``method``: mfcc | neural."""
    if not segments:
        return segments, []
    if method == "neural":
        if model_path is None:
            raise ValueError("neural diarization needs model_path")
        embs, mask = neural_embeddings(samples, segments, model_path)
    else:
        embs, mask = segment_embeddings(samples, segments)
    idx = np.where(mask)[0]
    out = [dict(s) for s in segments]
    if len(idx) == 0:
        return out, []
    weights = np.array([float(segments[i]["t_end"]) - float(segments[i]["t_start"]) for i in idx]) + 0.1
    raw = cluster(embs[idx], weights, threshold, max_speakers)
    # order labels by first appearance
    order: dict[int, int] = {}
    for r in raw:
        order.setdefault(r, len(order))
    assigned = {int(i): order[r] for i, r in zip(idx, raw)}
    unsure = {int(i) for i, u in zip(idx, uncertain_rows(embs[idx], weights, raw)) if u}
    last = None
    for i, seg in enumerate(out):
        k = assigned.get(i, last)
        if k is None:
            # too short to embed and nothing before it: take the next labelled one
            k = next((assigned[j] for j in range(i + 1, len(out)) if j in assigned), 0)
        seg["speaker"] = label_name(k)
        seg["speaker_id"] = f"spk{k + 1}"
        # too short to compare, or as close to another voice: shown with a question mark
        if len(order) > 1 and (i in unsure or i not in assigned):
            seg["speaker_uncertain"] = True
        else:
            seg.pop("speaker_uncertain", None)
        last = k
    participants = [{"id": f"spk{k + 1}", "name": label_name(k)} for k in range(len(order))]
    return out, participants


def diarize_audio(samples: np.ndarray, segments: list[dict], threshold: float, max_speakers: int) -> tuple[list[dict], list[dict]]:
    return diarize(samples, segments, threshold, max_speakers)


__all__ = ["diarize", "mfcc", "cluster", "segment_embeddings", "fbank", "neural_embeddings", "resolve_method", "voice_model_path", "clip"]
