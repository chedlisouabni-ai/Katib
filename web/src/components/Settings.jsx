import { useEffect, useRef, useState } from "react";
import { BookText, Check, Download, FolderInput, Globe, HardDrive, Loader2, Mic, MicOff, Play, SlidersHorizontal, Square, Volume2 } from "lucide-react";

import { api } from "../api.js";
import { UI_LANGUAGES, useI18n } from "../i18n.jsx";
import { isActive, useJobs } from "../jobs.jsx";
import { Badge, SectionHead } from "./common.jsx";
import JobProgress from "./JobProgress.jsx";
import { useMicrophones } from "./Workspace.jsx";

/** The last job of a kind, and a callback each time one of them ends. */
function useJobOf(kind, onEnd) {
  const jobs = useJobs();
  const job = jobs.ofKind(kind);
  const last = useRef(null);
  useEffect(() => {
    if (isActive(job)) last.current = job.id;
    else if (last.current) {
      last.current = null;
      onEnd();
    }
  }, [job?.id, job?.status]);
  return { job, jobs, running: isActive(job) };
}

export default function Settings({ status, onStatus, onToast, onLibraryChanged }) {
  const { t } = useI18n();
  // One change at a time, saved at once by the server and used from the next processing on.
  const save = async (changes) => {
    try {
      await api.savePreferences(changes);
      await onStatus();
      onToast({ type: "info", message: t("ui.settings.saved") });
      return true;
    } catch (error) {
      onToast({ type: "error", message: error.message });
      return false;
    }
  };
  return (
    <section className="settings-section">
      <div className="shell">
        <SectionHead eyebrow={t("ui.nav.settings")} title={t("ui.settings.title")} description={t("ui.settings.intro")} />
        <div className="settings-grid">
          <LanguageCard />
          <MicTestCard />
          <DefaultsCard status={status} save={save} />
          <VoiceCard status={status} save={save} onToast={onToast} />
          <ModelsCard onToast={onToast} save={save} />
          <GlossaryCard onToast={onToast} />
          <ImportLibraryCard onToast={onToast} onLibraryChanged={onLibraryChanged} />
        </div>
      </div>
    </section>
  );
}

function LanguageCard() {
  const { t, lang, setLang } = useI18n();
  return (
    <div className="side-card settings-card">
      <span className="side-kicker">
        <Globe size={13} /> {t("ui.settings.language")}
      </span>
      <div className="segmented" role="radiogroup" aria-label={t("ui.settings.language")}>
        {UI_LANGUAGES.map((l) => (
          <button key={l.id} type="button" role="radio" aria-checked={lang === l.id} className={lang === l.id ? "is-active" : ""} onClick={() => setLang(l.id)}>
            {l.label}
          </button>
        ))}
      </div>
      <p className="form-note">{t("ui.settings.language_note")}</p>
    </div>
  );
}

const SPOKEN = ["auto", "fr", "en", "aeb", "ar"];

function Toggle({ label, value, disabled, onChange }) {
  const { t } = useI18n();
  return (
    <label className="field toggle-field">
      <span>{label}</span>
      <button type="button" className={`btn btn-small ${value ? "btn-primary" : "btn-quiet"}`} onClick={() => onChange(!value)} aria-pressed={value} disabled={disabled}>
        {value ? t("ui.common.on") : t("ui.common.off")}
      </button>
    </label>
  );
}

