import { useEffect, useRef, useState } from "react";
import { ArrowRight, AudioLines, Check, FileAudio, FlaskConical, Loader2, Mic, MicOff, Square, Trash2, UploadCloud, X } from "lucide-react";

import { api, formatTimestamp } from "../api.js";
import { useI18n } from "../i18n.jsx";
import SpotlightCard from "../reactbits/SpotlightCard.jsx";
import { isActive, useJobs } from "../jobs.jsx";
import { Badge, ConfirmDialog, Eyebrow, Waveform } from "./common.jsx";
import JobProgress from "./JobProgress.jsx";

const MODES = [
  { id: "record", icon: Mic },
  { id: "upload", icon: UploadCloud },
  { id: "demo", icon: FlaskConical },
];
// Same list as the server (audio.SUPPORTED_EXTENSIONS).
export const ACCEPTED = [".wav", ".mp3", ".m4a", ".ogg", ".oga", ".opus", ".webm", ".flac", ".aac", ".mp4", ".mkv", ".wma"];
const OUTPUT_LANGUAGES = ["fr", "en", "ar"];
const SPOKEN_LANGUAGES = ["auto", "fr", "en", "aeb", "ar"];

function extensionOf(name) {
  const i = (name || "").lastIndexOf(".");
  return i >= 0 ? name.slice(i).toLowerCase() : "";
}

export function liveErrorText(t, error) {
  if (!error) return "";
  const key = `ui.live.err.${error}`;
  const text = t(key);
  return text === key ? error : text;
}

export function useMicrophones(active) {
  const [devices, setDevices] = useState([]);
  useEffect(() => {
    if (!navigator.mediaDevices?.enumerateDevices) return undefined;
    let alive = true;
    const load = () =>
      navigator.mediaDevices
        .enumerateDevices()
        .then((list) => alive && setDevices(list.filter((d) => d.kind === "audioinput")))
        .catch(() => {});
    load();
    navigator.mediaDevices.addEventListener?.("devicechange", load);
    return () => {
      alive = false;
      navigator.mediaDevices.removeEventListener?.("devicechange", load);
    };
  }, [active]);
  return devices;
}

