"""Command line: katib doctor | demo | transcribe | process | record | minutes | brief |
show | list | ask | export | rename | speakers | delete | eval | reindex | ui |
mic | import-library"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, i18n
from .config import ConfigError, SUPPORTED_OUTPUT_LANGUAGES, SUPPORTED_SPOKEN_LANGUAGES, get_settings
from .util import FileLock, fmt_duration, fmt_ts, log_to_file, read_json, script_cmd, setup_logging, utf8_console, venv_cmd, write_json

OK, BAD, WARN = "✓", "✗", "!"


def _(key: str, **params: object) -> str:
    """Text in the language of the command line (--lang, KATIB_UI_LANGUAGE, [app] ui_language)."""
    return i18n.t(key, None, **params)


def _progress(frac: float, message: str) -> None:
    width = 28
    done = int(width * max(0.0, min(1.0, frac)))
    text = i18n.progress_text(message)
    sys.stderr.write(f"\r[{'#' * done}{'.' * (width - done)}] {int(frac * 100):3d}%  {text[:60]:<60}")
    sys.stderr.flush()
    if frac >= 1.0:
        sys.stderr.write("\n")


def _pipeline():
    from .pipeline import Pipeline

    return Pipeline()


def cmd_doctor(args: argparse.Namespace) -> int:
    from . import asr, audio, tts
    from .llm import OllamaClient

    s = get_settings()
    rows: list[tuple[str, str, str]] = []

    def add(ok: bool | None, name: str, detail: str = "") -> None:
        rows.append((OK if ok else (WARN if ok is None else BAD), name, detail))

    add(True, f"Katib {__version__}", f"Python {sys.version.split()[0]}")
    add(True, _("cli.doctor.data_dir"), str(s.paths.data_dir))
    add(True if s.config_file else None, _("cli.doctor.config"), str(s.config_file) if s.config_file else _("cli.doctor.no_config"))
    for mod, label in (("faster_whisper", "faster-whisper"), ("av", "PyAV"), ("kokoro_onnx", "kokoro-onnx"), ("soundfile", "soundfile"), ("fastapi", "fastapi"), ("uvicorn", "uvicorn"), ("docx", "python-docx"), ("fpdf", "fpdf2")):
        try:
            m = __import__(mod)
            ver = getattr(m, "__version__", "")
            if mod == "av" and ver and int(ver.split(".")[0]) >= 19:
                add(False, label, _("cli.doctor.av_incompatible", version=ver))
            else:
                add(True, label, ver)
        except Exception as exc:  # noqa: BLE001
            add(False, label, _("cli.doctor.missing", error=type(exc).__name__, cmd=script_cmd("bootstrap")))
    try:
        add(True, "ffmpeg", audio.ffmpeg_exe())
    except audio.AudioError as exc:
        add(False, "ffmpeg", exc.localized())
    source, local = asr.model_source(s.asr, s)
    add(
        True if local else None,
        f"Whisper {s.asr.model}",
        _("cli.doctor.whisper_local", path=source) if local else _("cli.doctor.whisper_missing", cmd=venv_cmd("python scripts/download_whisper.py")),
    )
    loaded = asr.preload_cuda_libraries()
    n = asr.cuda_device_count()
    if n:
        add(True, _("cli.doctor.gpu"), _("cli.doctor.gpu_count", n=n) + (_("cli.doctor.gpu_pip_libs") if loaded else ""))
        if args.gpu_probe:
            try:
                lm = asr.MODELS.get(s)
                add(lm.device == "cuda", _("cli.doctor.whisper_gpu"), f"{lm.device} ({lm.compute_type})" + (f" — {i18n.render(lm.warning)}" if lm.warning else ""))
            except Exception as exc:  # noqa: BLE001
                add(False, _("cli.doctor.whisper_gpu"), i18n.render(i18n.code_of(exc)))
    else:
        add(None, _("cli.doctor.gpu"), _("cli.doctor.no_gpu"))
    st = OllamaClient(s.llm).status() if s.llm.enabled else {"server": False, "model": False, "error": _("err.llm_disabled")}
    add(st["server"], "Ollama", s.llm.url if st["server"] else i18n.render(st["error"] or "") + " → " + script_cmd("start_ollama"))
    add(st["model"], _("cli.doctor.model", name=s.llm.model), "" if st["model"] else f"ollama pull {s.llm.model}")
    ok, msg = tts.status(s)
    add(ok, "Kokoro TTS", i18n.render(msg))
    if ok:
        eok, edetail = tts.probe_espeak()
        add(eok, _("cli.doctor.espeak"), i18n.render(edetail))
    ok, msg = audio.microphone_status()
    add(ok or None, _("cli.doctor.mic"), i18n.render(msg))
    webui = s.paths.webui_dir / "index.html"
    add(webui.exists() or None, _("cli.doctor.webui"), _("cli.doctor.built") if webui.exists() else script_cmd("build_web"))
    try:
        from .storage import Storage

        st2 = Storage(s).sync_from_disk()
        add(True, _("cli.doctor.db"), _("cli.doctor.indexed", n=st2["total"]))
    except Exception as exc:  # noqa: BLE001
        add(False, _("cli.doctor.db"), str(exc))
    for mark, name, detail in rows:
        print(f" {mark} {name:<28} {detail}")
    return 0 if not any(m == BAD for m, _, _ in rows) else 1


def cmd_transcribe(args: argparse.Namespace) -> int:
    from .asr import transcribe

    tr = transcribe(args.audio, language=args.language, glossary=args.glossary, progress=_progress)
    print(_("cli.transcribe.header", language=tr["language"], languages=tr.get("languages"), device=tr["device"], duration=fmt_duration(tr["duration_s"]), n=len(tr["segments"])) + "\n")
    for seg in tr["segments"]:
        print(f"[{fmt_ts(seg['t_start'])}–{fmt_ts(seg['t_end'])}] ({seg.get('lang') or '?'}) {seg['text']}")
    if args.output:
        Path(args.output).write_text(json.dumps(tr, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n→ {args.output}")
    return 0


def _print_minutes(mid: str) -> None:
    from .storage import get_storage

    md = get_storage().artifact(mid, "minutes.md")
    if md.exists():
        print(md.read_text(encoding="utf-8"))


def cmd_process(args: argparse.Namespace) -> int:
    pipe = _pipeline()
    agenda = Path(args.agenda_file).read_text(encoding="utf-8") if args.agenda_file else args.agenda
    mid = pipe.create_from_audio(
        args.audio,
        title=args.title or Path(args.audio).stem,
        language=args.language,
        output_language=args.output_language or pipe.settings.app.output_language,
        glossary=args.glossary,
        agenda=agenda,
    )
    print(_("cli.meeting", id=mid))
    pipe.process(mid, _progress, minutes=not args.no_minutes, brief=not args.no_minutes, diarize_voices=args.diarize, speak=not args.no_tts)
    if not args.no_minutes:
        _print_minutes(mid)
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    from . import audio

    pipe = _pipeline()
    mid = pipe.storage.create_meeting(args.title or _("cli.default_recording"), source="mic", output_language=args.output_language or pipe.settings.app.output_language)
    print(_("cli.recording", seconds=args.duration))
    audio.record(args.duration, pipe.storage.artifact(mid, "audio.wav"), device=args.device or pipe.settings.app.mic_device or None)
    pipe.import_audio(mid, pipe.storage.artifact(mid, "audio.wav"))
    print(_("cli.meeting", id=mid))
    if args.process:
        pipe.process(mid, _progress, diarize_voices=args.diarize)
        _print_minutes(mid)
    return 0


def cmd_mic(args: argparse.Namespace) -> int:
    from . import audio

    devices = audio.input_devices()
    if not devices:
        print(f"{BAD} " + _("cli.mic.none"))
        return 1
    print(_("cli.mic.header"))
    for d in devices:
        mark = "*" if d["default"] else " "
        print(f" {mark} {d['index']:>3}  {d['name']}  ({d['hostapi']}, {d['channels']} ch)")
    print(_("cli.mic.hint"))
    if args.test:
        device = args.device or get_settings().app.mic_device or None
        print(_("cli.mic.testing", seconds=args.test))
        level = audio.level_check(args.test, device)
        print(_("cli.mic.level", peak=round(level["peak"] * 100), rms=round(level["rms"] * 100)))
        if level["silent"]:
            print(f"{BAD} " + _("cli.mic.silent"))
            return 1
    return 0


def cmd_import_library(args: argparse.Namespace) -> int:
    from . import library_import
    from .storage import get_storage

    storage = get_storage()
    sources = [args.source] if args.source else library_import.default_sources()
    if not sources:
        print(_("cli.import.no_source"))
        return 1
    source = sources[0]
    plan = library_import.plan(storage, source).to_dict()
    counts = plan["counts"]
    print(_("cli.import.header", source=plan["source"], target=plan["meetings_dir"]))
    for c in plan["candidates"]:
        dur = c.get("duration_s")
        dur_txt = f"{int(dur // 60)}:{int(dur % 60):02d}" if isinstance(dur, (int, float)) else "--:--"
        if c["status"] == "new":
            state = _("cli.import.state_new", id=c["target_id"])
        elif c["status"] == "duplicate":
            state = _("cli.import.state_duplicate", id=c["duplicate_of"])
        else:
            state = _("cli.import.state_unreadable")
        print(f"  {(c['started_at'] or '')[:10]:<10}  {dur_txt:>6}  {c['title'][:48]:<48}  {state}")
    print(_("cli.import.counts", new=counts["new"], duplicate=counts["duplicate"], unreadable=counts["unreadable"], mb=plan["size_mb"]))
    if not args.apply:
        print(_("cli.import.preview_only"))
        return 0
    if not counts["new"]:
        return 0
    report = library_import.apply(storage, source, _progress)
    print(_("cli.import.done", n=len(report["copied"]), failed=len(report["failed"]), report=report["report"]))
    return 1 if report["failed"] else 0


def cmd_minutes(args: argparse.Namespace) -> int:
    pipe = _pipeline()
    pipe.minutes(args.meeting_id, _progress, output_language=args.output_language)
    _print_minutes(args.meeting_id)
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    from . import audio

    pipe = _pipeline()
    text = pipe.storage.load_brief_text(args.meeting_id)
    if args.regenerate or text is None or not pipe.storage.artifact(args.meeting_id, "brief.wav").exists():
        res = pipe.brief(args.meeting_id, _progress, text=None if args.regenerate or text is None else text)
        text = res["text"]
        for w in res["warnings"]:
            print(f"{WARN} {i18n.render(w)}")
    print(text)
    if args.play:
        audio.play(pipe.storage.artifact(args.meeting_id, "brief.wav"))
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    from .demo import run_demo

    pipe = _pipeline()
    mid = run_demo(pipe, _progress, fast=args.fast, output_language=args.output_language, force=args.force)
    print(_("cli.demo_meeting", id=mid) + "\n")
    _print_minutes(mid)
    text = pipe.storage.load_brief_text(mid)
    if text:
        print(_("cli.audio_summary") + "\n" + text)
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    from .render import render_minutes_markdown
    from .storage import get_storage

    st = get_storage()
    minutes = st.load_minutes(args.meeting_id)
    if minutes:
        print(render_minutes_markdown(minutes))
        return 0
    tr = st.load_transcript(args.meeting_id)
    if not tr:
        print(_("cli.no_transcript"))
        return 1
    for seg in tr["segments"]:
        who = f"{seg['speaker']}: " if seg.get("speaker") else ""
        print(f"[{fmt_ts(seg['t_start'])}] {who}{seg['text']}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    from .storage import get_storage

    st = get_storage()
    st.sync_from_disk()
    for m in st.list_meetings(include_tests=not args.no_tests):
        flags = (_("cli.flag_test") + " " if m["is_test"] else "") + (_("cli.flag_legacy") + " " if m["legacy"] else "")
        print(f"{m['id']:<58} {fmt_duration(m.get('duration_s')):>12}  D{m['n_decisions']} A{m['n_actions']} Q{m['n_questions']}  {flags}{m['title']}")
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    from . import audio
    from .asr import transcribe

    pipe = _pipeline()
    question = args.question
    if args.voice:
        tmp = pipe.storage.artifact(args.meeting_id, "answer-question.wav")
        print(_("cli.ask_prompt"))
        audio.record(8, tmp)
        question = " ".join(s["text"] for s in transcribe(tmp)["segments"])
        print(_("cli.question", text=question))
    if not question:
        print(_("cli.empty_question"))
        return 1
    ans = pipe.ask(args.meeting_id, question, speak=args.speak)
    print(_("cli.answer", text=ans.answer))
    for w in ans.warnings:
        print(f"{WARN} {i18n.render(w)}")
    if ans.citations:
        print("\n" + _("cli.sources"))
        for c in ans.citations:
            print(f"  [{c['ts']}] {c.get('speaker') + ': ' if c.get('speaker') else ''}{c['text']}")
    if args.speak and ans.found and pipe.storage.artifact(args.meeting_id, "answer.wav").exists():
        audio.play(pipe.storage.artifact(args.meeting_id, "answer.wav"))
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    from . import export
    from .storage import get_storage

    st = get_storage()
    if args.format == "ogg":
        out = Path(args.output or f"{args.meeting_id}.ogg")
        export.export_brief_ogg(st.artifact(args.meeting_id, "brief.wav"), out)
    else:
        minutes = st.load_minutes(args.meeting_id)
        if not minutes:
            print(_("cli.no_minutes"))
            return 1
        ext = export.FORMATS[args.format][1]
        out = Path(args.output or f"{args.meeting_id}.{ext if args.format != 'whatsapp' else 'whatsapp.txt'}")
        if args.format in ("md", "txt", "whatsapp", "json"):
            out.write_text(export.export_text(minutes, args.format), encoding="utf-8")
        elif args.format == "docx":
            export.export_docx(minutes, out)
        else:
            export.export_pdf(minutes, out)
    print(f"→ {out}")
    return 0


def cmd_rename(args: argparse.Namespace) -> int:
    from .storage import get_storage

    get_storage().rename_meeting(args.meeting_id, args.title)
    print("OK")
    return 0


def cmd_speakers(args: argparse.Namespace) -> int:
    from .storage import get_storage

    mapping = {}
    for pair in args.pairs:
        if "=" not in pair:
            print(_("cli.pair_format", pair=repr(pair)))
            return 1
        old, new = pair.split("=", 1)
        mapping[old.strip()] = new.strip()
    get_storage().rename_speakers(args.meeting_id, mapping)
    print("OK")
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    from .storage import get_storage

    target = get_storage().delete_meeting(args.meeting_id)
    print(_("cli.trashed", path=target))
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    from . import evaluate as ev
    from .util import write_json

    s = get_settings()
    if args.review_sheet:
        path = ev.find_gold(s, args.review_sheet)
        out = s.paths.eval_dir / "review" / f"{path.stem}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(ev.review_sheet(path, s), encoding="utf-8")
        print(_("eval.review_written", path=out))
        return 0
    if args.mark_verified:
        if not (args.by or "").strip():
            print(f"{BAD} " + _("eval.by_required"), file=sys.stderr)
            return 2
        path = ev.find_gold(s, args.mark_verified)
        v = ev.mark_verified(path, args.by, args.note or "")
        print(_("eval.marked_verified", name=path.name, by=v["by"], date=v["date"]))
        return 0
    gold_dir = Path(args.gold_dir) if args.gold_dir else None
    if args.prompts:
        reports = {v: ev.evaluate(s, gold_dir, mode=args.mode, runs=args.runs, only=args.only, extract_prompt=v) for v in args.prompts}
        cmp = ev.compare(reports)
        print(ev.format_comparison(cmp))
        out = s.paths.eval_dir / "results" / f"{ev.date.today().isoformat()}-{args.mode}-{'-vs-'.join(args.prompts)}.json"
        write_json(out, cmp)
        print(f"\n→ {out}")
        return 0
    report = ev.evaluate(s, gold_dir, mode=args.mode, runs=args.runs, only=args.only)
    print(ev.format_report(report))
    out = ev.save_report(report, s)
    print(f"\n→ {out}")
    return 0


def _prompt_version(value: str) -> str:
    import re

    if not re.fullmatch(r"v\d+", value):
        raise argparse.ArgumentTypeError("v3, v4…")
    return value


def cmd_reindex(args: argparse.Namespace) -> int:
    from .storage import get_storage

    print(get_storage().sync_from_disk())
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    if args.classic:
        print(_("cli.classic_removed"))
        return 1
    import uvicorn

    from .web import create_app

    s = get_settings()
    host = args.host or s.server.host
    port = args.port or s.server.port
    if not (s.paths.webui_dir / "index.html").exists():
        print(f"{WARN} " + _("cli.webui_not_built", cmd=script_cmd("build_web")))

    # One server per data folder: a second one would take the first one's running jobs for
    # leftovers of a crash.
    lock = FileLock(s.paths.data_dir / "server.lock")
    address = s.paths.data_dir / "server.json"
    if not lock.acquire():
        url = (read_json(address) or {}).get("url") or f"http://{host}:{port}"
        print(_("cli.ui.already_running", url=url))
        if args.open:
            import webbrowser

            webbrowser.open(url)
        return 0
    if not port_free(host, port):
        if args.port:
            print(f"{BAD} " + _("cli.ui.port_busy", port=port))
            return 1
        busy, port = port, next((p for p in range(port + 1, port + 30) if port_free(host, p)), 0)
        if not port:
            print(f"{BAD} " + _("cli.ui.port_busy", port=busy))
            return 1
        print(f"{WARN} " + _("cli.ui.port_moved", busy=busy, port=port))
    url = f"http://{host}:{port}"
    write_json(address, {"url": url})
    log_to_file(s.paths.data_dir / "logs")
    print(f"Katib : {url}")
    if args.open:
        import threading
        import webbrowser

        threading.Thread(target=lambda: wait_until_up(host, port) and webbrowser.open(url), daemon=True).start()
    try:
        uvicorn.run(create_app(s), host=host, port=port, log_level="warning")
    finally:
        address.unlink(missing_ok=True)
        lock.release()
    return 0


def port_free(host: str, port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sys.platform != "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
        return True


def wait_until_up(host: str, port: int, seconds: float = 60.0) -> bool:
    """Open the browser when the server answers, not after a fixed delay (a cold start can
    take longer, and the browser then shows an error page)."""
    import socket
    import time

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            with socket.create_connection((host, port), timeout=1):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="katib", description=_("cli.description"))
    p.add_argument("--version", action="version", version=f"katib {__version__}")
    p.add_argument("--debug", action="store_true", help=_("cli.opt.debug"))
    p.add_argument("--lang", choices=i18n.UI_LANGUAGES, help=_("cli.opt.lang"))
    sub = p.add_subparsers(dest="command", required=True)

    d = sub.add_parser("doctor", help=_("cli.cmd.doctor"))
    d.add_argument("--gpu-probe", action="store_true", help=_("cli.opt.gpu_probe"))
    d.set_defaults(func=cmd_doctor)

    t = sub.add_parser("transcribe", help=_("cli.cmd.transcribe"))
    t.add_argument("audio")
    t.add_argument("--output", "-o")
    t.add_argument("--language", default="auto", choices=SUPPORTED_SPOKEN_LANGUAGES)
    t.add_argument("--glossary")
    t.set_defaults(func=cmd_transcribe)

    pr = sub.add_parser("process", help=_("cli.cmd.process"))
    pr.add_argument("audio")
    pr.add_argument("--title")
    pr.add_argument("--glossary")
    pr.add_argument("--agenda")
    pr.add_argument("--agenda-file")
    pr.add_argument("--language", default="auto", choices=SUPPORTED_SPOKEN_LANGUAGES)
    pr.add_argument("--output-language", choices=SUPPORTED_OUTPUT_LANGUAGES)
    pr.add_argument("--diarize", action=argparse.BooleanOptionalAction, default=None, help=_("cli.opt.diarize"))
    pr.add_argument("--no-tts", action="store_true", help=_("cli.opt.no_tts"))
    pr.add_argument("--no-minutes", action="store_true", help=_("cli.opt.no_minutes"))
    pr.set_defaults(func=cmd_process)

    r = sub.add_parser("record", help=_("cli.cmd.record"))
    r.add_argument("--duration", type=float, default=60)
    r.add_argument("--title")
    r.add_argument("--output-language", choices=SUPPORTED_OUTPUT_LANGUAGES)
    r.add_argument("--process", action="store_true")
    r.add_argument("--diarize", action=argparse.BooleanOptionalAction, default=None)
    r.add_argument("--device", help=_("cli.opt.mic_device"))
    r.set_defaults(func=cmd_record)

    mc = sub.add_parser("mic", help=_("cli.cmd.mic"))
    mc.add_argument("--test", type=float, nargs="?", const=3.0, default=0, help=_("cli.opt.mic_test"))
    mc.add_argument("--device", help=_("cli.opt.mic_device"))
    mc.set_defaults(func=cmd_mic)

    il = sub.add_parser("import-library", help=_("cli.cmd.import_library"))
    il.add_argument("source", nargs="?", help=_("cli.opt.import_source"))
    il.add_argument("--apply", action="store_true", help=_("cli.opt.import_apply"))
    il.set_defaults(func=cmd_import_library)

    m = sub.add_parser("minutes", help=_("cli.cmd.minutes"))
    m.add_argument("meeting_id")
    m.add_argument("--output-language", choices=SUPPORTED_OUTPUT_LANGUAGES)
    m.set_defaults(func=cmd_minutes)

    b = sub.add_parser("brief", help=_("cli.cmd.brief"))
    b.add_argument("meeting_id")
    b.add_argument("--play", action="store_true")
    b.add_argument("--regenerate", action="store_true")
    b.set_defaults(func=cmd_brief)

    de = sub.add_parser("demo", help=_("cli.cmd.demo"))
    de.add_argument("--fast", action="store_true", help=_("cli.opt.fast"))
    de.add_argument("--force", action="store_true", help=_("cli.opt.force"))
    de.add_argument("--output-language", choices=SUPPORTED_OUTPUT_LANGUAGES)
    de.set_defaults(func=cmd_demo)

    sh = sub.add_parser("show", help=_("cli.cmd.show"))
    sh.add_argument("meeting_id")
    sh.set_defaults(func=cmd_show)

    ls = sub.add_parser("list", help=_("cli.cmd.list"))
    ls.add_argument("--no-tests", action="store_true")
    ls.set_defaults(func=cmd_list)

    a = sub.add_parser("ask", help=_("cli.cmd.ask"))
    a.add_argument("meeting_id")
    a.add_argument("question", nargs="?", default="")
    a.add_argument("--speak", action="store_true")
    a.add_argument("--voice", action="store_true", help=_("cli.opt.voice"))
    a.set_defaults(func=cmd_ask)

    e = sub.add_parser("export", help=_("cli.cmd.export"))
    e.add_argument("meeting_id")
    e.add_argument("--format", "-f", default="pdf", choices=["md", "txt", "whatsapp", "json", "docx", "pdf", "ogg"])
    e.add_argument("--output", "-o")
    e.set_defaults(func=cmd_export)

    rn = sub.add_parser("rename", help=_("cli.cmd.rename"))
    rn.add_argument("meeting_id")
    rn.add_argument("title")
    rn.set_defaults(func=cmd_rename)

    sp = sub.add_parser("speakers", help=_("cli.cmd.speakers"))
    sp.add_argument("meeting_id")
    sp.add_argument("pairs", nargs="+")
    sp.set_defaults(func=cmd_speakers)

    dl = sub.add_parser("delete", help=_("cli.cmd.delete"))
    dl.add_argument("meeting_id")
    dl.set_defaults(func=cmd_delete)

    ev = sub.add_parser("eval", help=_("cli.cmd.eval"))
    ev.add_argument("--mode", default="auto", choices=["auto", "llm", "rules"])
    ev.add_argument("--runs", type=int, default=1)
    ev.add_argument("--gold-dir")
    ev.add_argument("--only", nargs="*")
    ev.add_argument("--prompts", nargs="+", metavar="VERSION", type=_prompt_version, help=_("cli.opt.eval_prompts"))
    ev.add_argument("--review-sheet", metavar="NAME", help=_("cli.opt.eval_review_sheet"))
    ev.add_argument("--mark-verified", metavar="NAME", help=_("cli.opt.eval_mark_verified"))
    ev.add_argument("--by", help=_("cli.opt.eval_by"))
    ev.add_argument("--note")
    ev.set_defaults(func=cmd_eval)

    ri = sub.add_parser("reindex", help=_("cli.cmd.reindex"))
    ri.set_defaults(func=cmd_reindex)

    u = sub.add_parser("ui", help=_("cli.cmd.ui"))
    u.add_argument("--host")
    u.add_argument("--port", type=int)
    u.add_argument("--open", action="store_true", help=_("cli.opt.open"))
    u.add_argument("--classic", action="store_true", help=argparse.SUPPRESS)
    u.set_defaults(func=cmd_ui)
    return p


def _early_language(argv: list[str]) -> None:
    """UI language before argparse runs (its help texts are translated too)."""
    for i, arg in enumerate(argv):
        if arg == "--lang" and i + 1 < len(argv):
            i18n.set_ui_language(argv[i + 1], force=True)
        elif arg.startswith("--lang="):
            i18n.set_ui_language(arg.split("=", 1)[1], force=True)
    try:
        i18n.set_ui_language(get_settings().app.ui_language)
    except Exception:  # noqa: BLE001 - a bad config.toml is reported below
        pass


def main(argv: list[str] | None = None) -> int:
    utf8_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    _early_language(argv)
    parser = build_parser()
    args = parser.parse_args(argv)
    setup_logging(args.debug)
    try:
        get_settings()
        return int(args.func(args) or 0)
    except ConfigError as exc:
        print(f"{BAD} " + _("cli.config_error", error=exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n" + _("cli.interrupted"), file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - readable message instead of a traceback
        if args.debug:
            raise
        text = exc.localized() if isinstance(exc, i18n.LocalizedError) else str(exc)
        print(f"{BAD} {type(exc).__name__}: {text}", file=sys.stderr)
        print(_("cli.rerun_debug"), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
