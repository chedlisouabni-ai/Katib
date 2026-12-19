import { useEffect, useRef, useState } from "react";
import { BookText, Check, Download, FolderInput, Globe, HardDrive, Mic, MicOff, Square } from "lucide-react";

import { api, followJob } from "../api.js";
import { UI_LANGUAGES, useI18n } from "../i18n.jsx";
import { Badge, SectionHead } from "./common.jsx";
import JobProgress from "./JobProgress.jsx";
import { useMicrophones } from "./Workspace.jsx";

export default function Settings({ onToast }) {
  const { t } = useI18n();
  return (
    <section className="settings-section">
      <div className="shell">
        <SectionHead eyebrow={t("ui.nav.settings")} title={t("ui.settings.title")} description={t("ui.settings.intro")} />
        <div className="settings-grid">
          <LanguageCard />
          <ModelsCard onToast={onToast} />
          <GlossaryCard onToast={onToast} />
          <MicTestCard />
          <ImportLibraryCard onToast={onToast} />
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

function ModelsCard({ onToast }) {
  const { t, formatSize } = useI18n();
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [job, setJob] = useState(null);
  const stop = useRef(null);

  const load = () =>
    api
      .whisperModels()
      .then(setData)
      .catch((e) => setError(e.message));
  useEffect(() => {
    load();
    return () => stop.current?.();
  }, []);

  const download = async (name) => {
    try {
      const { job_id } = name === "voice" ? await api.downloadVoice() : await api.downloadWhisper(name);
      setJob({ id: job_id, status: "queued", model: name });
      stop.current?.();
      stop.current = followJob(
        job_id,
        (current) => {
          setJob({ ...current, model: name });
          if (current.status === "done") {
            onToast?.({ type: "info", message: t("ui.models.downloaded", { name }) });
            load();
          }
        },
        (e) => setJob({ id: job_id, status: "error", error: e.message, model: name }),
      );
    } catch (e) {
      onToast?.({ type: "error", message: e.message });
    }
  };

  const running = job && (job.status === "queued" || job.status === "running");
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
                    <span className="model-installed">
                      <Check size={13} /> {t("ui.models.installed")}
                    </span>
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
      {job ? <JobProgress job={job} compact onDismiss={() => setJob(null)} /> : null}
    </div>
  );
}

function ImportLibraryCard({ onToast }) {
  const { t, formatDate, formatSize } = useI18n();
  const [path, setPath] = useState("");
  const [plan, setPlan] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState(null);
  const stop = useRef(null);

  useEffect(() => {
    api
      .importSources()
      .then((d) => {
        if (d.sources?.length) setPath((p) => p || d.sources[0]);
      })
      .catch(() => {});
    return () => stop.current?.();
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
      setJob({ id: job_id, status: "queued" });
      stop.current?.();
      stop.current = followJob(
        job_id,
        (current) => {
          setJob(current);
          if (current.status === "done") {
            const n = current.result?.copied?.length ?? 0;
            onToast?.({ type: "info", message: t("ui.import.done", { n }) });
            preview();
          }
        },
        (e) => setJob({ id: job_id, status: "error", error: e.message }),
      );
    } catch (e) {
      onToast?.({ type: "error", message: e.message });
    }
  };

  const running = job && (job.status === "queued" || job.status === "running");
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
      {job ? <JobProgress job={job} compact onDismiss={() => setJob(null)} /> : null}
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