/** What a new meeting starts with. Each meeting can still choose otherwise. */
function DefaultsCard({ status, save }) {
  const { t, languageName } = useI18n();
  if (!status) return null;
  const ready = status.diarize_method !== "none";
  return (
    <div className="side-card settings-card">
      <span className="side-kicker">
        <SlidersHorizontal size={13} /> {t("ui.settings.defaults")}
      </span>
      <p className="form-note">{t("ui.settings.defaults_note")}</p>
      <label className="field">
        <span>{t("ui.form.spoken_language")}</span>
        <select value={status.asr_language} onChange={(e) => save({ language: e.target.value })}>
          {SPOKEN.map((id) => (
            <option key={id} value={id}>
              {t(`ui.spoken.${id}`)}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>{t("ui.form.output_language")}</span>
        <select value={status.output_language} onChange={(e) => save({ output_language: e.target.value })}>
          {status.output_languages.map((id) => (
            <option key={id} value={id}>
              {languageName(id)}
              {id === "ar" ? ` (${t("ui.form.text_only")})` : ""}
            </option>
          ))}
        </select>
      </label>
      <Toggle label={t("ui.form.auto_minutes")} value={status.preferences.auto_minutes ?? true} onChange={(v) => save({ auto_minutes: v })} />
      <Toggle label={t("ui.form.diarize")} value={status.diarize && ready} disabled={!ready} onChange={(v) => save({ diarize: v })} />
      {ready ? null : <p className="form-note">{t("ui.settings.voice_model_below")}</p>}
    </div>
  );
}

/** The voice that reads the summaries and the answers. */
function VoiceCard({ status, save, onToast }) {
  const { t } = useI18n();
  const [speed, setSpeed] = useState(null);
  const [playing, setPlaying] = useState("");
  const audio = useRef(null);
  useEffect(() => () => audio.current?.pause(), []);
  if (!status) return null;
  const shownSpeed = speed ?? status.speed;
  const off = !status.tts_enabled;
  const listen = async (voice) => {
    audio.current?.pause();
    setPlaying(voice);
    try {
      const url = await api.previewVoice(voice, shownSpeed);
      const player = new Audio(url);
      audio.current = player;
      const end = () => {
        URL.revokeObjectURL(url);
        setPlaying("");
      };
      player.onended = end;
      player.onpause = end;
      player.onerror = end;
      await player.play();
    } catch (error) {
      setPlaying("");
      if (error.name !== "AbortError") onToast({ type: "error", message: error.message });
    }
  };
  const row = (label, key, lang) => (
    <div className="field">
      <span>{label}</span>
      <div className="voice-row">
        <select value={status[key]} onChange={(e) => save({ [key]: e.target.value })} disabled={off} aria-label={label}>
          {status.tts_voices
            .filter((v) => (v.lang === "fr") === (lang === "fr"))
            .map((v) => (
              <option key={v.id} value={v.id}>
                {v.name}
              </option>
            ))}
        </select>
        <button type="button" className="btn btn-quiet btn-small" onClick={() => listen(status[key])} disabled={off || !status.tts_ready || Boolean(playing)}>
          {playing === status[key] ? <Loader2 size={13} className="spin" /> : <Play size={13} />}
          {t("ui.voice.listen")}
        </button>
      </div>
    </div>
  );
  return (
    <div className="side-card settings-card">
      <span className="side-kicker">
        <Volume2 size={13} /> {t("ui.voice.title")}
      </span>
      <Toggle label={t("ui.voice.enabled")} value={!off} onChange={(v) => save({ tts: v })} />
      {row(t("ui.voice.fr"), "voice_fr", "fr")}
      {row(t("ui.voice.en"), "voice", "en")}
      <label className="field">
        <span>
          {t("ui.voice.speed")} : {shownSpeed.toFixed(2)}×
        </span>
        <input
          type="range"
          min="0.7"
          max="1.4"
          step="0.05"
          value={shownSpeed}
          disabled={off}
          onChange={(e) => setSpeed(Number(e.target.value))}
          onPointerUp={(e) => save({ speed: Number(e.currentTarget.value) })}
          onKeyUp={(e) => save({ speed: Number(e.currentTarget.value) })}
        />
      </label>
      {off || status.tts_ready ? null : <p className="inline-warning">{status.tts_detail}</p>}
      <p className="form-note">{t("ui.voice.note")}</p>
    </div>
  );
}

function ModelsCard({ onToast, save }) {
  const { t, formatSize } = useI18n();
  const [data, setData] = useState(null);
  const [error, setError] = useState("");

  const load = () =>
    api
      .whisperModels()
      .then((value) => {
        setData(value);
        setError("");
      })
      .catch((e) => setError(e.message));
  const { job, jobs, running } = useJobOf("download_model", load);
  useEffect(() => {
    load();
  }, []);

  const download = async (name) => {
    try {
      const { job_id } = name === "voice" ? await api.downloadVoice() : await api.downloadWhisper(name);
      if (job) jobs.dismiss(job.id);
      jobs.follow({ id: job_id, kind: "download_model" });
    } catch (e) {
      onToast?.({ type: "error", message: e.message });
    }
  };
  const choose = async (name) => {
    if (await save({ asr_model: name })) load();
  };

  return (
    <div className="side-card settings-card settings-wide">
      <span className="side-kicker">
        <HardDrive size={13} /> {t("ui.models.title")}
      </span>
      <p className="form-note">{t("ui.models.intro")}</p>
      {error ? <p className="inline-error">{error}</p> : null}
      {data ? (
        <table className="model-table">
          <thead>
            <tr>
              <th>{t("ui.models.name")}</th>
              <th>{t("ui.models.profile")}</th>
              <th>{t("ui.models.download_size")}</th>
              <th>{t("ui.models.vram")}</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {data.models.map((m) => (
              <tr key={m.name}>
                <td>
                  <strong>{m.name}</strong> {m.name === data.default ? <Badge>{t("ui.form.default")}</Badge> : null}
                  {(data.loaded || []).includes(m.name) ? <Badge tone="red">{t("ui.model_state.loaded")}</Badge> : null}
                </td>
                <td>{t(`ui.profile.${m.profile}`)}</td>
                <td>{formatSize(m.size_mb)}</td>
                <td>{m.vram_mb ? `≈ ${formatSize(m.vram_mb)}` : "—"}</td>
                <td className="model-action">
                  {m.installed ? (
                    m.name === data.default ? (
                      <span className="model-installed">
                        <Check size={13} /> {t("ui.models.installed")}
                      </span>
                    ) : (
                      <button type="button" className="btn btn-quiet btn-small" onClick={() => choose(m.name)}>
                        {t("ui.models.use")}
                      </button>
                    )
                  ) : (
                    <button type="button" className="btn btn-quiet btn-small" disabled={running} onClick={() => download(m.name)}>
                      <Download size={13} /> {t("ui.models.download", { size: formatSize(m.size_mb) })}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      <p className="form-note">{t("ui.models.default_note")}</p>
      {data?.voice ? (
        <div className="voice-model">
          <strong>{t("ui.models.voice_title")}</strong>
          <p className="form-note">{t("ui.models.voice_intro", { name: data.voice.name })}</p>
          {data.voice.installed ? (
            <span className="model-installed">
              <Check size={13} /> {t("ui.models.installed")} · {t(data.voice.enabled ? "ui.models.voice_on" : "ui.models.voice_off")}
            </span>
          ) : (
            <button type="button" className="btn btn-quiet btn-small" disabled={running} onClick={() => download("voice")}>
              <Download size={13} /> {t("ui.models.download", { size: formatSize(data.voice.size_mb) })}
            </button>
          )}
        </div>
      ) : null}
      {job ? (
        <JobProgress
          job={job}
          title={t(`ui.job.kind_${job.kind}`)}
          compact
          onDismiss={() => jobs.dismiss(job.id)}
          onCancel={running ? () => jobs.cancel(job.id).catch((e) => onToast?.({ type: "error", message: e.message })) : undefined}
        />
      ) : null}
    </div>
  );
}

function ImportLibraryCard({ onToast, onLibraryChanged }) {
  const { t, formatDate, formatSize } = useI18n();
  const [path, setPath] = useState("");
  const [plan, setPlan] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const { job, jobs, running } = useJobOf("import_library", () => {
    onLibraryChanged();
    if (path.trim()) preview();
  });

  useEffect(() => {
    api
      .importSources()
      .then((d) => {
        if (d.sources?.length) setPath((p) => p || d.sources[0]);
      })
      .catch(() => {});
  }, []);

  const preview = async () => {
    setBusy(true);
    setError("");
    setPlan(null);
    try {
      setPlan(await api.importPreview(path));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const run = async () => {
    try {
      const { job_id } = await api.importLibrary(path);
      jobs.follow({ id: job_id, kind: "import_library" });
    } catch (e) {
      onToast?.({ type: "error", message: e.message });
    }
  };

  const counts = plan?.counts;
  return (
    <div className="side-card settings-card settings-wide">
      <span className="side-kicker">
        <FolderInput size={13} /> {t("ui.import.title")}
      </span>
      <p className="form-note">{t("ui.import.intro")}</p>
      <div className="import-row">
        <input
          type="text"
          className="import-path"
          value={path}
          onChange={(e) => {
            setPath(e.target.value);
            setPlan(null);
          }}
          placeholder={t("ui.import.placeholder")}
          aria-label={t("ui.import.path")}
          spellCheck={false}
        />
        <button type="button" className="btn btn-quiet btn-small" onClick={preview} disabled={busy || running || !path.trim()}>
          {busy ? t("ui.import.reading") : t("ui.import.preview")}
        </button>
      </div>
      {error ? <p className="inline-error">{error}</p> : null}
      {plan ? (
        <>
          <p className="form-note">
            {t("ui.import.counts", { new: counts.new, duplicate: counts.duplicate, unreadable: counts.unreadable, size: formatSize(plan.size_mb) })}
          </p>
          {plan.candidates.length ? (
            <table className="model-table import-table">
              <thead>
                <tr>
                  <th>{t("ui.library.date")}</th>
                  <th>{t("ui.library.meeting")}</th>
                  <th>{t("ui.import.state")}</th>
                </tr>
              </thead>
              <tbody>
                {plan.candidates.map((c) => (
                  <tr key={c.source} className={c.status === "new" ? "" : "is-muted"}>
                    <td>{c.started_at ? formatDate(c.started_at) : t("ui.common.no_date")}</td>
                    <td>
                      <strong>{c.title}</strong>
                      {c.has_audio ? null : <Badge>{t("ui.import.no_audio")}</Badge>}
                    </td>
                    <td>
                      {c.status === "new"
                        ? t("ui.import.state_new")
                        : c.status === "duplicate"
                          ? t("ui.import.state_duplicate", { id: c.duplicate_of })
                          : t("ui.import.state_unreadable")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="form-note">{t("ui.import.nothing_found")}</p>
          )}
          <div className="settings-actions">
            <span className="form-note">{t("ui.import.safe_note")}</span>
            <button type="button" className="btn btn-primary btn-small" onClick={run} disabled={running || !counts.new}>
              {t("ui.import.apply", { n: counts.new })}
            </button>
          </div>
        </>
      ) : null}
      {job ? (
        <JobProgress
          job={job}
          title={t(`ui.job.kind_${job.kind}`)}
          compact
          onDismiss={() => jobs.dismiss(job.id)}
          onCancel={running ? () => jobs.cancel(job.id).catch((e) => onToast?.({ type: "error", message: e.message })) : undefined}
        />
      ) : null}
    </div>
  );
}

function GlossaryCard({ onToast }) {
  const { t } = useI18n();
  const [text, setText] = useState("");
  const [saved, setSaved] = useState("");
  const [count, setCount] = useState(0);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .getGlossary()
      .then((g) => {
        setText(g.text);
        setSaved(g.text);
        setCount(g.entries);
      })
      .catch(() => {});
  }, []);

  const save = async () => {
    setBusy(true);
    try {
      const g = await api.saveGlossary(text);
      setText(g.text);
      setSaved(g.text);
      setCount(g.entries);
      onToast?.({ type: "info", message: t("ui.glossary.saved", { n: g.entries }) });
    } catch (e) {
      onToast?.({ type: "error", message: e.message });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="side-card settings-card settings-wide">
      <span className="side-kicker">
        <BookText size={13} /> {t("ui.glossary.title")}
      </span>
      <p className="form-note">{t("ui.glossary.intro")}</p>
      <textarea className="glossary-editor" rows={8} value={text} onChange={(e) => setText(e.target.value)} placeholder={t("ui.glossary.placeholder")} spellCheck={false} />
      <div className="settings-actions">
        <span className="form-note">{t("ui.glossary.count", { n: count })}</span>
        <button type="button" className="btn btn-primary btn-small" onClick={save} disabled={busy || text === saved}>
          {busy ? t("ui.common.saving") : t("ui.common.save")}
        </button>
      </div>
    </div>
  );
}

function MicTestCard() {
  const { t } = useI18n();
  const [active, setActive] = useState(false);
  const [level, setLevel] = useState(0);
  const [peak, setPeak] = useState(0);
  const [silent, setSilent] = useState(false);
  const [error, setError] = useState("");
  const [deviceId, setDeviceId] = useState(() => {
    try {
      return localStorage.getItem("katib-mic") || "";
    } catch {
      return "";
    }
  });
  const mics = useMicrophones(active);
  const refs = useRef({});

  const stop = () => {
    const r = refs.current;
    window.cancelAnimationFrame(r.frame);
    r.stream?.getTracks().forEach((track) => track.stop());
    r.context?.close().catch(() => {});
    refs.current = {};
    setActive(false);
    setLevel(0);
  };
  useEffect(() => stop, []);

  const start = async () => {
    setError("");
    setSilent(false);
    setPeak(0);
    if (!navigator.mediaDevices?.getUserMedia) return setError(t("ui.live.err.mic_unsupported"));
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    const context = new AudioCtx(); // inside the click
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: deviceId ? { deviceId: { exact: deviceId } } : true });
      await context.resume();
      const analyser = context.createAnalyser();
      analyser.fftSize = 2048;
      context.createMediaStreamSource(stream).connect(analyser);
      const buf = new Float32Array(analyser.fftSize);
      const began = performance.now();
      let lastSound = began;
      let best = 0;
      const tick = () => {
        analyser.getFloatTimeDomainData(buf);
        let p = 0;
        for (let i = 0; i < buf.length; i += 1) p = Math.max(p, Math.abs(buf[i]));
        best = Math.max(best, p);
        setLevel(Math.min(1, p * 1.6));
        setPeak(best);
        const now = performance.now();
        if (p > 0.004) lastSound = now;
        setSilent(now - lastSound > 3000);
        refs.current.frame = window.requestAnimationFrame(tick);
      };
      refs.current = { stream, context };
      setActive(true);
      tick();
    } catch (err) {
      context.close().catch(() => {});
      setError(t(`ui.live.err.${err?.name === "NotAllowedError" ? "mic_denied" : err?.name === "NotFoundError" || err?.name === "OverconstrainedError" ? "mic_missing" : "mic_failed"}`));
    }
  };

  return (
    <div className="side-card settings-card">
      <span className="side-kicker">
        <Mic size={13} /> {t("ui.mic.title")}
      </span>
      <p className="form-note">{t("ui.mic.intro")}</p>
      <label className="field">
        <span>{t("ui.mic.device")}</span>
        <select
          value={deviceId}
          onChange={(e) => {
            setDeviceId(e.target.value);
            try {
              localStorage.setItem("katib-mic", e.target.value);
            } catch {
              // ignore
            }
            if (active) stop();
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
      <div className="live-level" aria-hidden="true">
        <span style={{ width: `${Math.round(level * 100)}%` }} />
      </div>
      {active ? (
        <p className={silent ? "inline-warning" : "form-note"}>
          {silent ? (
            <>
              <MicOff size={14} /> {t("ui.live.silent")}
            </>
          ) : (
            t("ui.mic.peak", { n: Math.round(peak * 100) })
          )}
        </p>
      ) : null}
      {error ? <p className="inline-error">{error}</p> : null}
      <button type="button" className={`btn btn-small ${active ? "btn-secondary" : "btn-primary"}`} onClick={active ? stop : start}>
        {active ? <Square size={12} /> : <Mic size={13} />}
        {active ? t("ui.mic.stop") : t("ui.mic.start")}
      </button>
      <p className="form-note">{t("ui.mic.server_note")}</p>
    </div>
  );
}
