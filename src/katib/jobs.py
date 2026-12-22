"""Background jobs: one worker thread, so GPU stages never run concurrently.

Job state is persisted in SQLite (survives a page reload; a server restart marks
unfinished jobs as interrupted) and mirrored in memory with a version counter so the
WebSocket can push updates as they happen.

Progress is reported per stage (``ProgressTracker``): the list of stages the job will
run, the one running now with its measured elapsed time and its own real progress when
it has one (seconds of audio decoded, windows extracted), the measured duration of the
finished stages, and — only when this machine has measured history for every remaining
stage — an overall percentage and a remaining time. Without history the UI shows
elapsed time and the current step, never an invented percentage.
"""

from __future__ import annotations

import queue
import threading
import time
import traceback
from dataclasses import dataclass
from typing import Any, Callable

from . import perf
from .i18n import code_of
from .pipeline import Pipeline
from .storage import Job, Storage
from .util import log

# progress code (before ":") -> user-visible stage
CODE_STAGE = {
    "audio_prep": "audio_prep",
    "model_load": "model_load",
    "transcription": "transcription",
    "language": "transcription",
    "redecode": "transcription",
    "transcription_done": "transcription",
    "diarization": "diarization",
    "extraction": "extraction",
    "grounding": "grounding",
    "notes_done": "grounding",
    "writing": "writing",
    "minutes_done": "writing",
    "brief_text": "writing",
    "tts": "tts",
    "brief_done": "tts",
    "download": "download",
    "download_done": "download",
}


def plan_for(kind: str, params: dict, pipeline: Pipeline | None, meeting_id: str | None) -> list[str]:
    """Stages a job will go through, in order (used to draw the stepper)."""
    settings = pipeline.settings if pipeline else None
    has_transcript = bool(pipeline and meeting_id and pipeline.storage.load_transcript(meeting_id))
    stages: list[str] = []
    redo = params.get("redo")
    if kind == "process" and has_transcript and redo != "transcript" and pipeline and meeting_id:
        if pipeline.wants_voices(meeting_id, params.get("diarize"), force=redo == "voices"):
            stages.append("diarization")
    if kind == "transcribe" or (kind == "process" and (not has_transcript or redo == "transcript")):
        stages += ["audio_prep", "model_load", "transcription"]
        diar = params.get("diarize")
        if diar is None and settings is not None:
            diar = settings.diarize.enabled
        if diar and pipeline and pipeline.voice_method() != "none":
            stages.append("diarization")
    if kind in ("process", "minutes") and params.get("minutes", True):
        stages += ["extraction", "grounding", "writing"]
    if (kind == "process" and params.get("brief", True)) or kind == "brief" or (kind == "minutes" and params.get("brief")):
        if "writing" not in stages:
            stages.append("writing")
        if params.get("speak", True) and (settings is None or settings.tts.enabled):
            stages.append("tts")
    if kind == "demo":
        stages = ["transcription", "extraction", "grounding", "writing"]
    if kind == "download_model":
        stages = ["download"]
    if kind == "import_library":
        stages = ["import"]
    return stages


