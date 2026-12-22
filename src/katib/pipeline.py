"""Orchestration of the capture loop and the memory loop.

Capture: import audio -> transcribe (+ optional voice grouping) -> notes (extraction +
grounding) -> minutes -> brief text -> brief audio. Every stage saves its artifact
before the next one starts, so a failure later never loses earlier work. GPU stages
run one at a time; whether Whisper and the LLM stay loaded between stages is decided
from the free VRAM (``resources``). Every stage is timed (``perf``): the measured
seconds go to ``meta.json`` (``timings``) and to the history used for time estimates.

Progress messages are codes (``stage`` or ``stage:detail``), translated by the UI and
the CLI: audio_prep, model_load, transcription, language, redecode, diarization,
extraction, grounding, writing, brief_text, tts, done.

Memory: grounded answers with cited segments.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import asr, audio, extraction, glossary, perf, resources, summarize, tts, whisper_models
from . import language as langmod
from .config import Settings, get_settings
from .diarize import diarize, resolve_method, voice_model_path
from .i18n import LocalizedError, code_of, encode
from .llm import OllamaClient
from .render import render_minutes_markdown
from .retrieval import Answer, answer_question, question_language
from .schema import validation_errors
from .storage import Storage, get_storage
from .util import log, now_iso

ProgressFn = Callable[[float, str], None]


BRIEF_VERSION = 2  # 2: composed by code from the minutes (1: written by the model, could invent)
# first letter of an item id -> list of the minutes that holds it
ITEM_LISTS = {"D": "decisions", "A": "action_items", "Q": "open_questions", "K": "key_points"}


class PipelineError(LocalizedError):
    pass


@dataclass
class Stage:
    """Maps a sub-step's 0..1 progress into a slice of the overall job progress."""

    report: ProgressFn
    start: float
    end: float

    def __call__(self, frac: float, message: str) -> None:
        self.report(self.start + (self.end - self.start) * max(0.0, min(1.0, frac)), message)


