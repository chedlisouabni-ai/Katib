"""FastAPI backend for the React UI (served on 127.0.0.1 only by default).

REST: meetings, uploads, jobs, edits, exports, search, questions.
WebSocket: job progress (/api/jobs/{id}/ws) and live captions (/api/live).
The built React app (src/katib/webui) is served at "/".
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from . import diarize as diarize_mod
from . import library_import
from . import __version__, asr, audio, export, glossary, i18n, tts, whisper_models
from .config import SUPPORTED_OUTPUT_LANGUAGES, Settings, get_settings
from .jobs import JobRunner
from .live import LiveTranscriber, whisper_decoder
from .llm import OllamaClient
from .pipeline import Pipeline, PipelineError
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
    settings = settings or get_settings()
    i18n.set_ui_language(settings.app.ui_language)
    storage = Storage(settings)

    def lang_of(request: Request | WebSocket | None) -> str:
        return request_language(request, settings)

    def make_pipeline() -> Pipeline:
        return Pipeline(storage, settings, client)

    runner = JobRunner(storage, make_pipeline)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stats = storage.sync_from_disk()
        log.info("library indexed: %s", stats)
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
            "mic": {"ok": mic_ok, "detail": i18n.render(mic_msg, lang)},
            "defaults": {
                "ui_language": settings.app.ui_language,
                "language": settings.app.language,
                "output_language": settings.app.output_language,
                "diarize": settings.diarize.enabled and diarize_mod.resolve_method(settings.diarize.method, settings.paths.models_dir) != "none",
                "diarize_method": diarize_mod.resolve_method(settings.diarize.method, settings.paths.models_dir),
                "output_languages": list(SUPPORTED_OUTPUT_LANGUAGES),
            },
        }

    # ----------------------------------------------------------- library
    @app.get("/api/meetings")
    def list_meetings(q: str | None = None, include_tests: bool = True) -> dict:
        return {"meetings": storage.list_meetings(include_tests=include_tests, query=q)}

    @app.post("/api/meetings")
    async def upload_meeting(
        file: UploadFile = File(...),
        title: str = Form(""),
        glossary: str = Form(""),
        agenda: str = Form(""),
        language: str = Form("auto"),
        output_language: str = Form(""),
        diarize: bool | None = Form(None),  # None = the [diarize] setting
        auto_minutes: bool = Form(True),
        asr_model: str = Form(""),
    ) -> dict:
        suffix = Path(file.filename or "audio.wav").suffix.lower() or ".wav"
        if suffix not in audio.SUPPORTED_EXTENSIONS:
            raise ApiError(400, "err.unsupported_format", ext=suffix)
        out_lang = output_language or settings.app.output_language
        if out_lang not in SUPPORTED_OUTPUT_LANGUAGES:
            raise ApiError(400, "err.output_language")
        _check_model(asr_model)
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, dir=settings.paths.data_dir) as tmp:
            shutil.copyfileobj(file.file, tmp)
            tmp_path = Path(tmp.name)
        try:
            pipe = make_pipeline()
            mid = await asyncio.to_thread(
                pipe.create_from_audio,
                tmp_path,
                title=title or Path(file.filename or i18n.t("default.meeting_title")).stem,
                language=language or "auto",
                output_language=out_lang,
                glossary=glossary or None,
                agenda=agenda or None,
            )
        finally:
            tmp_path.unlink(missing_ok=True)
        if asr_model:
            storage.update_meta(mid, asr_model=asr_model)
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
        return {
            "minutes_md": md_path.read_text(encoding="utf-8") if md_path.exists() else None,
            "warnings": i18n.render_all(warnings, lang),
            "summary": storage.get_summary(meeting_id),
            "meta": meta,
            "transcript": storage.load_transcript(meeting_id),
            "minutes": storage.load_minutes(meeting_id),
            "notes": notes_out,
            "brief_text": storage.load_brief_text(meeting_id),
            "has_brief_audio": brief_wav.exists(),
            "has_audio": storage.artifact(meeting_id, "audio.wav").exists(),
            "jobs": [job_out(j.to_dict(), lang) for j in storage.list_jobs(meeting_id, limit=5)],
        }

    @app.patch("/api/meetings/{meeting_id}")
    def patch_meeting(meeting_id: str, body: dict = Body(...)) -> dict:
        storage.require(meeting_id)
        if "title" in body:
            storage.rename_meeting(meeting_id, str(body["title"]))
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

    @app.delete("/api/meetings/{meeting_id}")
    def delete_meeting(meeting_id: str) -> dict:
        target = storage.delete_meeting(meeting_id)
        return {"deleted": meeting_id, "trash": target.name}

    @app.delete("/api/meetings/{meeting_id}/audio")
    def delete_audio(meeting_id: str) -> dict:
        storage.require(meeting_id)
        make_pipeline().drop_raw_audio(meeting_id)
        return {"ok": True}

    @app.post("/api/meetings/{meeting_id}/speakers")
    def rename_speakers(meeting_id: str, body: dict = Body(...)) -> dict:
        mapping = body.get("mapping") or {}
        if not isinstance(mapping, dict):
            raise ApiError(400, "err.speaker_mapping")
        storage.rename_speakers(meeting_id, {str(k): str(v) for k, v in mapping.items()})
        return {"ok": True}

    @app.post("/api/meetings/{meeting_id}/jobs")
    def start_job(meeting_id: str, body: dict = Body(...)) -> dict:
        storage.require(meeting_id)
        kind = body.get("kind")
        if kind not in ("transcribe", "minutes", "brief", "process"):
            raise ApiError(400, "err.job_kind")
        params = body.get("params") or {}
        if kind == "transcribe" and not storage.artifact(meeting_id, "audio.wav").exists():
            raise ApiError(400, "err.no_audio")
        if params.get("asr_model"):
            _check_model(params["asr_model"])
            storage.update_meta(meeting_id, asr_model=params["asr_model"])
        job = runner.submit(kind, meeting_id, params)
        return job.to_dict()

    @app.patch("/api/meetings/{meeting_id}/items/{item_id}")
    def edit_item(meeting_id: str, item_id: str, body: dict = Body(...)) -> dict:
        return make_pipeline().update_item(meeting_id, item_id, body)

    @app.delete("/api/meetings/{meeting_id}/items/{item_id}")
    def remove_item(meeting_id: str, item_id: str) -> dict:
        return {"removed": make_pipeline().remove_item(meeting_id, item_id)["id"]}

    @app.post("/api/meetings/{meeting_id}/review")
    def review(meeting_id: str, body: dict = Body(default={})) -> dict:
        m = make_pipeline().set_reviewed(meeting_id, bool(body.get("reviewed", True)))
        return {"status": m["status"]}

    @app.post("/api/meetings/{meeting_id}/ask")
    async def ask(meeting_id: str, request: Request, body: dict = Body(...)) -> dict:
        question = (body.get("question") or "").strip()
        if not question:
            raise ApiError(400, "err.empty_question")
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
    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str, request: Request) -> dict:
        try:
            return job_out(runner.snapshot(job_id), lang_of(request))
        except KeyError as exc:
            raise ApiError(404, "err.job_not_found") from exc

    @app.get("/api/jobs")
    def list_jobs(request: Request, active: bool = False) -> dict:
        lang = lang_of(request)
        return {"jobs": [job_out(j.to_dict(), lang) for j in storage.list_jobs(active_only=active, limit=20)]}

    @app.websocket("/api/jobs/{job_id}/ws")
    async def job_ws(ws: WebSocket, job_id: str) -> None:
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
            while snap.get("status") not in ("done", "error"):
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
        await ws.accept()
        params = dict(ws.query_params)
        lang = lang_of(ws)
        language = params.get("language") or "auto"
        captions_ok = True
        try:
            decoder = whisper_decoder(settings, language)
        except Exception as exc:  # noqa: BLE001
            captions_ok = False
            decoder = lambda a: []  # noqa: E731
            await ws.send_json({"type": "warning", "message": i18n.t("warn.live_captions_unavailable", lang, error=exc)})
        session = LiveTranscriber(decoder, window_s=settings.live.window_s, step_s=settings.live.step_s)
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    return
                if msg.get("bytes") is not None:
                    data = msg["bytes"]
                    if not captions_ok:
                        session.append(audio.pcm16_to_float(data))
                        continue
                    try:
                        update = await asyncio.to_thread(session.feed_pcm16, data)
                    except Exception as exc:  # noqa: BLE001
                        captions_ok = False
                        await ws.send_json({"type": "warning", "message": i18n.t("warn.live_captions_stopped", lang, error=exc)})
                        update = None
                    if update is not None:
                        await ws.send_json(update.to_dict())
                    continue
                text = msg.get("text")
                if not text:
                    continue
                cmd = json.loads(text)
                if cmd.get("type") == "stop":
                    if session.duration < 0.5:
                        await ws.send_json({"type": "error", "message": i18n.t("err.live_too_short", lang)})
                        await ws.close()
                        return
                    if captions_ok:
                        try:
                            final = await asyncio.to_thread(session.finish)
                            await ws.send_json(final.to_dict())
                        except Exception:  # noqa: BLE001
                            pass
                    mid = await asyncio.to_thread(_save_live, storage, session, params, settings)
                    auto = params.get("auto_minutes", "false") == "true"
                    job = runner.submit(
                        "process",
                        mid,
                        {"minutes": auto, "brief": auto, "diarize": {"true": True, "false": False}.get(params.get("diarize", "")), "output_language": params.get("output_language") or settings.app.output_language},
                    )
                    await ws.send_json({"type": "saved", "meeting_id": mid, "job_id": job.id})
                    await ws.close()
                    return
        except WebSocketDisconnect:
            return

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


def _save_live(storage: Storage, session: LiveTranscriber, params: dict, settings: Settings) -> str:
    title = params.get("title") or i18n.t("default.live_title", params.get("lang"))
    mid = storage.create_meeting(
        title,
        language=params.get("language") or "auto",
        output_language=params.get("output_language") or settings.app.output_language,
        glossary=params.get("glossary") or None,
        agenda=params.get("agenda") or None,
        source="live",
    )
    wav = storage.artifact(mid, "audio.wav")
    audio.save_wav(wav, session.audio())
    storage.update_meta(mid, duration_s=round(audio.duration_of(wav), 3), live_captions=session.lines)
    return mid


def _quote(text: str) -> str:
    from urllib.parse import quote

    return quote(text, safe="")