class ProgressTracker:
    """Turns (fraction, code) progress calls into a per-stage, measured progress report."""

    def __init__(self, plan: list[str], estimates: dict[str, float] | None = None, models: dict | None = None):
        self.plan = list(plan)
        self.estimates = dict(estimates or {})
        self.models = dict(models or {})
        self.started = time.monotonic()
        self.stages: dict[str, dict] = {k: {"status": "pending"} for k in self.plan}
        self.current: str | None = None
        self.current_since = self.started
        self.sub: float | None = None
        self.detail: str | None = None
        self.minutes_ready = False

    def update(self, code: str) -> None:
        head, _, detail = (code or "").partition(":")
        if head in ("minutes_done",):
            self.minutes_ready = True
        stage = CODE_STAGE.get(head)
        if head == "done":
            self._finish_current()
            self.current = None
            return
        if stage is None:
            return
        if stage not in self.stages:  # a stage the plan did not foresee (e.g. a model load)
            idx = self.plan.index(self.current) + 1 if self.current in self.plan else len(self.plan)
            self.plan.insert(idx, stage)
            self.stages[stage] = {"status": "pending"}
        if stage != self.current:
            self._finish_current()
            self.current = stage
            self.current_since = time.monotonic()
            self.stages[stage]["status"] = "running"
            self.sub = None
        self.detail = detail or None
        self.sub = _fraction(detail)

    def _finish_current(self) -> None:
        if self.current and self.stages.get(self.current, {}).get("status") == "running":
            self.stages[self.current] = {"status": "done", "seconds": round(time.monotonic() - self.current_since, 1)}
            # stages the job skipped (e.g. no model load because it was already loaded)
        if self.current in self.plan:
            for k in self.plan[: self.plan.index(self.current)]:
                if self.stages[k]["status"] == "pending":
                    self.stages[k] = {"status": "skipped"}

    def report(self, failed: bool = False) -> dict:
        now = time.monotonic()
        stages = []
        for k in self.plan:
            st = dict(self.stages[k], key=k)
            if k == self.current and st["status"] == "running":
                st["elapsed"] = round(now - self.current_since, 1)
                if self.sub is not None:
                    st["fraction"] = round(self.sub, 3)
                if self.detail:
                    st["detail"] = self.detail
            if k in self.estimates:
                st["estimate"] = self.estimates[k]
            stages.append(st)
        out = {
            "plan": self.plan,
            "stages": stages,
            "current": self.current,
            "elapsed_s": round(now - self.started, 1),
            "minutes_ready": self.minutes_ready,
            "models": self.models,
            "percent": None,
            "eta_s": None,
        }
        remaining = [k for k in self.plan if self.stages[k]["status"] in ("pending", "running")]
        if self.estimates and not failed and all(k in self.estimates for k in remaining):
            total = sum(self.estimates.get(k, 0) for k in self.plan if self.stages[k]["status"] != "skipped") or 1e-6
            done = sum(self.estimates.get(k, 0) for k in self.plan if self.stages[k]["status"] == "done")
            eta = 0.0
            for k in remaining:
                est = self.estimates[k]
                if k == self.current:
                    frac = self.sub if self.sub is not None else min(0.95, (now - self.current_since) / max(est, 1e-6))
                    done += est * frac
                    eta += max(0.0, est * (1 - frac))
                else:
                    eta += est
            out["percent"] = round(min(0.99, done / total), 3)
            out["eta_s"] = round(eta, 0)
        return out


def _fraction(detail: str) -> float | None:
    if "/" in (detail or ""):
        a, _, b = detail.partition("/")
        try:
            a_f, b_f = float(a), float(b)
            return max(0.0, min(1.0, a_f / b_f)) if b_f > 0 else None
        except ValueError:
            return None
    return None


class JobCancelled(BaseException):
    """Raised at the next progress report of a job the user stopped. Not an ``Exception``, so
    that the "keep going with a fallback" handlers of the pipeline do not swallow it."""


FINAL = ("done", "error", "cancelled")
JOB_KINDS = ("process", "transcribe", "minutes", "brief", "demo", "download_model", "import_library")


@dataclass
class _Live:
    version: int
    data: dict


