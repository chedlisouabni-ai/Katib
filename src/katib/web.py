"""FastAPI backend for the React UI (served on 127.0.0.1 only by default).

REST: meetings, uploads, jobs, edits, exports, search, questions.
WebSocket: job progress (/api/jobs/{id}/ws) and live captions (/api/live).
The built React app (src/katib/webui) is served at "/".
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from . import diarize as diarize_mod
from . import library_import, preferences
from . import __version__, asr, audio, export, glossary, i18n, tts, whisper_models
from .config import SUPPORTED_OUTPUT_LANGUAGES, Settings, get_settings, set_settings
from .jobs import FINAL, JobRunner
from .live import CaptionsBusy, LiveRecording, LiveTranscriber, leftover_recordings, whisper_decoder
from .llm import OllamaClient
from .pipeline import BRIEF_VERSION, Pipeline, PipelineError
from .retrieval import search_meetings
from .storage import MeetingNotFound, Storage
from .util import log, now_iso, script_cmd


class ApiError(i18n.LocalizedError):
    """HTTP error with a message in every UI language."""

    def __init__(self, status: int, key: str, **params: object):
        self.status = status
        super().__init__(key, **params)


def request_language(request: Request | WebSocket | None, settings: Settings) -> str:
    """UI language of a request: X-Katib-Lang header, ?lang=, then [app] ui_language."""
    if request is not None:
        cand = request.headers.get("x-katib-lang") or request.query_params.get("lang")
        if cand and cand[:2].lower() in i18n.UI_LANGUAGES:
            return cand[:2].lower()
    return settings.app.ui_language


def job_out(data: dict, lang: str) -> dict:
    """Job as sent to the UI: progress code kept in ``code``, texts in the reader's language."""
    out = dict(data)
    code = out.get("message") or ""
    out["code"] = code
    if code and " " not in code:
        out["message"] = i18n.progress_text(code, lang)
    if out.get("error"):
        out["error"] = i18n.render(out["error"], lang)
    return out