export default function Workspace({ status, starting, live, theme, onProcess, onDemo, onToast }) {
  const { t, formatDuration, formatSize, languageName } = useI18n();
  const [mode, setMode] = useState(live.recording || live.finalizing ? "record" : "upload");
  const [file, setFile] = useState(null);
  const [fileInfo, setFileInfo] = useState(null);
  const [audioUrl, setAudioUrl] = useState(null);
  const [dragging, setDragging] = useState(false);
  const [formError, setFormError] = useState("");
  const [title, setTitle] = useState("");
  const [glossary, setGlossary] = useState("");
  const [agenda, setAgenda] = useState("");
  const [language, setLanguage] = useState(status?.asr_language || "auto");
  const [outputLanguage, setOutputLanguage] = useState(status?.output_language || "fr");
  const [autoMinutes, setAutoMinutes] = useState(status?.preferences?.auto_minutes ?? true);
  const [speakerLabels, setSpeakerLabels] = useState(Boolean(status?.diarize));
  const [models, setModels] = useState(null);
  const [asrModel, setAsrModel] = useState("");
  const [micId, setMicId] = useState(() => {
    try {
      return localStorage.getItem("katib-mic") || "";
    } catch {
      return "";
    }
  });
  const inputRef = useRef(null);
  const objectUrlRef = useRef(null);
  const captionScrollRef = useRef(null);
  const autoTitle = useRef("");
  const languageSyncedRef = useRef(false);
  const [discarding, setDiscarding] = useState(false);
  const { ofKind, cancel, dismiss } = useJobs();
  const demoJob = ofKind("demo");
  const mics = useMicrophones(live.recording);

  useEffect(() => () => objectUrlRef.current && URL.revokeObjectURL(objectUrlRef.current), []);

  useEffect(() => {
    api
      .whisperModels()
      .then((data) => {
        setModels(data);
        setAsrModel((current) => current || data.default);
      })
      .catch(() => setModels(null));
  }, []);

  // The configured languages arrive with /api/health after the first render.
  useEffect(() => {
    if (languageSyncedRef.current || !status?.asr_language) return;
    languageSyncedRef.current = true;
    setLanguage(status.asr_language);
    if (status.output_language) setOutputLanguage(status.output_language);
    setSpeakerLabels(Boolean(status.diarize));
    if (typeof status.preferences?.auto_minutes === "boolean") setAutoMinutes(status.preferences.auto_minutes);
  }, [status?.asr_language, status?.output_language]);
  const voicesReady = status?.diarize_method !== "none";

  useEffect(() => {
    const node = captionScrollRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [live.segments.length, live.draft.length]);

  const releaseFile = () => {
    if (objectUrlRef.current) {
      URL.revokeObjectURL(objectUrlRef.current);
      objectUrlRef.current = null;
    }
    setAudioUrl(null);
    setFile(null);
    setFileInfo(null);
  };

  const selectFiles = (files) => {
    selectFile(files?.[0]);
    if (files?.length > 1) onToast({ type: "info", message: t("ui.upload.one_at_a_time", { name: files[0].name }) });
  };

  const selectFile = (next) => {
    if (!next) return;
    if (objectUrlRef.current) URL.revokeObjectURL(objectUrlRef.current);
    const ext = extensionOf(next.name);
    const url = URL.createObjectURL(next);
    objectUrlRef.current = url;
    setAudioUrl(url);
    setFile(next);
    setMode("upload");
    setFileInfo({ ext, supported: ACCEPTED.includes(ext), duration: null, readable: null });
    setFormError(ACCEPTED.includes(ext) ? "" : t("err.unsupported_format", { ext: ext || "?" }));
    // Duration from the browser's own decoder (the server measures it again after conversion).
    const probe = new Audio();
    probe.preload = "metadata";
    probe.onloadedmetadata = () =>
      setFileInfo((info) => info && { ...info, duration: Number.isFinite(probe.duration) ? probe.duration : null, readable: true });
    probe.onerror = () => setFileInfo((info) => info && { ...info, readable: false });
    probe.src = url;
    const name = next.name.replace(/\.[^.]+$/, "");
    // Follow the file, unless the title was typed by hand.
    setTitle((current) => (!current.trim() || current === autoTitle.current ? name : current));
    autoTitle.current = name;
  };

  const onDrop = (event) => {
    event.preventDefault();
    setDragging(false);
    selectFiles(event.dataTransfer.files);
  };

  const beginLive = () => {
    setFormError("");
    live.start({
      title: title.trim(), // without a title, the server writes the date and time
      glossary: glossary.trim(),
      agenda: agenda.trim(),
      language,
      output_language: outputLanguage,
      diarize: speakerLabels,
      auto_minutes: autoMinutes,
      deviceId: micId,
    });
  };

  const submit = (event) => {
    event.preventDefault();
    if (starting) return;
    if (mode === "demo") return onDemo();
    if (mode === "record") return live.recording ? live.stop() : beginLive();
    if (!file) return setFormError(t("ui.form.pick_first"));
    if (fileInfo && !fileInfo.supported) return setFormError(t("err.unsupported_format", { ext: fileInfo.ext || "?" }));
    const form = new FormData();
    form.append("file", file);
    form.append("title", title.trim());
    if (glossary.trim()) form.append("glossary", glossary.trim());
    if (agenda.trim()) form.append("agenda", agenda.trim());
    form.append("language", language);
    form.append("output_language", outputLanguage);
    form.append("diarize", speakerLabels ? "true" : "false");
    form.append("auto_minutes", autoMinutes ? "true" : "false");
    if (asrModel && models && asrModel !== models.default) form.append("asr_model", asrModel);
    onProcess(form);
  };

  const liveError = liveErrorText(t, live.error) || formError;
  const installed = (models?.models || []).filter((m) => m.installed || m.name === models.default);

  return (
    <section className="workspace-section" id="workspace">
      <div className="shell">
        <div className="workspace-heading">
          <div>
            <Eyebrow>{t("ui.workspace.kicker")}</Eyebrow>
            <h2 className="section-title">{t("ui.nav.new")}</h2>
            <p className="section-description">{t("ui.workspace.intro")}</p>
          </div>
          <div className="pipeline-chips" aria-label={t("ui.status.models")}>
            {/* Only what is missing: the header already says when everything is ready. */}
            {status && !status.unreachable
              ? [!status.asr_ready && "asr_off", !status.llm_ready && "llm_off", !status.tts_ready && status.tts_enabled && "tts_off"].filter(Boolean).map((key) => (
                  <a key={key} className="pipe-chip is-off" href="#/settings" title={t(`ui.status.${key}_hint`)}>
                    <span className="pipe-dot" />
                    {t(`ui.status.${key}`)}
                  </a>
                ))
              : null}
          </div>
        </div>

        <SpotlightCard
          className="workspace-card"
          theme={theme === "light" ? "light" : "dark"}
          spotlightColor="#ef4444"
          intensity={0.08}
          borderGlow={0.18}
          softness={0.85}
          spotlightSize={360}
          style={{ "--spotlight-card-border": "var(--line)", "--spotlight-card-shadow": "0 30px 80px -50px rgba(0,0,0,0.15)" }}
        >
          <div className="workspace-bar">
            <span className="workspace-bar-label">
              <AudioLines size={15} />
              {t("ui.workspace.bar")}
            </span>
            <span className="workspace-bar-note">{t("ui.workspace.languages")}</span>
          </div>

          {demoJob ? (
            <JobProgress
              job={demoJob}
              title={t("ui.mode.demo")}
              onDismiss={() => dismiss(demoJob.id)}
              onCancel={isActive(demoJob) ? () => cancel(demoJob.id).catch((error) => onToast({ type: "error", message: error.message })) : undefined}
            />
          ) : (
            <form className="workspace-form" onSubmit={submit}>
              <div className="mode-tabs" role="tablist" aria-label={t("ui.workspace.source")}>
                {MODES.map(({ id, icon: Icon }) => (
                  <button key={id} type="button" role="tab" aria-selected={mode === id} className={`mode-tab${mode === id ? " is-active" : ""}`} onClick={() => setMode(id)} disabled={(live.recording || live.finalizing) && id !== "record"}>
                    <Icon size={15} />
                    {t(`ui.mode.${id}`)}
                  </button>
                ))}
              </div>

              <div className="mode-body" role="tabpanel">
                {mode === "upload" ? (
                  <>
                    {file ? (
                      <div className="file-preview">
                        <div className="file-row">
                          <span className="file-icon">
                            <FileAudio size={17} />
                          </span>
                          <div className="file-copy">
                            <strong>{file.name}</strong>
                            <span>{t("ui.upload.stays_local")}</span>
                          </div>
                          <Badge tone={fileInfo?.supported ? "red" : "warn"}>{fileInfo?.supported ? t("ui.upload.ready") : t("ui.upload.unsupported")}</Badge>
                          <button type="button" className="icon-button" onClick={releaseFile} aria-label={t("ui.upload.remove")}>
                            <X size={15} />
                          </button>
                        </div>
                        <dl className="file-facts">
                          <div>
                            <dt>{t("ui.upload.size")}</dt>
                            <dd>{formatSize(file.size / 1e6)}</dd>
                          </div>
                          <div>
                            <dt>{t("ui.upload.format")}</dt>
                            <dd>{(fileInfo?.ext || "?").replace(".", "").toUpperCase()}</dd>
                          </div>
                          <div>
                            <dt>{t("ui.upload.duration")}</dt>
                            <dd>
                              {fileInfo?.duration
                                ? formatDuration(fileInfo.duration)
                                : fileInfo?.readable === false
                                  ? t("ui.upload.duration_server")
                                  : "…"}
                            </dd>
                          </div>
                        </dl>
                        {fileInfo?.readable !== false ? <audio className="audio-native" src={audioUrl} controls preload="metadata" /> : null}
                      </div>
                    ) : (
                      <div
                        className={`dropzone${dragging ? " is-dragging" : ""}`}
                        onDragEnter={(e) => {
                          e.preventDefault();
                          setDragging(true);
                        }}
                        onDragOver={(e) => e.preventDefault()}
                        onDragLeave={(e) => {
                          if (!e.currentTarget.contains(e.relatedTarget)) setDragging(false);
                        }}
                        onDrop={onDrop}
                      >
                        <span className="dropzone-icon">
                          <UploadCloud size={22} />
                        </span>
                        <h3>{t("ui.upload.drop")}</h3>
                        <p>{t("ui.upload.formats", { list: ACCEPTED.map((e) => e.slice(1).toUpperCase()).join(", ") })}</p>
                        <button type="button" className="btn btn-secondary btn-small" onClick={() => inputRef.current?.click()}>
                          {t("ui.upload.choose")}
                        </button>
                        <input ref={inputRef} type="file" accept={`audio/*,video/*,${ACCEPTED.join(",")}`} onChange={(e) => {
                          selectFiles(e.target.files);
                          e.target.value = "";
                        }} hidden />
                      </div>
                    )}
                    {formError ? <p className="inline-error">{formError}</p> : null}
                  </>
                ) : null}

                {mode === "record" ? (
                  live.finalizing ? (
                    <p className="page-loading" role="status">
                      <Loader2 size={15} className="spin" /> {t("ui.live.saving")}
                    </p>
                  ) : live.recording ? (
                    <div className="live-panel" aria-live="polite">
                      <div className="live-head">
                        <span className="live-badge">
                          <span className="rec-dot" aria-hidden="true" />
                          {t("ui.live.badge")}
                        </span>
                        <span className="live-timer">{formatTimestamp(Math.round(live.elapsedS))}</span>
                        <span className="live-phase">
                          {live.phase === "warming up" ? t("ui.live.loading") : live.phase === "no-captions" ? t("ui.live.no_captions") : live.phase === "paused" ? t("ui.live.paused") : t("ui.live.captions")}
                        </span>
                        <button type="button" className="btn btn-quiet btn-small" onClick={() => setDiscarding(true)}>
                          <Trash2 size={12} />
                          {t("ui.live.discard")}
                        </button>
                        <button type="button" className="btn btn-primary btn-small" onClick={() => live.stop()}>
                          <Square size={12} fill="currentColor" />
                          {t("ui.live.stop")}
                        </button>
                      </div>
                      <div className="live-level" aria-hidden="true">
                        <span style={{ width: `${Math.round(live.level * 100)}%` }} />
                      </div>
                      {live.silent ? (
                        <p className="inline-warning">
                          <MicOff size={14} /> {t("ui.live.silent")}
                        </p>
                      ) : null}
                      <div className="caption-scroll" ref={captionScrollRef}>
                        {live.segments.length || live.draft.length ? (
                          <>
                            {live.segments.map((seg) => (
                              <p key={`c-${seg.t_start}-${seg.t_end}`} className="caption-line">
                                <span className="caption-time">{formatTimestamp(seg.t_start)}</span>
                                <span>{seg.text}</span>
                              </p>
                            ))}
                            {live.draft.length ? (
                              <p className="caption-line is-draft" title={t("ui.live.draft_hint")}>
                                <span className="caption-time">{formatTimestamp(live.draft[0]?.t_start)}</span>
                                <span>{live.draft.map((seg) => seg.text).join(" ")}</span>
                              </p>
                            ) : null}
                          </>
                        ) : (
                          <p className="caption-empty">{live.phase === "warming up" ? t("ui.live.loading_long") : t("ui.live.speak")}</p>
                        )}
                      </div>
                      {live.error ? <p className="inline-warning">{liveErrorText(t, live.error)}</p> : null}
                      <p className="live-note">{t("ui.live.note")}</p>
                    </div>
                  ) : (
                    <div className="record-panel">
                      <button type="button" className="record-button" onClick={beginLive} aria-label={t("ui.live.start")}>
                        <Mic size={24} />
                      </button>
                      <h3>{t("ui.live.title")}</h3>
                      <p className="record-caption">{t("ui.live.caption")}</p>
                      {mics.length > 1 ? (
                        <label className="field mic-select">
                          <span>{t("ui.mic.device")}</span>
                          <select
                            value={micId}
                            onChange={(e) => {
                              setMicId(e.target.value);
                              try {
                                localStorage.setItem("katib-mic", e.target.value);
                              } catch {
                                // ignore
                              }
                            }}
                          >
                            <option value="">{t("ui.mic.default")}</option>
                            {mics.map((d, i) => (
                              <option key={d.deviceId || i} value={d.deviceId}>
                                {d.label || t("ui.mic.unnamed", { n: i + 1 })}
                              </option>
                            ))}
                          </select>
                        </label>
                      ) : null}
                      {liveError ? <p className="inline-error">{liveError}</p> : null}
                    </div>
                  )
                ) : null}

                {mode === "demo" ? (
                  <div className="demo-panel">
                    <div className="demo-copy">
                      <span className="demo-tag">
                        <FlaskConical size={12} />
                        {t("ui.demo.tag")}
                      </span>
                      <h3>{t("ui.demo.title")}</h3>
                      <p>{t("ui.demo.text")}</p>
                      <ul className="demo-list">
                        <li>
                          <Check size={13} /> {t("ui.demo.p1")}
                        </li>
                        <li>
                          <Check size={13} /> {t("ui.demo.p2")}
                        </li>
                        <li>
                          <Check size={13} /> {t("ui.demo.p3")}
                        </li>
                      </ul>
                    </div>
                    <div className="demo-visual">
                      <span className="demo-visual-label">fake_meeting.wav</span>
                      <Waveform bars={30} />
                      <div className="demo-visual-meta">
                        <span>00:00</span>
                        <span>01:19</span>
                      </div>
                    </div>
                  </div>
                ) : null}
              </div>

              {mode !== "demo" && !live.recording && !live.finalizing ? (
                <details className="context-details" open>
                  <summary>
                    <span>{t("ui.form.processing")}</span>
                    <span className="context-hint">{t("ui.form.settings_hint")}</span>
                  </summary>
                  <div className="context-grid">
                    <label className="field field-wide">
                      <span>{t("ui.form.title")}</span>
                      <input type="text" value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t("ui.form.title_placeholder")} maxLength={160} />
                    </label>
                    <label className="field">
                      <span>{t("ui.form.spoken_language")}</span>
                      <select value={language} onChange={(e) => setLanguage(e.target.value)}>
                        {SPOKEN_LANGUAGES.map((id) => (
                          <option key={id} value={id}>
                            {t(`ui.spoken.${id}`)}
                          </option>
                        ))}
                      </select>
                      <p className="form-note">{t("ui.form.spoken_note")}</p>
                    </label>
                    <label className="field">
                      <span>{t("ui.form.output_language")}</span>
                      <select value={outputLanguage} onChange={(e) => setOutputLanguage(e.target.value)}>
                        {OUTPUT_LANGUAGES.map((id) => (
                          <option key={id} value={id}>
                            {languageName(id)}
                            {id === "ar" ? ` (${t("ui.form.text_only")})` : ""}
                          </option>
                        ))}
                      </select>
                      <p className="form-note">{t("ui.form.output_note")}</p>
                    </label>
                    {mode === "upload" && models ? (
                      <label className="field field-wide">
                        <span>{t("ui.form.whisper_model")}</span>
                        <select value={asrModel} onChange={(e) => setAsrModel(e.target.value)}>
                          {installed.map((m) => (
                            <option key={m.name} value={m.name}>
                              {m.name} · {t(`ui.profile.${m.profile}`)} · {formatSize(m.size_mb)}
                              {m.name === models.default ? ` · ${t("ui.form.default")}` : ""}
                            </option>
                          ))}
                        </select>
                        <p className="form-note">{t("ui.form.whisper_note")}</p>
                      </label>
                    ) : null}
                    <label className="field field-wide toggle-field">
                      <span>{t("ui.form.diarize")}</span>
                      <button type="button" className={`btn btn-small ${speakerLabels && voicesReady ? "btn-primary" : "btn-quiet"}`} onClick={() => setSpeakerLabels(!speakerLabels)} aria-pressed={speakerLabels && voicesReady} disabled={!voicesReady}>
                        {speakerLabels && voicesReady ? t("ui.common.on") : t("ui.common.off")}
                      </button>
                    </label>
                    <p className="form-note field-wide">
                      {t("ui.form.diarize_note")}{" "}
                      {voicesReady ? null : (
                        <a className="inline-link" href="#/settings">
                          {t("ui.form.diarize_unavailable")}
                        </a>
                      )}
                    </p>
                    <label className="field field-wide toggle-field">
                      <span>{t("ui.form.auto_minutes")}</span>
                      <button type="button" className={`btn btn-small ${autoMinutes ? "btn-primary" : "btn-quiet"}`} onClick={() => setAutoMinutes(!autoMinutes)} aria-pressed={autoMinutes}>
                        {autoMinutes ? t("ui.form.auto_yes") : t("ui.form.auto_no")}
                      </button>
                    </label>
                  </div>
                </details>
              ) : null}

              {mode !== "demo" && !live.recording && !live.finalizing ? (
                <details className="context-details">
                  <summary>
                    <span>{t("ui.form.context")}</span>
                    <span className="context-hint">{t("ui.form.optional")}</span>
                  </summary>
                  <div className="context-grid">
                    <label className="field">
                      <span>{t("ui.form.glossary")}</span>
                      <textarea rows={3} value={glossary} onChange={(e) => setGlossary(e.target.value)} placeholder={t("ui.form.glossary_placeholder")} />
                      <p className="form-note">{t("ui.form.glossary_note")}</p>
                    </label>
                    <label className="field">
                      <span>{t("ui.form.agenda")}</span>
                      <textarea rows={3} value={agenda} onChange={(e) => setAgenda(e.target.value)} placeholder={t("ui.form.agenda_placeholder")} />
                    </label>
                  </div>
                </details>
              ) : null}

              <div className="form-actions">
                <p className="form-note">
                  {mode === "demo"
                    ? t("ui.form.foot_demo")
                    : mode === "record"
                      ? autoMinutes
                        ? t("ui.form.foot_record_minutes")
                        : t("ui.form.foot_record_only")
                      : file
                        ? autoMinutes
                          ? t("ui.form.foot_upload_minutes")
                          : t("ui.form.foot_upload_only")
                        : t("ui.form.pick_first")}
                </p>
{live.recording || live.finalizing ? null : (
                <button type="submit" className="btn btn-primary" disabled={Boolean(starting) || live.finalizing || (mode === "upload" && (!file || (fileInfo && !fileInfo.supported)))}>
                  {starting ? starting : mode === "demo" ? t("ui.form.run_demo") : mode === "record" ? t("ui.live.start") : t("ui.form.process")}
                  <ArrowRight size={16} />
                </button>
                )}
              </div>
            </form>
          )}
        </SpotlightCard>

        <p className="workspace-footnote">{t("ui.workspace.footnote")}</p>
        {discarding ? (
          <ConfirmDialog
            title={t("ui.live.discard_title")}
            text={t("ui.live.discard_text")}
            confirmLabel={t("ui.live.discard")}
            danger
            onConfirm={live.cancel}
            onClose={() => setDiscarding(false)}
          />
        ) : null}
      </div>
    </section>
  );
}