class JobRunner:
    def __init__(self, storage: Storage, pipeline_factory: Callable[[], Pipeline]):
        self.storage = storage
        self.pipeline_factory = pipeline_factory
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._live: dict[str, _Live] = {}
        self._cond = threading.Condition()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._cancel: set[str] = set()
        self._running: str | None = None
        self._submitting = threading.Lock()

    # ----------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        n = self.storage.mark_interrupted_jobs()
        if n:
            log.warning("%d unfinished job(s) from a previous run marked as interrupted", n)
        repaired = self.storage.settle_interrupted()
        if repaired:
            log.warning("%d meeting(s) left in processing by a previous run can be continued", len(repaired))
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="katib-jobs", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._queue.put("")
        if self._thread:
            self._thread.join(timeout=5)

    # -------------------------------------------------------------- public
    def submit(self, kind: str, meeting_id: str | None, params: dict | None = None) -> Job:
        if kind not in JOB_KINDS:
            raise ValueError(f"unknown job kind {kind!r}")
        with self._submitting:  # two quick clicks arrive together: look and create in one step
            return self._submit(kind, meeting_id, params)

    def _submit(self, kind: str, meeting_id: str | None, params: dict | None) -> Job:
        active = [j for j in self.storage.list_jobs(meeting_id, active_only=True)] if meeting_id else []
        if kind == "download_model":
            active = [j for j in self.storage.list_jobs(None, active_only=True) if j.kind == kind and j.params.get("model") == (params or {}).get("model")]
        if kind == "import_library":
            active = [j for j in self.storage.list_jobs(None, active_only=True) if j.kind == kind]
        if active:
            return active[0]  # one job per meeting (or per model download, or one import) at a time
        job = self.storage.create_job(kind, meeting_id, params or {})
        self._publish(job.id)
        self._queue.put(job.id)
        return job

    def rewrites(self, meeting_id: str) -> bool:
        """A job is about to replace the transcript or the minutes. Recording the audio summary
        only reads them, so corrections stay possible meanwhile."""
        job = self.active_for(meeting_id)
        return job is not None and job.kind != "brief" and job.stage != "tts"

    def active_for(self, meeting_id: str) -> Job | None:
        jobs = self.storage.list_jobs(meeting_id, active_only=True)
        return jobs[0] if jobs else None

    def cancel(self, job_id: str) -> dict:
        """Stop a job: at once when it is waiting, at its next progress step when it runs
        (the step in progress — one answer of the model at most — has to end first)."""
        job = self.storage.get_job(job_id)
        if job.status in FINAL:
            return self.snapshot(job_id)
        with self._cond:
            self._cancel.add(job_id)
            waiting = self._running != job_id
        if waiting:
            self._mark_cancelled(job)
        else:
            self.storage.update_job(job_id, message="cancelling", stage="cancelling")
            self._publish(job_id)
        return self.snapshot(job_id)

    def _mark_cancelled(self, job: Job, detail: dict | None = None) -> None:
        fields: dict[str, Any] = {"status": "cancelled", "message": "cancelled", "stage": "cancelled"}
        if detail is not None:
            fields["detail"] = detail
        self.storage.update_job(job.id, **fields)
        meeting_id = self.storage.get_job(job.id).meeting_id
        if meeting_id and self.storage.exists(meeting_id):
            self.storage.settle_status(meeting_id)
        self._publish(job.id)

    def snapshot(self, job_id: str) -> dict:
        with self._cond:
            live = self._live.get(job_id)
        if live:
            return dict(live.data, version=live.version)
        job = self.storage.get_job(job_id)
        return dict(job.to_dict(), version=0)

    def wait_for_change(self, job_id: str, version: int, timeout: float = 10.0) -> dict:
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                live = self._live.get(job_id)
                if live and live.version != version:
                    return dict(live.data, version=live.version)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return dict(live.data, version=live.version) if live else self.snapshot(job_id)
                self._cond.wait(remaining)

    def run_sync(self, job_id: str) -> None:
        """Run one queued job in the calling thread (used by tests and the CLI)."""
        self._execute(job_id)

    # ------------------------------------------------------------ internals
    def _publish(self, job_id: str) -> None:
        job = self.storage.get_job(job_id)
        with self._cond:
            prev = self._live.get(job_id)
            self._live[job_id] = _Live((prev.version + 1) if prev else 1, job.to_dict())
            finished = [k for k, v in self._live.items() if v.data.get("status") in FINAL]
            for old in finished[:-50]:
                del self._live[old]
            self._cond.notify_all()

    def _progress(self, job_id: str, tracker: ProgressTracker | None = None) -> Callable[[float, str], None]:
        last = {"t": 0.0, "p": -1.0, "stage": None}

        def report(frac: float, message: str) -> None:
            if job_id in self._cancel:
                raise JobCancelled(job_id)
            now = time.monotonic()
            if tracker is not None:
                tracker.update(message)
            stage = (message or "").split(":")[0]
            if now - last["t"] < 0.25 and abs(frac - last["p"]) < 0.05 and frac < 1.0 and stage == last["stage"]:
                return
            last.update(t=now, p=frac, stage=stage)
            # message = the progress code; the API and the CLI turn it into text in the reader's language
            fields: dict[str, Any] = {"progress": round(min(1.0, max(0.0, frac)), 3), "message": message, "stage": stage}
            if tracker is not None:
                fields["detail"] = tracker.report()
            self.storage.update_job(job_id, **fields)
            self._publish(job_id)

        return report

    def _tracker(self, job: Job) -> ProgressTracker:
        try:
            pipe = self.pipeline_factory()
        except Exception:  # noqa: BLE001
            return ProgressTracker(plan_for(job.kind, job.params, None, job.meeting_id))
        plan = plan_for(job.kind, job.params, pipe, job.meeting_id)
        models: dict[str, Any] = {}
        estimates: dict[str, float] = {}
        try:
            from . import asr, tts

            s = pipe.settings
            models["whisper"] = "loaded" if asr.MODELS.is_loaded(s) else ("ram" if asr.MODELS.is_parked(s) else "disk")
            models["tts"] = "loaded" if tts.engine_loaded(s) else "disk"
            if pipe.client is not None:
                models["llm"] = "loaded" if pipe.client.loaded() else "disk"
            meta = pipe.storage.load_meta(job.meeting_id) if job.meeting_id else {}
            audio_s = float(meta.get("duration_s") or 0)
            if audio_s:
                cold = {"whisper": models.get("whisper") != "loaded", "llm": models.get("llm") == "disk"}
                device = (meta.get("models") or {}).get("asr_device")
                estimates = perf.estimate_stages(s.paths.data_dir, audio_s, device=device, cold=cold)
        except Exception as exc:  # noqa: BLE001 - progress details must never fail a job
            log.debug("progress estimates unavailable: %s", exc)
        return ProgressTracker(plan, estimates, models)

    def _loop(self) -> None:
        while not self._stop.is_set():
            job_id = self._queue.get()
            if not job_id:
                continue
            try:
                self._execute(job_id)
            except Exception:  # noqa: BLE001 - one bad job must not stop the worker for all the next ones
                log.exception("job %s could not be run", job_id)

    def _execute(self, job_id: str) -> None:
        job = self.storage.get_job(job_id)
        with self._cond:
            if job_id in self._cancel or job.status in FINAL:
                self._cancel.discard(job_id)
                return
            self._running = job_id
        tracker = self._tracker(job)
        self.storage.update_job(job_id, status="running", stage="start", message="start", detail=tracker.report())
        self._publish(job_id)
        progress = self._progress(job_id, tracker)
        try:
            result = self._dispatch(job, progress)
            tracker.update("done")
            self.storage.update_job(job_id, status="done", progress=1.0, message="done", stage="done", result=result or {}, detail=tracker.report())
        except JobCancelled:
            log.info("job %s (%s) stopped by the user", job_id, job.kind)
            self._mark_cancelled(job, tracker.report(failed=True))
        except Exception as exc:  # noqa: BLE001 - report every failure to the UI
            log.error("job %s (%s) failed: %s\n%s", job_id, job.kind, exc, traceback.format_exc())
            if tracker.current:
                tracker.stages[tracker.current]["status"] = "error"
            self.storage.update_job(job_id, status="error", error=_friendly(exc), message="error", detail=tracker.report(failed=True))
            if job.meeting_id and self.storage.exists(job.meeting_id):
                self.storage.update_meta(job.meeting_id, last_error=_friendly(exc))
        finally:
            with self._cond:
                self._running = None
                self._cancel.discard(job_id)
        self._publish(job_id)

    def _dispatch(self, job: Job, progress: Callable[[float, str], None]) -> dict[str, Any]:
        pipe = self.pipeline_factory()
        p = job.params
        mid = job.meeting_id
        if job.kind == "process":
            return pipe.process(
                mid,
                progress,
                minutes=p.get("minutes", True),
                brief=p.get("brief", True),
                diarize_voices=p.get("diarize"),
                output_language=p.get("output_language"),
                redo=p.get("redo"),
            )
        if job.kind == "transcribe":
            tr = pipe.transcribe(mid, progress, diarize_voices=p.get("diarize"))
            return {"segments": len(tr["segments"]), "language": tr.get("language")}
        if job.kind == "minutes":
            from .pipeline import Stage

            with_brief = bool(p.get("brief"))
            m = pipe.minutes(mid, Stage(progress, 0.0, 0.85 if with_brief else 1.0), output_language=p.get("output_language"))
            out = {"decisions": len(m["decisions"]), "actions": len(m["action_items"]), "questions": len(m["open_questions"]), "method": m["method"]}
            if with_brief:
                out["brief"] = pipe.brief(mid, Stage(progress, 0.85, 1.0), speak=p.get("speak", True))
            return out
        if job.kind == "brief":
            return pipe.brief(mid, progress, speak=p.get("speak", True))
        if job.kind == "download_model":
            if p.get("model") == "voice":
                from .diarize import download_voice_model

                return download_voice_model(pipe.settings.paths.models_dir, progress)
            from . import whisper_models

            return whisper_models.download(pipe.settings, str(p.get("model")), progress)
        if job.kind == "import_library":
            from . import library_import

            report = library_import.apply(self.storage, str(p.get("path")), progress)
            return {k: report[k] for k in ("copied", "skipped_duplicates", "failed", "report")}
        if job.kind == "demo":
            from .demo import run_demo

            new_id = run_demo(pipe, progress, fast=p.get("fast", True), output_language=p.get("output_language"))
            self.storage.update_job(job.id, meeting_id=new_id)
            return {"meeting_id": new_id}
        raise ValueError(job.kind)


def _friendly(exc: Exception) -> str:
    """Stored form of a job error: a catalog key when Katib raised it, shown in the reader's language."""
    return code_of(exc)