class Pipeline:
    def __init__(self, storage: Storage | None = None, settings: Settings | None = None, client: OllamaClient | None = None):
        self.settings = settings or get_settings()
        self.storage = storage or get_storage()
        self._client = client
        self.clock: perf.StageClock | None = None  # set by process() to time every stage

    def _clock(self) -> perf.StageClock:
        return self.clock if self.clock is not None else perf.StageClock()

    @property
    def client(self) -> OllamaClient | None:
        if not self.settings.llm.enabled:
            return None
        if self._client is None:
            self._client = OllamaClient(self.settings.llm)
        return self._client

    def asr_settings(self, meta: dict) -> Settings:
        """Settings with the Whisper model this meeting asked for (when it is installed)."""
        wanted = meta.get("asr_model")
        if wanted and wanted != self.settings.asr.model and whisper_models.usable(self.settings, wanted):
            return self.settings.with_overrides(asr={"model": wanted})
        return self.settings

    # ------------------------------------------------------------- import
    def create_from_audio(self, src: str | Path, *, title: str, **meta_fields) -> str:
        src = Path(src)
        if src.suffix.lower() not in audio.SUPPORTED_EXTENSIONS:
            raise PipelineError("err.unsupported_format", ext=src.suffix or "?")
        mid = self.storage.create_meeting(title, source=meta_fields.pop("source", None) or src.name, **meta_fields)
        try:
            self.import_audio(mid, src)
        except Exception:
            # nothing was imported: an empty meeting in the library would only be confusing
            self.storage.discard_new(mid)
            raise
        return mid

    def import_audio(self, meeting_id: str, src: str | Path) -> Path:
        import time

        dst = self.storage.artifact(meeting_id, "audio.wav")
        t0 = time.perf_counter()
        if Path(src).resolve() != dst.resolve():
            audio.convert_to_wav16k(src, dst)
        seconds = round(time.perf_counter() - t0, 3)
        self.storage.update_meta(
            meeting_id, duration_s=round(audio.duration_of(dst), 3), files={"audio": "audio.wav"}, audio_prep_s=seconds
        )
        return dst

    def create_from_transcript(self, transcript: dict, *, title: str, **meta_fields) -> str:
        errors = validation_errors("transcript", transcript)
        if errors:
            raise PipelineError("err.invalid_transcript", error="; ".join(errors[:3]))
        mid = self.storage.create_meeting(title, source="transcript", **meta_fields)
        tr = dict(transcript)
        tr["meeting_id"] = mid
        tr.setdefault("schema_version", 2)
        tr["segments"] = [dict(s) for s in tr["segments"]]
        for seg in tr["segments"]:
            if not seg.get("lang"):
                seg["lang"], mix = langmod.detect(seg.get("text") or "", None)
                if mix:
                    seg["mix"] = mix
        dominant, shares = langmod.dominant(tr["segments"])
        if shares:
            tr["language"], tr["languages"] = dominant, shares
        participants = sorted({s["speaker"] for s in tr["segments"] if s.get("speaker")})
        self.storage.save_transcript(mid, tr)
        self.storage.update_meta(
            mid,
            duration_s=tr.get("duration_s") or (tr["segments"][-1]["t_end"] if tr["segments"] else 0),
            participants=[{"id": None, "name": p} for p in participants],
            status="transcribed",
        )
        return mid

    # ------------------------------------------------------------- voices
    def voice_method(self) -> str:
        """neural | mfcc | none (voice model not installed)."""
        return resolve_method(self.settings.diarize.method, self.settings.paths.models_dir)

    def wants_voices(self, meeting_id: str, asked: bool | None = None, *, force: bool = False) -> bool:
        """Should the voices of an already transcribed meeting be separated now? Yes when it
        was asked for, or when it is the default and was never done (the voice model was
        installed after the meeting was processed)."""
        wanted = self.settings.diarize.enabled if asked is None else asked
        if not (force or wanted) or not self.storage.artifact(meeting_id, "audio.wav").exists():
            return False
        if self.voice_method() == "none":
            return force
        transcript = self.storage.load_transcript(meeting_id) or {}
        segments = transcript.get("segments") or []
        return bool(segments) and (force or not any(s.get("speaker") for s in segments))

    def _separate(self, samples, segments: list[dict], old: list[dict] | None) -> tuple[list[dict], list[dict], dict]:
        """(labelled segments, participants, diarization record). Names given by hand to the
        voices of the previous version are kept on the voices that match them."""
        dcfg = self.settings.diarize
        method = self.voice_method()
        threshold = dcfg.neural_threshold if method == "neural" else dcfg.threshold
        segs, participants = diarize(
            samples, segments, threshold, dcfg.max_speakers, method=method, model_path=voice_model_path(self.settings.paths.models_dir)
        )
        names = carry_names(old or [], segs)
        for seg in segs:
            seg["speaker"] = names.get(seg.get("speaker"), seg.get("speaker"))
        for p in participants:
            p["name"] = names.get(p["name"], p["name"])
        name = "wespeaker-resnet34-agglomerative" if method == "neural" else "mfcc-agglomerative"
        return segs, participants, {"method": name, "approximate": True, "speakers": len(participants), "threshold": threshold}

    def separate_voices(self, meeting_id: str, progress: ProgressFn | None = None) -> dict:
        """Voices of an existing transcript, without transcribing again."""
        progress = progress or (lambda p, m: None)
        if self.voice_method() == "none":
            raise PipelineError("err.voice_model_missing")
        wav = self.storage.artifact(meeting_id, "audio.wav")
        if not wav.exists():
            raise PipelineError("err.no_audio")
        transcript = self.storage.load_transcript(meeting_id)
        if not transcript or not transcript.get("segments"):
            raise PipelineError("err.no_transcript")
        with self._clock().stage("diarization"):
            progress(0.0, "diarization")
            segs, participants, record = self._separate(audio.load_wav(wav), transcript["segments"], transcript["segments"])
        transcript.update(segments=segs, diarization=record)
        transcript["warnings"] = [w for w in transcript.get("warnings") or [] if w != "info.voice_model_missing"]
        self.storage.save_transcript(meeting_id, transcript)
        meta = self.storage.load_meta(meeting_id)
        self.storage.update_meta(meeting_id, participants=participants, warnings=[w for w in meta["warnings"] if w != "info.voice_model_missing"])
        progress(1.0, "diarization")
        return transcript

    # --------------------------------------------------------- transcribe
    def transcribe(self, meeting_id: str, progress: ProgressFn | None = None, *, diarize_voices: bool | None = None) -> dict:
        progress = progress or (lambda p, m: None)
        clock = self._clock()
        meta = self.storage.load_meta(meeting_id)
        wav = self.storage.artifact(meeting_id, "audio.wav")
        if not wav.exists():
            raise PipelineError("err.no_audio")
        self.storage.update_meta(meeting_id, status="transcribing")
        asr_settings = self.asr_settings(meta)
        decisions: dict[str, str] = {}
        if self.client is not None:
            asr_gpu = self.settings.asr.device != "cpu" and asr.MODELS.device_of(asr_settings) != "cpu"
            dec = resources.unload_llm_before_asr(self.settings, asr_gpu, asr.MODELS.is_loaded(asr_settings))
            decisions["llm_before_asr"] = ("unloaded: " if dec.act else "kept: ") + dec.reason
            if dec.act:
                self.client.unload()  # free VRAM for Whisper
        transcript: dict | None = None
        try:
            with clock.stage("audio_prep"):
                progress(0.0, "audio_prep")
                samples = audio.load_wav(wav)
            vram_before = resources.gpu_memory(0)
            entries = glossary.merged(self.settings.paths.data_dir, meta.get("glossary"))
            with clock.stage("transcription"):
                transcript = asr.transcribe(
                    samples,
                    settings=asr_settings,
                    language=meta.get("language") or self.settings.app.language,
                    glossary=glossary.whisper_prompt(entries),
                    progress=Stage(progress, 0.0, 0.9),
                    meeting_id=meeting_id,
                    started_at=meta.get("started_at"),
                )
            t = transcript.get("timings") or {}
            if t.get("model_cold") and t.get("model_load_s"):
                # the model load is reported as its own stage, not as transcription
                clock.seconds["transcription"] = round(clock.seconds["transcription"] - t["model_load_s"], 3)
                clock.add("model_load", t["model_load_s"])
                vram_after = resources.gpu_memory(0)
                if transcript["device"] == "cuda" and vram_before and vram_after:
                    resources.remember(self.settings.paths.data_dir, "asr", vram_after.used_mb - vram_before.used_mb)
            clock.mark_cold("whisper", bool(t.get("model_cold")))
            apply_name_corrections(transcript, entries)
            participants: list[dict] = []
            use_diar = self.settings.diarize.enabled if diarize_voices is None else diarize_voices
            if use_diar and transcript["segments"]:
                if self.voice_method() == "none":
                    # no voice model installed: say so rather than guess with the weak method
                    transcript["diarization"] = {"method": "none", "approximate": True, "speakers": 0, "reason": "voice_model_missing"}
                    transcript.setdefault("warnings", []).append("info.voice_model_missing")
                else:
                    with clock.stage("diarization"):
                        progress(0.92, "diarization")
                        before = (self.storage.load_transcript(meeting_id) or {}).get("segments")
                        transcript["segments"], participants, transcript["diarization"] = self._separate(samples, transcript["segments"], before)
            self.storage.save_transcript(meeting_id, transcript)
        except Exception:
            self.storage.update_meta(meeting_id, status="error")
            if self.settings.asr.device != "cpu":
                asr.release_models()  # a failed decode may leave a half-used model on the GPU
            raise
        llm_loaded = bool(self.client.loaded()) if self.client is not None else False
        dec = resources.release_asr_after(self.settings, transcript["device"], llm_loaded)
        decisions["asr_after"] = ("released: " if dec.act else "kept: ") + dec.reason
        if dec.act:
            asr.park_models()  # give the VRAM back to the LLM; the weights stay in RAM
        models = dict(meta.get("models") or {})
        models.update(asr=transcript["model"], asr_device=transcript["device"], asr_compute_type=transcript.get("compute_type"))
        warnings = list(dict.fromkeys(transcript.get("warnings", [])))  # those of an earlier run no longer apply
        self.storage.update_meta(
            meeting_id,
            status="transcribed",
            participants=participants,
            models=models,
            warnings=warnings,
            duration_s=transcript["duration_s"],
            spoken_languages=transcript.get("languages"),
            memory_policy=decisions,
        )
        progress(1.0, "transcription_done")
        return transcript

    # ------------------------------------------------------------ minutes
    def minutes(self, meeting_id: str, progress: ProgressFn | None = None, *, output_language: str | None = None) -> dict:
        progress = progress or (lambda p, m: None)
        meta = self.storage.load_meta(meeting_id)
        transcript = self.storage.load_transcript(meeting_id)
        if not transcript:
            raise PipelineError("err.no_transcript")
        if not transcript.get("segments"):
            raise PipelineError("err.no_speech")
        if output_language:
            meta = self.storage.update_meta(meeting_id, output_language=output_language)
        self.storage.update_meta(meeting_id, status="processing")
        clock = self._clock()
        try:
            if self.client is not None:
                self.client.take_calls()
            notes = extraction.build_notes(transcript, meta, self.settings, self.client, Stage(progress, 0.0, 0.75), clock=clock)
            self._account_llm(clock, "extraction")
            self.storage.save_notes(meeting_id, notes)
            with clock.stage("writing"):
                progress(0.8, "writing")
                minutes = summarize.build_minutes(notes, transcript, meta, self.settings, self.client)
                self.storage.save_minutes(meeting_id, minutes, render_minutes_markdown(minutes))
            self._account_llm(clock, "writing")
        except Exception:
            self.storage.update_meta(meeting_id, status="error")
            raise
        models = dict(meta.get("models") or {})
        models["llm"] = notes.get("model") or "rules"
        self.storage.update_meta(meeting_id, status="ready", models=models, minutes_method=minutes["method"], last_error=None)
        progress(1.0, "minutes_done")
        return minutes

    def _account_llm(self, clock: perf.StageClock, stage: str) -> None:
        """Move the LLM's model-load time out of ``stage`` into ``model_load`` and keep the
        per-request measurements (tokens, seconds) for meta.timings."""
        if self.client is None:
            return
        calls = self.client.take_calls()
        load = round(sum(c.get("load_s") or 0 for c in calls), 3)
        if load > 0.5:  # Ollama reports ~0.01 s when the model was already loaded
            clock.mark_cold("llm", True)
            clock.add("model_load", load)
            if stage in clock.seconds:
                clock.seconds[stage] = round(max(0.0, clock.seconds[stage] - load), 3)
        elif calls:
            clock.cold.setdefault("llm", False)
        self._llm_calls = getattr(self, "_llm_calls", []) + [dict(c, stage=stage) for c in calls]

    # -------------------------------------------------------------- brief
    def brief(self, meeting_id: str, progress: ProgressFn | None = None, *, speak: bool = True, text: str | None = None) -> dict:
        progress = progress or (lambda p, m: None)
        warnings: list[str] = []
        clock = self._clock()
        progress(0.1, "brief_text")
        with self.storage.edits:
            minutes = self.storage.load_minutes(meeting_id)
            if not minutes:
                raise PipelineError("err.minutes_first")
            if text is None:
                text = summarize.build_brief_text(minutes)
            self.storage.save_brief_text(meeting_id, text)
        audio_file = None
        self.storage.update_meta(meeting_id, brief_audio_stale=True)  # until the audio below is written
        if speak and self.settings.tts.enabled:
            with clock.stage("tts"):
                progress(0.5, "tts")
                clock.mark_cold("tts", not tts.engine_loaded(self.settings))
                try:
                    self.storage.keep_original(meeting_id, "brief.wav")
                    tts.synthesize(text, minutes.get("output_language") or "fr", self.storage.artifact(meeting_id, "brief.wav"), self.settings)
                    audio_file = "brief.wav"
                except tts.TTSUnavailable as exc:
                    warnings.append(encode("warn.no_audio_brief", error=code_of(exc)))
                    self.storage.artifact(meeting_id, "brief.wav").unlink(missing_ok=True)
        with self.storage.edits:
            meta = self.storage.load_meta(meeting_id)
            models = dict(meta.get("models") or {})
            if audio_file:
                models["tts"] = "kokoro-82m"
            # the minutes can be corrected while the voice is being recorded
            changed = (self.storage.load_brief_text(meeting_id) or "").strip() != text.strip()
            stale = (audio_file is None or changed) and self.storage.artifact(meeting_id, "brief.wav").exists()
            self.storage.update_meta(
                meeting_id, brief_warnings=warnings, models=models, brief_generated_at=now_iso(), brief_version=BRIEF_VERSION, brief_audio_stale=stale
            )
        progress(1.0, "brief_done")
        return {"text": text, "audio": audio_file, "warnings": warnings}

    # ------------------------------------------------------------ process
    def process(self, meeting_id: str, progress: ProgressFn | None = None, *, minutes: bool = True, brief: bool = True, diarize_voices: bool | None = None, output_language: str | None = None, speak: bool = True, redo: str | None = None) -> dict:
        """Run every missing stage and store the measured time of each one in meta.timings.

        ``redo``: "transcript" starts again from the recording, "voices" separates the voices
        again; by default an existing transcript is kept. Existing texts are copied to
        ``versions/`` first."""
        progress = progress or (lambda p, m: None)
        result: dict = {"meeting_id": meeting_id}
        self.clock = clock = perf.StageClock()
        self._llm_calls = []
        meta = self.storage.load_meta(meeting_id)
        transcript = self.storage.load_transcript(meeting_id)
        if meta.get("audio_prep_s") and not transcript:
            clock.add("audio_prep", float(meta["audio_prep_s"]))  # conversion done at import
        if transcript and (redo or minutes):
            self.storage.save_version(meeting_id, "reprocess")
        try:
            if not transcript or redo == "transcript":
                transcript = self.transcribe(meeting_id, Stage(progress, 0.0, 0.5 if minutes else 1.0), diarize_voices=diarize_voices)
            elif self.wants_voices(meeting_id, diarize_voices, force=redo == "voices"):
                transcript = self.separate_voices(meeting_id, Stage(progress, 0.0, 0.5 if minutes else 1.0))
            if minutes:
                self.minutes(meeting_id, Stage(progress, 0.5, 0.85 if brief else 1.0), output_language=output_language)
                if brief:
                    result["brief"] = self.brief(meeting_id, Stage(progress, 0.85, 1.0), speak=speak)
        finally:
            self.clock = None
            self._save_timings(meeting_id, clock, transcript)
        progress(1.0, "done")
        return result

    def _save_timings(self, meeting_id: str, clock: perf.StageClock, transcript: dict | None) -> None:
        meta = self.storage.load_meta(meeting_id)
        mem = resources.gpu_memory(5)
        extra = {
            "device": (transcript or {}).get("device") or (meta.get("models") or {}).get("asr_device"),
            "compute_type": (transcript or {}).get("compute_type"),
            "asr_model": (transcript or {}).get("model"),
            "asr_detail_s": (transcript or {}).get("timings"),
            "llm_model": self.settings.llm.model if self.client is not None else None,
            "llm_calls": getattr(self, "_llm_calls", []),
            "gpu": {"name": mem.name, "total_mb": mem.total_mb} if mem else None,
            "memory_policy": meta.get("memory_policy"),
            "complete": meta.get("status") in ("ready", "reviewed"),
        }
        timings = clock.to_dict(meta.get("duration_s"), extra)
        self.storage.update_meta(meeting_id, timings=timings)
        if timings["complete"]:
            perf.record(self.settings.paths.data_dir, timings)

    # ---------------------------------------------------------------- ask
    def ask(self, meeting_id: str, question: str, *, lang: str | None = None, speak: bool = False) -> Answer:
        transcript = self.storage.load_transcript(meeting_id)
        if not transcript:
            raise PipelineError("err.no_transcript")
        meta = self.storage.load_meta(meeting_id)
        lang = lang or question_language(question, meta.get("output_language") or self.settings.app.output_language)
        ans = answer_question(question, transcript, self.settings, self.client, lang, minutes=self.storage.load_minutes(meeting_id))
        if speak and ans.found:
            try:
                tts.synthesize(ans.answer, lang, self.storage.artifact(meeting_id, "answer.wav"), self.settings)
            except tts.TTSUnavailable as exc:
                ans.warnings.append(code_of(exc))
        return ans

    # -------------------------------------------------------------- edits
    def update_item(self, meeting_id: str, item_id: str, changes: dict) -> dict:
        """Manual correction of a decision, action or question (owner, due, text, status)."""
        minutes = self.storage.load_minutes(meeting_id)
        if not minutes:
            raise PipelineError("err.no_minutes")
        key = ITEM_LISTS.get(item_id[:1])
        if not key:
            raise PipelineError("err.unknown_item_id", id=item_id)
        item = next((x for x in minutes.get(key) or [] if x["id"] == item_id), None)
        if item is None:
            raise PipelineError("err.item_not_found", id=item_id)
        allowed = {"text", "owner", "due", "status", "recipient", "confidence"}
        unknown = set(changes) - allowed
        if unknown:
            raise PipelineError("err.fields_not_editable", fields=", ".join(sorted(unknown)))
        if "due" in changes and changes["due"] not in (None, "") and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(changes["due"])):
            raise PipelineError("err.due_format")
        if "text" in changes and not str(changes["text"] or "").strip():
            raise PipelineError("err.empty_text")
        for k, v in changes.items():
            v = v.strip() if isinstance(v, str) else v
            item[k] = (v or None) if k in ("owner", "due", "recipient") else v
        if "owner" in changes and item.get("owner_basis") is not None:
            item["owner_basis"] = "manual" if item.get("owner") else "none"
        if "due" in changes:
            item["due_text"] = None
        item["flags"] = list(dict.fromkeys((item.get("flags") or []) + ["edited_by_user"]))
        item["source"] = item.get("source") or "manual"
        minutes["edited"] = True
        errors = validation_errors("minutes", minutes)
        if errors:
            raise PipelineError("err.invalid_edit", error="; ".join(errors[:3]))
        self._save_edit(meeting_id, minutes)
        return item

    def _save_edit(self, meeting_id: str, minutes: dict) -> None:
        """Save corrected minutes and the text read aloud that follows from them; the audio
        already recorded is flagged as out of date."""
        self.storage.save_minutes(meeting_id, minutes, render_minutes_markdown(minutes))
        self.refresh_brief_text(meeting_id)

    def refresh_brief_text(self, meeting_id: str) -> None:
        minutes = self.storage.load_minutes(meeting_id)
        if not minutes or minutes.get("legacy") or self.storage.load_brief_text(meeting_id) is None:
            return
        text = summarize.build_brief_text(minutes)
        if text.strip() == (self.storage.load_brief_text(meeting_id) or "").strip():
            return
        self.storage.save_brief_text(meeting_id, text)
        self.storage.update_meta(meeting_id, brief_version=BRIEF_VERSION, brief_audio_stale=self.storage.artifact(meeting_id, "brief.wav").exists())

    def remove_item(self, meeting_id: str, item_id: str) -> dict:
        """Reviewer rejects an item (false positive). It is kept in meta.json for traceability."""
        minutes = self.storage.load_minutes(meeting_id)
        if not minutes:
            raise PipelineError("err.no_minutes")
        key = ITEM_LISTS.get(item_id[:1])
        item = next((x for x in minutes.get(key or "") or [] if x["id"] == item_id), None)
        if item is None:
            raise PipelineError("err.item_not_found", id=item_id)
        minutes[key] = [x for x in minutes[key] if x["id"] != item_id]
        minutes["edited"] = True
        self._save_edit(meeting_id, minutes)
        meta = self.storage.load_meta(meeting_id)
        removed = list(meta.get("removed_items") or []) + [dict(item, removed_at=now_iso())]
        self.storage.update_meta(meeting_id, removed_items=removed)
        return item

    def restore_item(self, meeting_id: str, item_id: str) -> dict:
        """Undo ``remove_item``."""
        meta = self.storage.load_meta(meeting_id)
        minutes = self.storage.load_minutes(meeting_id)
        removed = list(meta.get("removed_items") or [])
        pos = next((i for i in range(len(removed) - 1, -1, -1) if removed[i].get("id") == item_id), None)
        key = ITEM_LISTS.get(item_id[:1])
        if not minutes or pos is None or key is None:
            raise PipelineError("err.item_not_found", id=item_id)
        item = {k: v for k, v in removed.pop(pos).items() if k != "removed_at"}
        if any(x["id"] == item_id for x in minutes.get(key) or []):
            raise PipelineError("err.item_not_found", id=item_id)
        minutes[key] = sorted((minutes.get(key) or []) + [item], key=lambda x: (x["evidence"].get("t_start") or 0, x["id"]))
        self._save_edit(meeting_id, minutes)
        self.storage.update_meta(meeting_id, removed_items=removed)
        return item

    def set_reviewed(self, meeting_id: str, reviewed: bool = True) -> dict:
        minutes = self.storage.load_minutes(meeting_id)
        if not minutes:
            raise PipelineError("err.no_minutes")
        minutes["status"] = "reviewed" if reviewed else "draft"
        self.storage.save_minutes(meeting_id, minutes, render_minutes_markdown(minutes))
        return minutes

    def drop_raw_audio(self, meeting_id: str) -> None:
        """Delete the raw recording once the transcript is approved (privacy option)."""
        path = self.storage.artifact(meeting_id, "audio.wav")
        path.unlink(missing_ok=True)
        self.storage.update_meta(meeting_id, files={}, audio_deleted_at=now_iso())