def create_app(settings: Settings | None = None, *, start_worker: bool = True, client: OllamaClient | None = None) -> FastAPI:
    base_settings = settings or get_settings()
    settings = preferences.apply(base_settings, preferences.load(base_settings))
    i18n.set_ui_language(settings.app.ui_language)
    storage = Storage(settings)
    tmp_dir = settings.paths.data_dir / "tmp"

    def lang_of(request: Request | WebSocket | None) -> str:
        return request_language(request, settings)

    def make_pipeline() -> Pipeline:
        return Pipeline(storage, settings, client)

    runner = JobRunner(storage, make_pipeline)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stats = storage.sync_from_disk()
        log.info("library indexed: %s", stats)
        shutil.rmtree(tmp_dir, ignore_errors=True)  # uploads cut by a crash
        await asyncio.to_thread(_recover_live, storage, settings)
        if start_worker:
            runner.start()
            if settings.resources.warm_up:
                import threading

                from . import resources

                threading.Thread(target=resources.warm_up, args=(settings,), name="katib-warm-up", daemon=True).start()
        yield
        if start_worker:
            runner.stop()

    app = FastAPI(title="Katib", version=__version__, lifespan=lifespan)
    app.state.storage = storage
    app.state.runner = runner
    app.state.settings = settings

    # Listening on another address than this machine is an explicit choice ([server] host).
    allowed_hosts = {"127.0.0.1", "localhost", "::1", "testserver"} if settings.server.host in ("127.0.0.1", "localhost", "::1") else None

    @app.middleware("http")
    async def _local_only(request: Request, call_next):
        # Another site open in the browser must not be able to read or change the meetings.
        if not _from_here(request, allowed_hosts):
            return JSONResponse({"detail": "forbidden origin"}, status_code=403)
        return await call_next(request)

    @app.exception_handler(MeetingNotFound)
    async def _not_found(request: Request, exc: MeetingNotFound) -> JSONResponse:
        text = i18n.t("err.meeting_not_found", lang_of(request), id=exc.args[0] if exc.args else "")
        return JSONResponse({"detail": text, "code": "err.meeting_not_found"}, status_code=404)

    @app.exception_handler(i18n.LocalizedError)
    async def _localized_error(request: Request, exc: i18n.LocalizedError) -> JSONResponse:
        # PipelineError, AudioError, ASRError, TTSUnavailable and ApiError
        lang = lang_of(request)
        text = exc.localized(lang)
        if isinstance(exc, audio.AudioError):
            text = i18n.t("err.audio_prefix", lang, error=text)
        return JSONResponse({"detail": text, "code": exc.key}, status_code=getattr(exc, "status", 400))

    # ------------------------------------------------------------ status
    @app.get("/api/health")
    def health(request: Request) -> dict:
        lang = lang_of(request)
        llm_client = client or OllamaClient(settings.llm)
        llm = llm_client.status() if settings.llm.enabled else {"server": False, "model": False, "error": i18n.t("err.llm_disabled", lang)}
        tts_ok, tts_msg = tts.status(settings)
        mic_ok, mic_msg = audio.microphone_status()
        source, local = asr.model_source(settings.asr, settings)
        return {
            "version": __version__,
            "llm": {
                "enabled": settings.llm.enabled,
                "name": settings.llm.model,
                "server": bool(llm.get("server")),
                "ready": bool(settings.llm.enabled and llm.get("server") and llm.get("model")),
                "error": i18n.render(llm.get("error"), lang) if llm.get("error") else None,
            },
            "tts": {"ok": tts_ok, "detail": i18n.render(tts_msg, lang)},
            "asr": {"model": settings.asr.model, "local": local, "device": settings.asr.device, "loaded": asr.MODELS.loaded(), "cuda_devices": asr.cuda_device_count()},
            "voices_ready": diarize_mod.resolve_method(settings.diarize.method, settings.paths.models_dir) != "none",
            "preferences": preferences.load(base_settings),
            "tts_voices": list(tts.VOICES),
            "mic": {"ok": mic_ok, "detail": i18n.render(mic_msg, lang)},
            "defaults": {
                "ui_language": settings.app.ui_language,
                "language": settings.app.language,
                "output_language": settings.app.output_language,
                "diarize": settings.diarize.enabled and diarize_mod.resolve_method(settings.diarize.method, settings.paths.models_dir) != "none",
                "diarize_method": diarize_mod.resolve_method(settings.diarize.method, settings.paths.models_dir),
                "output_languages": list(SUPPORTED_OUTPUT_LANGUAGES),
                "voice": settings.tts.voice,
                "voice_fr": settings.tts.voice_fr,
                "speed": settings.tts.speed,
                "tts": settings.tts.enabled,
            },
        }

    # ----------------------------------------------------------- library
    @app.get("/api/meetings")
    def list_meetings(q: str | None = None, include_tests: bool = True) -> dict:
        return {"meetings": storage.list_meetings(include_tests=include_tests, query=q)}

    @app.post("/api/meetings")
    async def upload_meeting(
        request: Request,
        file: UploadFile = File(...),
        title: str = Form(""),
        glossary: str = Form(""),
        agenda: str = Form(""),
        language: str = Form("auto"),
        output_language: str = Form(""),
        diarize: bool | None = Form(None),  # None = the [diarize] setting
        auto_minutes: bool = Form(True),
        asr_model: str = Form(""),
        force: bool = Form(False),  # import again a file already in the library
    ) -> Any:
        suffix = Path(file.filename or "audio.wav").suffix.lower() or ".wav"
        if suffix not in audio.SUPPORTED_EXTENSIONS:
            raise ApiError(400, "err.unsupported_format", ext=suffix)
        out_lang = output_language or settings.app.output_language
        if out_lang not in SUPPORTED_OUTPUT_LANGUAGES:
            raise ApiError(400, "err.output_language")
        _check_model(asr_model)
        tmp_dir.mkdir(parents=True, exist_ok=True)
        if file.size and shutil.disk_usage(tmp_dir).free < 3 * file.size + 200_000_000:
            raise ApiError(507, "err.disk_full")
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, dir=tmp_dir) as tmp:
            tmp_path = Path(tmp.name)
        try:
            digest = await asyncio.to_thread(_copy_and_hash, file.file, tmp_path)
            if not force:
                twin = storage.find_by_hash(digest)
                if twin:
                    text = i18n.t("err.duplicate_file", lang_of(request), title=twin["title"])
                    return JSONResponse({"detail": text, "code": "err.duplicate_file", "meeting": {"id": twin["id"], "title": twin["title"]}}, status_code=409)
            pipe = make_pipeline()
            mid = await asyncio.to_thread(
                pipe.create_from_audio,
                tmp_path,
                title=title.strip() or Path(file.filename or i18n.t("default.meeting_title")).stem,
                source=Path(file.filename or "").name or None,
                language=language or "auto",
                output_language=out_lang,
                glossary=glossary or None,
                agenda=agenda or None,
            )
        finally:
            tmp_path.unlink(missing_ok=True)
        storage.update_meta(mid, source_hash=digest, **({"asr_model": asr_model} if asr_model else {}))
        job = runner.submit("process", mid, {"minutes": auto_minutes, "brief": auto_minutes, "diarize": diarize, "output_language": out_lang})
        return {"meeting": storage.get_summary(mid), "job": job.to_dict()}

    @app.get("/api/meetings/{meeting_id}")
    def get_meeting(meeting_id: str, request: Request) -> dict:
        lang = lang_of(request)
        storage.require(meeting_id)
        notes = storage.load_notes(meeting_id) or {}
        brief_wav = storage.artifact(meeting_id, "brief.wav")
        meta = storage.load_meta(meeting_id)
        md_path = storage.artifact(meeting_id, "minutes.md")
        warnings = list(
            dict.fromkeys((meta.get("warnings") or []) + (notes.get("warnings") or []) + (meta.get("brief_warnings") or []))
        )
        notes_out = {k: notes.get(k) for k in ("method", "model", "prompt", "stats", "rejected", "dropped_candidates", "warnings")} if notes else None
        if notes_out:
            notes_out["warnings"] = i18n.render_all(notes_out.get("warnings"), lang)
        has_brief_text = storage.load_brief_text(meeting_id) is not None
        active = runner.active_for(meeting_id)
        return {
            "versions": storage.list_versions(meeting_id),
            "last_error": i18n.render(meta["last_error"], lang) if meta.get("last_error") else None,
            # text written by an earlier version of Katib, which could contain invented tasks
            "brief_unverified": has_brief_text and meta.get("brief_version") != BRIEF_VERSION,
            "brief_audio_stale": bool(meta.get("brief_audio_stale")) and brief_wav.exists(),
            "active_job": job_out(active.to_dict(), lang) if active else None,
            "can_separate_voices": make_pipeline().wants_voices(meeting_id, True),
            "voices_ready": make_pipeline().voice_method() != "none",
            "minutes_md": md_path.read_text(encoding="utf-8") if md_path.exists() else None,
            "warnings": i18n.render_all(warnings, lang),
            "summary": storage.get_summary(meeting_id),
            "meta": meta,
            "transcript": storage.load_transcript(meeting_id),
            "minutes": storage.load_minutes(meeting_id),
            "notes": notes_out,
            "brief_text": storage.load_brief_text(meeting_id),
            "has_brief_audio": brief_wav.exists(),
            "brief_audio_at": int(brief_wav.stat().st_mtime) if brief_wav.exists() else None,
            "has_audio": storage.artifact(meeting_id, "audio.wav").exists(),
            "jobs": [job_out(j.to_dict(), lang) for j in storage.list_jobs(meeting_id, limit=5)],
        }

    @app.patch("/api/meetings/{meeting_id}")
    def patch_meeting(meeting_id: str, body: dict = Body(...)) -> dict:
        if {"title", "output_language"} & set(body):
            _editable(meeting_id)
        storage.require(meeting_id)
        if "title" in body:
            with storage.edits:
                storage.rename_meeting(meeting_id, str(body["title"])[:300])
                make_pipeline().refresh_brief_text(meeting_id)
        changes: dict[str, Any] = {}
        if "is_test" in body:
            changes["is_test"] = bool(body["is_test"])
        if "output_language" in body:
            if body["output_language"] not in SUPPORTED_OUTPUT_LANGUAGES:
                raise ApiError(400, "err.output_language")
            changes["output_language"] = body["output_language"]
        for key in ("glossary", "agenda"):
            if key in body:
                changes[key] = (body[key] or "").strip() or None
        if changes:
            storage.update_meta(meeting_id, **changes)
        return storage.get_summary(meeting_id)

    def _idle(meeting_id: str) -> None:
        """Refuse a change that the running job would overwrite."""
        storage.require(meeting_id)
        if runner.active_for(meeting_id):
            raise ApiError(409, "err.meeting_busy")

    def _editable(meeting_id: str) -> None:
        storage.require(meeting_id)
        if runner.rewrites(meeting_id):
            raise ApiError(409, "err.meeting_busy")

    @app.delete("/api/meetings/{meeting_id}")
    def delete_meeting(meeting_id: str) -> dict:
        _idle(meeting_id)
        target = storage.delete_meeting(meeting_id)
        return {"deleted": meeting_id, "trash": target.name}

    @app.get("/api/trash")
    def list_trash() -> dict:
        return {"meetings": storage.list_trash(), "folder": str(settings.paths.trash_dir)}

    @app.post("/api/trash/{name}/restore")
    def restore_trash(name: str) -> dict:
        return storage.get_summary(storage.restore_meeting(name))

    @app.post("/api/meetings/{meeting_id}/versions/{version_id}/restore")
    def restore_version(meeting_id: str, version_id: str) -> dict:
        _idle(meeting_id)
        storage.restore_version(meeting_id, version_id)
        return {"ok": True}

    @app.delete("/api/meetings/{meeting_id}/audio")
    def delete_audio(meeting_id: str) -> dict:
        _idle(meeting_id)
        make_pipeline().drop_raw_audio(meeting_id)
        return {"ok": True}

    @app.post("/api/meetings/{meeting_id}/speakers")
    def rename_speakers(meeting_id: str, body: dict = Body(...)) -> dict:
        mapping = body.get("mapping") or {}
        if not isinstance(mapping, dict):
            raise ApiError(400, "err.speaker_mapping")
        _editable(meeting_id)
        with storage.edits:
            storage.rename_speakers(meeting_id, {str(k): str(v)[:80] for k, v in mapping.items()})
            make_pipeline().refresh_brief_text(meeting_id)
        return {"ok": True}

    @app.post("/api/meetings/{meeting_id}/jobs")
    def start_job(meeting_id: str, body: dict = Body(...)) -> dict:
        storage.require(meeting_id)
        kind = body.get("kind")
        if kind not in ("transcribe", "minutes", "brief", "process"):
            raise ApiError(400, "err.job_kind")
        params = body.get("params") or {}
        redo = params.get("redo")
        if redo not in (None, "voices", "transcript"):
            raise ApiError(400, "err.job_kind")
        needs_audio = kind == "transcribe" or redo or (kind == "process" and not storage.load_transcript(meeting_id))
        if needs_audio and not storage.artifact(meeting_id, "audio.wav").exists():
            raise ApiError(400, "err.no_audio")
        if redo == "voices" and make_pipeline().voice_method() == "none":
            raise ApiError(400, "err.voice_model_missing")
        if kind in ("minutes", "brief") and not (storage.load_transcript(meeting_id) if kind == "minutes" else storage.load_minutes(meeting_id)):
            raise ApiError(400, "err.no_transcript" if kind == "minutes" else "err.minutes_first")
        if params.get("asr_model"):
            _check_model(params["asr_model"])
            storage.update_meta(meeting_id, asr_model=params["asr_model"])
        job = runner.submit(kind, meeting_id, params)
        return job.to_dict()

    @app.patch("/api/meetings/{meeting_id}/items/{item_id}")
    def edit_item(meeting_id: str, item_id: str, body: dict = Body(...)) -> dict:
        _editable(meeting_id)
        with storage.edits:
            return make_pipeline().update_item(meeting_id, item_id, body)

    @app.delete("/api/meetings/{meeting_id}/items/{item_id}")
    def remove_item(meeting_id: str, item_id: str) -> dict:
        _editable(meeting_id)
        with storage.edits:
            return {"removed": make_pipeline().remove_item(meeting_id, item_id)["id"]}

    @app.post("/api/meetings/{meeting_id}/items/{item_id}/restore")
    def restore_item(meeting_id: str, item_id: str) -> dict:
        _editable(meeting_id)
        with storage.edits:
            return make_pipeline().restore_item(meeting_id, item_id)

    @app.post("/api/meetings/{meeting_id}/review")
    def review(meeting_id: str, body: dict = Body(default={})) -> dict:
        _editable(meeting_id)
        with storage.edits:
            m = make_pipeline().set_reviewed(meeting_id, bool(body.get("reviewed", True)))
        return {"status": m["status"]}

    @app.post("/api/meetings/{meeting_id}/ask")
    async def ask(meeting_id: str, request: Request, body: dict = Body(...)) -> dict:
        question = (body.get("question") or "").strip()
        if not question:
            raise ApiError(400, "err.empty_question")
        question = question[:1000]
        pipe = make_pipeline()
        ans = await asyncio.to_thread(pipe.ask, meeting_id, question, lang=body.get("lang"), speak=bool(body.get("speak")))
        data = ans.to_dict()
        data["warnings"] = i18n.render_all(data.get("warnings"), lang_of(request))
        data["audio"] = bool(body.get("speak")) and ans.found and storage.artifact(meeting_id, "answer.wav").exists()
        data["asked_at"] = now_iso()
        return data

    def _file(meeting_id: str, name: str, media: str) -> FileResponse:
        path = storage.artifact(meeting_id, name)
        if not path.exists():
            raise ApiError(404, "err.file_missing")
        return FileResponse(path, media_type=media, headers={"Cache-Control": "no-cache"})

    @app.get("/api/meetings/{meeting_id}/audio")
    def get_audio(meeting_id: str) -> FileResponse:
        return _file(meeting_id, "audio.wav", "audio/wav")

    @app.get("/api/meetings/{meeting_id}/brief.wav")
    def get_brief(meeting_id: str) -> FileResponse:
        return _file(meeting_id, "brief.wav", "audio/wav")

    @app.get("/api/meetings/{meeting_id}/answer.wav")
    def get_answer(meeting_id: str) -> FileResponse:
        return _file(meeting_id, "answer.wav", "audio/wav")

    @app.get("/api/meetings/{meeting_id}/export/{fmt}")
    def export_meeting(meeting_id: str, fmt: str) -> Response:
        if fmt not in export.FORMATS:
            raise ApiError(400, "err.export_format", format=fmt)
        media, ext = export.FORMATS[fmt]
        meta = storage.load_meta(meeting_id)
        base = (meta.get("title") or meeting_id).replace("/", "-").replace('"', "")
        headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{_quote(base)}.{ext}"}
        if fmt == "ogg":
            out = storage.artifact(meeting_id, "export-brief.ogg")
            try:
                export.export_brief_ogg(storage.artifact(meeting_id, "brief.wav"), out)
            except export.ExportError as exc:
                raise ApiError(400, exc.code) from exc
            return FileResponse(out, media_type=media, headers=headers)
        minutes = storage.load_minutes(meeting_id)
        if not minutes:
            raise ApiError(400, "err.minutes_first")
        try:
            if fmt in ("md", "txt", "whatsapp", "json"):
                return PlainTextResponse(export.export_text(minutes, fmt), media_type=media, headers=headers)
            out = storage.artifact(meeting_id, f"export.{ext}")
            (export.export_docx if fmt == "docx" else export.export_pdf)(minutes, out)
            return FileResponse(out, media_type=media, headers=headers)
        except export.ExportError as exc:
            raise ApiError(400, exc.code) from exc

    @app.get("/api/search")
    def search(q: str = Query(..., min_length=2), include_tests: bool = True) -> dict:
        allowed = {m["id"] for m in storage.list_meetings(include_tests=include_tests)}
        segs = [dict(s, id=s["seg_id"]) for s in storage.all_segments() if s["meeting_id"] in allowed]
        return {"results": search_meetings(segs, q)}

    # -------------------------------------------------------------- jobs
    def titled(data: dict) -> dict:
        """With the title of the meeting, for the page that shows several jobs."""
        if data.get("meeting_id") and storage.exists(data["meeting_id"]):
            data["title"] = storage.get_summary(data["meeting_id"])["title"]
        return data

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str, request: Request) -> dict:
        try:
            return job_out(runner.snapshot(job_id), lang_of(request))
        except KeyError as exc:
            raise ApiError(404, "err.job_not_found") from exc

    @app.get("/api/jobs")
    def list_jobs(request: Request, active: bool = False) -> dict:
        lang = lang_of(request)
        return {"jobs": [titled(job_out(j.to_dict(), lang)) for j in storage.list_jobs(active_only=active, limit=20)]}

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str, request: Request) -> dict:
        try:
            return job_out(runner.cancel(job_id), lang_of(request))
        except KeyError as exc:
            raise ApiError(404, "err.job_not_found") from exc

    @app.websocket("/api/jobs/{job_id}/ws")
    async def job_ws(ws: WebSocket, job_id: str) -> None:
        if not _from_here(ws, allowed_hosts):
            await ws.close(code=1008)
            return
        await ws.accept()
        lang = lang_of(ws)
        try:
            snap = runner.snapshot(job_id)
        except KeyError:
            await ws.send_json({"error": i18n.t("err.job_not_found", lang)})
            await ws.close()
            return
        await ws.send_json(job_out(snap, lang))
        version = snap.get("version", 0)
        try:
            while snap.get("status") not in FINAL:
                snap = await asyncio.to_thread(runner.wait_for_change, job_id, version, 5.0)
                if snap.get("version") != version:
                    version = snap["version"]
                    await ws.send_json(job_out(snap, lang))
            await ws.close()
        except WebSocketDisconnect:
            return

    # ------------------------------------------------------------ settings
    def _check_model(name: str) -> None:
        if name and not whisper_models.usable(settings, name):
            key = "err.model_not_installed" if name in whisper_models.BY_NAME else "err.unknown_model"
            raise ApiError(400, key, model=name)

    @app.get("/api/models/whisper")
    def whisper_listing() -> dict:
        data = whisper_models.listing(settings)
        data["loaded"] = asr.MODELS.loaded()
        data["voice"] = {
            "name": diarize_mod.VOICE_MODEL,
            "size_mb": diarize_mod.VOICE_MODEL_MB,
            "installed": diarize_mod.voice_model_path(settings.paths.models_dir).exists(),
            "method": diarize_mod.resolve_method(settings.diarize.method, settings.paths.models_dir),
            "enabled": settings.diarize.enabled,
        }
        return data

    @app.post("/api/models/voice/download")
    def voice_download() -> dict:
        return runner.submit("download_model", None, {"model": "voice"}).to_dict()

    @app.post("/api/models/whisper/{name}/download")
    def whisper_download(name: str) -> dict:
        if name not in whisper_models.BY_NAME:
            raise ApiError(400, "err.unknown_model", model=name)
        return runner.submit("download_model", None, {"model": name}).to_dict()

    @app.get("/api/library/import")
    def import_sources() -> dict:
        """Older libraries found in the usual places (Desktop\\katib\\data…). Reads nothing else."""
        return {"sources": library_import.default_sources()}

    @app.post("/api/library/import/preview")
    def import_preview(body: dict = Body(...)) -> dict:
        path = str(body.get("path") or "").strip().strip('"')
        if not path:
            raise ApiError(400, "err.import_source_missing", path="")
        return library_import.plan(runner.storage, path).to_dict()

    @app.post("/api/library/import")
    def import_apply(body: dict = Body(...)) -> dict:
        path = str(body.get("path") or "").strip().strip('"')
        library_import.plan(runner.storage, path)  # same checks as the preview, before queueing
        return runner.submit("import_library", None, {"path": path}).to_dict()

    @app.get("/api/preferences")
    def get_preferences() -> dict:
        return preferences.load(base_settings)

    @app.put("/api/preferences")
    def put_preferences(body: dict = Body(...)) -> dict:
        """Save choices and use them at once, without a restart."""
        nonlocal settings
        saved = preferences.save(base_settings, body)
        settings = preferences.apply(base_settings, saved)
        storage.settings = settings
        app.state.settings = settings
        set_settings(settings)
        return saved

    @app.post("/api/tts/preview")
    def preview_voice(body: dict = Body(...)) -> FileResponse:
        voice = next((v for v in tts.VOICES if v["id"] == body.get("voice")), None)
        if voice is None:
            raise ApiError(400, "err.preference", name="voice")
        text = "Bonjour, voici la voix qui lira vos comptes rendus." if voice["lang"] == "fr" else "Hello, this is the voice that will read your minutes."
        speed = min(1.4, max(0.7, float(body.get("speed") or settings.tts.speed)))
        chosen = settings.with_overrides(tts={"enabled": True, "speed": speed, ("voice_fr" if voice["lang"] == "fr" else "voice"): voice["id"]})
        tmp_dir.mkdir(parents=True, exist_ok=True)
        out = tts.synthesize(text, voice["lang"], tmp_dir / "voice-preview.wav", chosen)
        return FileResponse(out, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.get("/api/glossary")
    def get_glossary() -> dict:
        text = glossary.load_global(settings.paths.data_dir)
        return {"text": text, "entries": len(glossary.parse(text))}

    @app.put("/api/glossary")
    def put_glossary(body: dict = Body(...)) -> dict:
        entries = glossary.save_global(settings.paths.data_dir, str(body.get("text") or ""))
        return {"text": glossary.load_global(settings.paths.data_dir), "entries": len(entries)}

    @app.post("/api/demo")
    def demo(body: dict = Body(default={})) -> dict:
        job = runner.submit("demo", None, {"fast": bool(body.get("fast", True)), "output_language": body.get("output_language")})
        return job.to_dict()

    # -------------------------------------------------------------- live
    @app.websocket("/api/live")
    async def live(ws: WebSocket) -> None:
        """Record from the browser. The audio goes to disk as it arrives; captions are computed
        beside it and can stop or lag without any effect on the recording. The meeting is
        created when the user stops, and also when the page closes or the connection drops."""
        if not _from_here(ws, allowed_hosts):
            await ws.close(code=1008)
            return
        await ws.accept()
        params = dict(ws.query_params)
        lang = lang_of(ws)
        recording = LiveRecording(settings.paths.data_dir, params)
        session = LiveTranscriber(lambda a: [], window_s=settings.live.window_s, step_s=settings.live.step_s)
        waiting: list[bytes] = []
        arrived = asyncio.Event()

        async def send(payload: dict) -> None:
            try:
                await ws.send_json(payload)
            except (RuntimeError, WebSocketDisconnect):
                pass  # the page is gone: the receive loop ends by itself

        async def captions() -> None:
            busy = False
            try:
                session.decode = whisper_decoder(settings, params.get("language") or "auto")
                while True:
                    await arrived.wait()
                    arrived.clear()
                    data, waiting[:] = b"".join(waiting), []
                    try:
                        update = await asyncio.to_thread(session.feed_pcm16, data)
                    except CaptionsBusy:
                        if not busy:
                            await send({"type": "captions", "state": "paused"})
                        busy = True
                        continue
                    if busy:
                        busy = False
                        await send({"type": "captions", "state": "on"})
                    if update is not None:
                        await send(update.to_dict())
            except Exception as exc:  # noqa: BLE001 - the recording goes on without captions
                log.warning("live captions stopped: %s", type(exc).__name__)
                await send({"type": "warning", "message": i18n.t("warn.live_captions_stopped", lang, error=i18n.render(i18n.code_of(exc), lang))})

        task = asyncio.create_task(captions())
        outcome = "closed"  # closed | stop | cancel
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    recording.write(msg["bytes"])
                    if not task.done():
                        waiting.append(msg["bytes"])
                        arrived.set()
                    continue
                try:
                    cmd = json.loads(msg.get("text") or "{}")
                except ValueError:
                    continue
                if cmd.get("type") in ("stop", "cancel"):
                    outcome = cmd["type"]
                    break
        except WebSocketDisconnect:
            pass
        except OSError as exc:  # disk full: keep what was written
            log.error("live recording stopped: %s", exc)
            await send({"type": "error", "message": i18n.t("err.disk_full", lang)})
        finally:
            task.cancel()
        if outcome == "cancel":
            recording.discard()
            await _close(ws)
            return
        if recording.duration < (0.5 if outcome == "stop" else 1.0):
            recording.discard()
            await send({"type": "error", "message": i18n.t("err.live_too_short", lang)})
            await _close(ws)
            return
        mid = await asyncio.to_thread(_save_live, storage, recording, settings, session.lines)
        auto = params.get("auto_minutes", "false") == "true"
        job = runner.submit(
            "process",
            mid,
            {
                "minutes": auto,
                "brief": auto,
                "diarize": {"true": True, "false": False}.get(params.get("diarize", "")),
                "output_language": _output_language(params, settings),
            },
        )
        await send({"type": "saved", "meeting_id": mid, "job_id": job.id})
        await _close(ws)

    # ------------------------------------------------------------ static
    webui = settings.paths.webui_dir
    if (webui / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=webui / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> Response:
            if path.startswith("api/"):
                raise HTTPException(404)
            candidate = (webui / path).resolve()
            if path and candidate.is_file() and webui.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(webui / "index.html", headers={"Cache-Control": "no-cache"})
    else:

        @app.get("/", include_in_schema=False)
        def not_built() -> HTMLResponse:
            return HTMLResponse(
                f"<h1>Katib</h1><p>{i18n.t('page.not_built', cmd=script_cmd('build_web'))}</p>",
                status_code=200,
            )

    return app


async def _close(ws: WebSocket) -> None:
    try:
        await ws.close()
    except RuntimeError:
        pass


def _from_here(conn: Request | WebSocket, allowed_hosts: set[str] | None) -> bool:
    """True when the request targets this machine by a local name and, if a web page sent it,
    when that page is Katib's own (protects against other sites and DNS rebinding)."""
    host = conn.headers.get("host") or ""
    if allowed_hosts is not None and (urlsplit("//" + host).hostname or "") not in allowed_hosts:
        return False
    origin = conn.headers.get("origin")
    return not origin or urlsplit(origin).netloc == host


def _copy_and_hash(src: Any, dst: Path) -> str:
    digest = hashlib.sha256()
    with dst.open("wb") as out:
        while block := src.read(1 << 20):
            digest.update(block)
            out.write(block)
    return digest.hexdigest()


def _output_language(params: dict, settings: Settings) -> str:
    wanted = params.get("output_language")
    return wanted if wanted in SUPPORTED_OUTPUT_LANGUAGES else settings.app.output_language


def _live_title(started_at: str | None, lang: str | None) -> str:
    """"Recording of 22 December, 14:05": several recordings of a day stay distinguishable."""
    from .render import human_date
    from .util import parse_iso

    dt = parse_iso(started_at)
    if not dt:
        return i18n.t("default.live_title", lang)
    ui = lang if lang in ("en", "fr") else i18n.ui_language()
    day = human_date(dt.date().isoformat(), ui)
    day = day.rsplit(",", 1)[0] if ui == "en" else day.rsplit(" ", 1)[0]
    return i18n.t("default.live_title_dated", ui, date=day, time=dt.strftime("%H:%M"))


def _save_live(storage: Storage, recording: LiveRecording, settings: Settings, lines: list[dict] | None = None) -> str:
    info = recording.info
    params = info.get("params") or {}
    title = (params.get("title") or "").strip() or _live_title(info.get("started_at"), params.get("lang"))
    mid = storage.create_meeting(
        title,
        started_at=info.get("started_at"),
        language=params.get("language") or "auto",
        output_language=_output_language(params, settings),
        glossary=params.get("glossary") or None,
        agenda=params.get("agenda") or None,
        source="live",
    )
    wav = storage.artifact(mid, "audio.wav")
    recording.to_wav(wav)
    storage.update_meta(mid, duration_s=round(audio.duration_of(wav), 3), live_captions=lines or [], files={"audio": "audio.wav"})
    recording.saved_as(mid)
    recording.discard()
    return mid


def _recover_live(storage: Storage, settings: Settings) -> list[str]:
    """Meetings for the recordings that a crash or a power cut left behind. They are not
    processed on their own: the user opens them and starts the processing."""
    done = []
    for recording in leftover_recordings(settings.paths.data_dir):
        try:
            mid = _save_live(storage, recording, settings)
            storage.update_meta(mid, status="interrupted", last_error="err.recording_recovered")
            done.append(mid)
        except Exception as exc:  # noqa: BLE001 - the raw file stays in data/live for the next start
            log.error("live recording %s not recovered: %s", recording.folder.name, exc)
    if done:
        log.warning("%d live recording(s) recovered", len(done))
    return done


def _quote(text: str) -> str:
    from urllib.parse import quote

    return quote(text, safe="")
