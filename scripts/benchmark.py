r"""Measure where Katib spends its time on THIS machine, stage by stage.

    .venv\Scripts\python scripts\benchmark.py reunion-test.wav --label baseline
    .venv/bin/python scripts/benchmark.py data/demo/fake_meeting.wav --runs 2

The meeting is processed `--runs` times in one process: run 1 is "cold" (models not yet in
this process), the next runs are "warm". Work happens in a throw-away data folder
(bench/tmp-*): your meetings and database are never touched; the downloaded models are
read from data/models. Results (timings, GPU memory, LLM calls, the minutes produced) go
to bench/results/<date>-<label>.json for before/after comparisons.

Timings come from wrapping Katib's own functions, so the script works on any version of
the code; when the pipeline records its own timings they are saved too.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("PYTHONUTF8", "1")

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


class Recorder:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.counts: dict[str, int] = {}
        self.llm: list[dict] = []
        self.t0 = time.perf_counter()
        self.lock = threading.Lock()

    def reset(self) -> None:
        with self.lock:
            self.events, self.counts, self.llm = [], {}, []
            self.t0 = time.perf_counter()

    def add(self, stage: str, start: float, end: float) -> None:
        with self.lock:
            self.events.append({"stage": stage, "start_s": round(start - self.t0, 3), "dur_s": round(end - start, 3)})

    def count(self, name: str) -> None:
        with self.lock:
            self.counts[name] = self.counts.get(name, 0) + 1

    def totals(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for e in self.events:
            out[e["stage"]] = round(out.get(e["stage"], 0.0) + e["dur_s"], 3)
        return out


REC = Recorder()


def wrap(obj, name: str, stage: str | None = None, counter: str | None = None) -> bool:
    fn = getattr(obj, name, None)
    if fn is None or getattr(fn, "_bench", False):
        return False

    def wrapper(*a, **k):
        if counter:
            REC.count(counter)
        t = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            if stage:
                REC.add(stage, t, time.perf_counter())

    wrapper._bench = True  # type: ignore[attr-defined]
    wrapper.__wrapped__ = fn  # type: ignore[attr-defined]
    setattr(obj, name, wrapper)
    return True


class GpuSampler(threading.Thread):
    """Polls nvidia-smi for the GPU memory in use (MiB)."""

    def __init__(self, every: float = 0.5) -> None:
        super().__init__(daemon=True)
        self.every = every
        self.samples: list[tuple[float, int]] = []
        self.stop_flag = threading.Event()
        self.exe = shutil.which("nvidia-smi")

    def read(self) -> int | None:
        if not self.exe:
            return None
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            out = subprocess.run([self.exe, "--query-gpu=memory.used", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5, creationflags=flags)
            return int(out.stdout.strip().splitlines()[0])
        except Exception:  # noqa: BLE001
            return None

    def run(self) -> None:
        while not self.stop_flag.is_set():
            v = self.read()
            if v is not None:
                self.samples.append((time.perf_counter() - REC.t0, v))
            self.stop_flag.wait(self.every)

    def summary(self) -> dict:
        if not self.samples:
            return {}
        vals = [v for _, v in self.samples]
        return {"min_mib": min(vals), "peak_mib": max(vals), "samples": len(vals)}


def machine_info(settings) -> dict:
    info: dict = {
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "cpu": platform.processor() or platform.machine(),
        "cpu_count": os.cpu_count(),
        "data_path_has_non_ascii": not str(ROOT).isascii(),
    }
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            out = subprocess.run([smi, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"], capture_output=True, text=True, timeout=10)
            info["gpu"] = out.stdout.strip()
        except Exception:  # noqa: BLE001
            pass
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                            ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ax", ctypes.c_ulonglong)]

            ms = MS()
            ms.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            info["ram_gb"] = round(ms.total / 2**30, 1)
        else:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal"):
                    info["ram_gb"] = round(int(line.split()[1]) / 2**20, 1)
    except Exception:  # noqa: BLE001
        pass
    versions = {}
    for mod in ("faster_whisper", "ctranslate2", "onnxruntime", "kokoro_onnx", "numpy"):
        try:
            m = __import__(mod)
            versions[mod] = getattr(m, "__version__", "?")
        except Exception:  # noqa: BLE001
            versions[mod] = None
    info["versions"] = versions
    try:
        import httpx

        info["ollama"] = httpx.get(settings.llm.url.rstrip("/") + "/api/version", timeout=3).json().get("version")
    except Exception:  # noqa: BLE001
        info["ollama"] = None
    info["config"] = {
        "asr_model": settings.asr.model,
        "asr_device": settings.asr.device,
        "asr_compute_type": settings.asr.compute_type,
        "llm_model": settings.llm.model,
        "llm_keep_alive": settings.llm.keep_alive,
        "llm_enabled": settings.llm.enabled,
        "tts_enabled": settings.tts.enabled,
    }
    return info


def ollama_ps(settings) -> list[dict]:
    """Loaded models with their size and the part of it in VRAM (100 % = fully on the GPU)."""
    try:
        import httpx

        models = httpx.get(settings.llm.url.rstrip("/") + "/api/ps", timeout=3, trust_env=False).json().get("models", [])
    except Exception:  # noqa: BLE001
        return []
    out = []
    for m in models:
        size, vram = m.get("size") or 0, m.get("size_vram") or 0
        out.append({
            "name": m.get("name"),
            "size_mb": round(size / 2**20),
            "vram_mb": round(vram / 2**20),
            "gpu_share": round(vram / size, 3) if size else None,
            "context_length": m.get("context_length"),
        })
    return out


def ollama_loaded(settings) -> list[str]:
    return [m["name"] for m in ollama_ps(settings)]


def instrument(settings) -> list[str]:
    from katib import asr, audio, extraction, grounding, llm, pipeline, summarize, tts

    done = []
    for obj, name, stage, counter in [
        (audio, "convert_to_wav16k", "audio_convert", None),
        (asr, "_load_model", "whisper_load", "whisper_loads"),
        (asr, "transcribe", "transcription_total", None),
        (pipeline, "diarize", "diarization", None),
        (extraction, "build_notes", "extraction_total", None),
        (grounding, "ground_items", "grounding", None),
        (grounding, "dedupe", "dedupe", None),
        (summarize, "build_minutes", "minutes", None),
        (summarize, "build_brief_text", "brief_text", None),
        (tts, "_engine", "tts_engine", None),
        (tts, "probe_espeak", "tts_probe", None),
        (tts, "synthesize", "tts_total", None),
        (llm.OllamaClient, "generate", None, "llm_generate_calls"),
        (llm.OllamaClient, "unload", "llm_unload", "llm_unloads"),
        (asr, "release_models", None, "whisper_releases"),
        (asr, "park_models", None, "whisper_parks_to_ram"),
    ]:
        if wrap(obj, name, stage, counter):
            done.append(f"{getattr(obj, '__name__', obj)}.{name}")

    post = getattr(llm.OllamaClient, "_post", None)
    if post is not None and not getattr(post, "_bench", False):

        def post_wrapper(self, url, payload, timeout):
            t = time.perf_counter()
            resp = post(self, url, payload, timeout)
            if url.endswith("/api/chat") and isinstance(resp, dict):
                REC.llm.append({
                    "wall_s": round(time.perf_counter() - t, 3),
                    "load_s": round((resp.get("load_duration") or 0) / 1e9, 3),
                    "prompt_tokens": resp.get("prompt_eval_count"),
                    "prompt_s": round((resp.get("prompt_eval_duration") or 0) / 1e9, 3),
                    "output_tokens": resp.get("eval_count"),
                    "output_s": round((resp.get("eval_duration") or 0) / 1e9, 3),
                })
            return resp

        post_wrapper._bench = True  # type: ignore[attr-defined]
        llm.OllamaClient._post = post_wrapper
        done.append("OllamaClient._post")
    return done


def run_once(pipe, src: Path, label: str, n: int) -> dict:
    REC.reset()
    t = time.perf_counter()
    mid = pipe.create_from_audio(src, title=f"bench {label} {n}")
    t_import = time.perf_counter()
    result = pipe.process(mid)
    end = time.perf_counter()
    meta = pipe.storage.load_meta(mid)
    minutes = pipe.storage.load_minutes(mid) or {}
    transcript = pipe.storage.load_transcript(mid) or {}
    totals = REC.totals()
    llm_load = round(sum(c["load_s"] for c in REC.llm), 3)
    return {
        "run": n,
        "meeting_id": mid,
        "total_s": round(end - t, 3),
        "import_s": round(t_import - t, 3),
        "process_s": round(end - t_import, 3),
        "stages_s": totals,
        "derived_s": {
            "transcription_without_load": round(totals.get("transcription_total", 0) - totals.get("whisper_load", 0), 3),
            "llm_model_load_in_ollama": llm_load,
            "llm_wall_total": round(sum(c["wall_s"] for c in REC.llm), 3),
        },
        "counts": dict(REC.counts),
        "llm_calls": list(REC.llm),
        "timeline": list(REC.events),
        "pipeline_timings": meta.get("timings"),
        "asr_device": transcript.get("device"),
        "asr_compute_type": transcript.get("compute_type"),
        "segments": len(transcript.get("segments") or []),
        "minutes_method": minutes.get("method"),
        "counts_items": {k: len(minutes.get(k) or []) for k in ("decisions", "action_items", "open_questions")},
        "ollama_after": ollama_ps(pipe.settings),
        "brief_audio": bool((result or {}).get("brief", {}).get("audio")),
        "minutes_md": (pipe.storage.meeting_dir(mid) / "minutes.md").read_text(encoding="utf-8") if (pipe.storage.meeting_dir(mid) / "minutes.md").exists() else None,
        # what the checks did, so a quality change can be explained from the result file
        "prompts": {"extract": _notes_prompt(pipe, mid), "minutes": minutes.get("prompt")},
        "warnings": minutes.get("warnings") or [],
        "removed_sentences": minutes.get("removed_sentences") or [],
        "item_flags": {
            it.get("id"): it.get("flags")
            for k in ("decisions", "action_items", "open_questions")
            for it in (minutes.get(k) or [])
            if it.get("flags")
        },
    }


def _notes_prompt(pipe, mid: str) -> str | None:
    return (pipe.storage.load_notes(mid) or {}).get("prompt")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("audio", help="audio file to process (e.g. reunion-test.wav)")
    ap.add_argument("--label", default="run")
    ap.add_argument("--runs", type=int, default=2, help="runs in one process: 1 cold + warm ones (default 2)")
    ap.add_argument("--cold-llm", action="store_true", help="unload Qwen from Ollama before the first run")
    ap.add_argument("--keep", action="store_true", help="keep the temporary data folder")
    args = ap.parse_args()

    src = Path(args.audio).resolve()
    if not src.exists():
        print(f"Audio file not found: {src}", file=sys.stderr)
        return 2

    from katib import config as kconfig

    real = kconfig.load_settings()
    real_models = real.paths.models_dir
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    tmp = ROOT / "bench" / f"tmp-{stamp}"
    env = dict(os.environ, KATIB_DATA_DIR=str(tmp))
    settings = kconfig.load_settings(environ=env)
    # Reuse the downloaded models; everything else goes to the throw-away folder.
    kconfig.Paths.models_dir = property(lambda self, _m=real_models: _m)  # type: ignore[assignment]
    settings.paths.ensure()
    kconfig.set_settings(settings)

    from katib.pipeline import Pipeline
    from katib.storage import Storage

    wrapped = instrument(settings)
    info = machine_info(settings)
    print(f"Katib benchmark — {src.name} — {info.get('gpu') or 'no NVIDIA GPU'} — Ollama {info.get('ollama')}")
    if args.cold_llm:
        try:
            from katib.llm import OllamaClient

            OllamaClient(settings.llm).unload()
            time.sleep(2)
        except Exception:  # noqa: BLE001
            pass
    sampler = GpuSampler()
    sampler.start()
    pipe = Pipeline(storage=Storage(settings), settings=settings)
    runs = []
    try:
        for n in range(1, args.runs + 1):
            loaded_before = ollama_loaded(settings)
            print(f"\n--- run {n}/{args.runs} ({'cold' if n == 1 else 'warm'}) — Ollama models loaded: {loaded_before or 'none'}")
            r = run_once(pipe, src, args.label, n)
            r["kind"] = "cold" if n == 1 else "warm"
            r["ollama_loaded_before"] = loaded_before
            runs.append(r)
            print(f"total {r['total_s']:.1f} s  (import {r['import_s']:.1f} s, processing {r['process_s']:.1f} s)")
            for stage, d in sorted(r["stages_s"].items(), key=lambda kv: -kv[1]):
                print(f"  {stage:<24} {d:7.2f} s")
            pt = r.get("pipeline_timings") or {}
            calls = pt.get("llm_calls") or r["llm_calls"]
            print(f"  Qwen calls {r['counts'].get('llm_generate_calls', 0)}, HTTP chat calls {len(calls)}, "
                  f"Qwen load inside Ollama {sum(c.get('load_s') or 0 for c in calls):.1f} s, Whisper loads from disk {r['counts'].get('whisper_loads', 0)}")
            if pt.get("stages_s"):
                print("  Katib stage timings (meta.timings): " + ", ".join(f"{k} {v:.1f}s" for k, v in pt["stages_s"].items()))
            for m in r.get("ollama_after") or []:
                print(f"  Ollama: {m['name']} {m['size_mb']} MB, {round((m['gpu_share'] or 0) * 100)} % on GPU, context {m.get('context_length')}")
    finally:
        sampler.stop_flag.set()
        sampler.join(timeout=2)
    out = {
        "label": args.label,
        "date": datetime.now().astimezone().isoformat(timespec="seconds"),
        "audio": src.name,
        "audio_duration_s": None,
        "machine": info,
        "gpu_memory": sampler.summary(),
        "instrumented": wrapped,
        "runs": runs,
    }
    try:
        from katib import audio as kaudio

        out["audio_duration_s"] = round(kaudio.duration_of(src), 2)
    except Exception:  # noqa: BLE001
        pass
    res_dir = ROOT / "bench" / "results"
    res_dir.mkdir(parents=True, exist_ok=True)
    path = res_dir / f"{stamp}-{args.label}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nGPU memory: {out['gpu_memory'] or 'n/a'}")
    print(f"Saved: {path}")
    if not args.keep:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