def carry_names(old: list[dict], new: list[dict]) -> dict[str, str]:
    """New voice label -> name the reader had given to the voice heard at the same times."""
    from .attribution import is_voice_label

    shared: dict[tuple[str, str], float] = {}
    for a in old:
        name = a.get("speaker")
        if not name or is_voice_label(name):
            continue
        for b in new:
            both = min(float(a["t_end"]), float(b["t_end"])) - max(float(a["t_start"]), float(b["t_start"]))
            if both > 0 and b.get("speaker"):
                shared[(b["speaker"], name)] = shared.get((b["speaker"], name), 0.0) + both
    spoken: dict[str, float] = {}
    for b in new:
        if b.get("speaker"):
            spoken[b["speaker"]] = spoken.get(b["speaker"], 0.0) + float(b["t_end"]) - float(b["t_start"])
    out: dict[str, str] = {}
    for (label, name), seconds in sorted(shared.items(), key=lambda x: -x[1]):
        if label not in out and name not in out.values() and seconds >= 0.5 * spoken[label]:
            out[label] = name
    return out


def apply_name_corrections(transcript: dict, entries: list) -> int:
    """Controlled correction of known names (glossary) in segment texts and words. The
    original text is kept in ``text_raw`` and every change in ``corrections``."""
    count = 0
    for seg in transcript.get("segments", []):
        fixed, changes = glossary.correct_names(seg.get("text") or "", entries)
        if not changes:
            continue
        seg["text_raw"] = seg["text"]
        seg["text"] = fixed
        seg["corrections"] = changes
        for w in seg.get("words") or []:
            core = w["w"].strip(".,!?;:")
            new_core, ch = glossary.correct_names(core, entries)
            if ch:
                w["w"] = w["w"].replace(core, new_core)
        count += len(changes)
    return count


def copy_audio_into(storage: Storage, meeting_id: str, src: Path) -> Path:
    dst = storage.artifact(meeting_id, "audio.wav")
    shutil.copyfile(src, dst)
    return dst


__all__ = ["Pipeline", "PipelineError", "Stage", "log"]
