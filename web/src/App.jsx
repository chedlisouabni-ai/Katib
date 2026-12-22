import { useCallback, useEffect, useRef, useState } from "react";
import { Loader2, Moon, PlugZap, Sun, X } from "lucide-react";

import { api } from "./api.js";
import { I18nProvider, UI_LANGUAGES, useI18n } from "./i18n.jsx";
import { JobsProvider, isActive, useJobs } from "./jobs.jsx";
import { hashFor, navigate, useRoute } from "./route.js";
import useLiveRecorder from "./useLiveRecorder.js";
import { Dialog, LogoMark, Notice } from "./components/common.jsx";
import Workspace, { liveErrorText } from "./components/Workspace.jsx";
import Library from "./components/Library.jsx";
import Results from "./components/Results.jsx";
import Settings from "./components/Settings.jsx";

const NAV = ["workspace", "library", "settings"];
const HEALTH_EVERY_MS = 30000;
const HEALTH_RETRY_MS = 4000;

export default function App() {
  const [serverLanguage, setServerLanguage] = useState(null);
  return (
    <I18nProvider serverDefault={serverLanguage}>
      <WithJobs onServerLanguage={setServerLanguage} />
    </I18nProvider>
  );
}

function WithJobs(props) {
  const { lang } = useI18n();
  const onEnd = useRef(null);
  return (
    <JobsProvider lang={lang} onEnd={(job) => onEnd.current?.(job)}>
      <Shell {...props} onEndRef={onEnd} />
    </JobsProvider>
  );
}

function useTheme() {
  const [theme, setTheme] = useState(() => {
    try {
      const saved = localStorage.getItem("katib-theme");
      if (saved === "light" || saved === "dark") return saved;
    } catch {
      // Private window.
    }
    return "system";
  });
  const [resolved, setResolved] = useState("dark");
  useEffect(() => {
    const root = document.documentElement;
    const apply = (value) => {
      root.setAttribute("data-theme", value);
      root.style.colorScheme = value;
      const meta = document.querySelector('meta[name="theme-color"]');
      if (meta) meta.setAttribute("content", value === "light" ? "#f7f7f8" : "#08080a");
      setResolved(value);
    };
    if (theme !== "system") {
      apply(theme);
      return undefined;
    }
    const mq = window.matchMedia("(prefers-color-scheme: light)");
    apply(mq.matches ? "light" : "dark");
    const handleChange = (event) => apply(event.matches ? "light" : "dark");
    mq.addEventListener("change", handleChange);
    return () => mq.removeEventListener("change", handleChange);
  }, [theme]);
  const toggle = () => {
    const next = resolved === "light" ? "dark" : "light";
    setTheme(next);
    try {
      localStorage.setItem("katib-theme", next);
    } catch {
      // Private window.
    }
  };
  return [resolved, toggle];
}

function Shell({ onServerLanguage, onEndRef }) {
  const { t, lang, setLang } = useI18n();
  const route = useRoute();
  const jobs = useJobs();
  const [theme, toggleTheme] = useTheme();
  const [status, setStatus] = useState(null);
  const [result, setResult] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [libraryEpoch, setLibraryEpoch] = useState(0);
  const [workspaceEpoch, setWorkspaceEpoch] = useState(0);
  const [starting, setStarting] = useState("");
  const [duplicate, setDuplicate] = useState(null); // {form, meeting}
  const [toast, setToast] = useState(null);
  const routeRef = useRef(route);
  routeRef.current = route;
  const demoJob = useRef(null);
  const meetingId = route.page === "meeting" ? route.id : null;
  const unreachable = Boolean(status?.unreachable);

  // ------------------------------------------------------------ status
  const loadStatus = useCallback(
    () =>
      api
        .status()
        .then((value) => {
          setStatus(value);
          onServerLanguage?.(value.ui_language);
        })
        .catch(() => setStatus((old) => ({ asr_ready: false, llm_ready: false, tts_ready: false, ...old, unreachable: true }))),
    [onServerLanguage],
  );
  useEffect(() => {
    loadStatus();
  }, [lang, loadStatus]);
  // Ollama can start or stop, and Katib itself can be closed, while the page stays open.
  useEffect(() => {
    const timer = window.setInterval(() => document.visibilityState === "visible" && loadStatus(), unreachable ? HEALTH_RETRY_MS : HEALTH_EVERY_MS);
    const onFocus = () => document.visibilityState === "visible" && loadStatus();
    document.addEventListener("visibilitychange", onFocus);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onFocus);
    };
  }, [unreachable, loadStatus]);

  // ----------------------------------------------------------- meeting
  const loadMeeting = useCallback(async (id) => {
    try {
      const next = await api.getMeeting(id);
      if (routeRef.current.id !== id) return; // another meeting was opened meanwhile
      setResult(next);
      setLoadError("");
    } catch (error) {
      if (routeRef.current.id === id) setLoadError(error.message);
    }
  }, []);
  useEffect(() => {
    if (!meetingId) {
      setResult(null);
      setLoadError("");
      return;
    }
    setResult((old) => (old?.meeting_id === meetingId ? old : null));
    loadMeeting(meetingId); // again when the language changes: the server writes the warnings
  }, [meetingId, lang, loadMeeting]);

  const changed = useCallback(
    (id) => {
      setLibraryEpoch((n) => n + 1);
      if (id && routeRef.current.id === id) loadMeeting(id);
    },
    [loadMeeting],
  );

  // The meeting page fills in while its job runs: transcript first, then the minutes.
  const meetingJob = meetingId ? jobs.forMeeting(meetingId) : null;
  const finishedStages = (meetingJob?.detail?.stages || []).filter((s) => s.status === "done").length;
  const { follow, refresh: refreshJobs } = jobs;
  useEffect(() => {
    if (meetingJob && finishedStages) loadMeeting(meetingId);
  }, [finishedStages, meetingJob?.detail?.minutes_ready]);
  useEffect(() => {
    if (result?.active_job) follow(result.active_job);
  }, [result?.active_job?.id, follow]);
  useEffect(() => {
    if (!unreachable) {
      refreshJobs();
      if (routeRef.current.id) loadMeeting(routeRef.current.id);
      setLibraryEpoch((n) => n + 1);
    }
  }, [unreachable]);

  useEffect(() => {
    if (!toast) return undefined;
    const timer = window.setTimeout(() => setToast(null), toast.action || toast.type === "error" ? 10000 : 5000);
    return () => window.clearTimeout(timer);
  }, [toast]);

  // One sound at a time: starting a player pauses the others.
  useEffect(() => {
    const onPlay = (event) =>
      document.querySelectorAll("audio, video").forEach((node) => {
        if (node !== event.target && !node.paused) node.pause();
      });
    document.addEventListener("play", onPlay, true);
    return () => document.removeEventListener("play", onPlay, true);
  }, []);

  // -------------------------------------------------------------- jobs
  onEndRef.current = (job) => {
    setLibraryEpoch((n) => n + 1);
    loadStatus();
    const id = job.meeting_id;
    const here = id && routeRef.current.id === id;
    if (here) loadMeeting(id);
    if (job.status === "done" && id) {
      if (demoJob.current === job.id && routeRef.current.page === "workspace") navigate(hashFor.meeting(id));
      else setToast({ type: "info", message: here ? t("ui.job.ready_here") : job.title ? t("ui.job.ready_title", { title: job.title }) : t("ui.job.ready"), action: here ? null : { label: t("ui.job.open"), run: () => navigate(hashFor.meeting(id)) } });
    } else if (job.status === "done" && job.kind === "import_library") {
      setToast({ type: "info", message: t("ui.import.done", { n: job.result?.copied?.length ?? 0 }) });
    } else if (job.status === "done" && job.kind === "download_model") {
      setToast({ type: "info", message: t("ui.models.downloaded", { name: job.params?.model === "voice" ? t("ui.models.voice_title") : job.params?.model || "" }) });
      if (routeRef.current.id) loadMeeting(routeRef.current.id);
    } else if (job.status === "error" && id && !here) {
      setToast({ type: "error", message: job.error || t("ui.job.failed_title"), action: { label: t("ui.job.open"), run: () => navigate(hashFor.meeting(id)) } });
    } else if (job.status === "cancelled") setToast({ type: "info", message: t("ui.job.cancelled") });
  };

  const begin = async (call, message) => {
    if (starting) return null;
    setStarting(message);
    try {
      return await call();
    } catch (error) {
      if (error.code === "err.duplicate_file") return { duplicate: error.data?.meeting };
      setToast({ type: "error", message: error.message });
      return null;
    } finally {
      setStarting("");
    }
  };

  const startProcess = async (form) => {
    const started = await begin(() => api.process(form), t("ui.job.uploading"));
    if (started?.duplicate) setDuplicate({ form, meeting: started.duplicate });
    else if (started) {
      follow({ id: started.job_id, kind: "process", meeting_id: started.meeting_id, title: started.title });
      setLibraryEpoch((n) => n + 1);
      navigate(hashFor.meeting(started.meeting_id));
    }
  };
  const importAgain = () => {
    const { form } = duplicate;
    form.set("force", "true");
    setDuplicate(null);
    startProcess(form);
  };
  const startDemo = async () => {
    const started = await begin(() => api.demo(), t("ui.job.demo"));
    if (!started) return;
    demoJob.current = started.job_id;
    follow({ id: started.job_id, kind: "demo" });
    navigate(hashFor.workspace());
  };
  const startJob = async (id, kind, params) => {
    const started = await begin(() => api.startJob(id, kind, params), t("ui.job.starting"));
    if (started) follow({ id: started.job_id, kind, meeting_id: id, title: result?.meeting_id === id ? result.title : undefined });
    return Boolean(started);
  };

  const live = useLiveRecorder({
    onFinish: (saved) => {
      setToast({ type: "info", message: t("ui.live.saved") });
      follow({ id: saved.job_id, kind: "process", meeting_id: saved.meeting_id });
      setLibraryEpoch((n) => n + 1);
      navigate(hashFor.meeting(saved.meeting_id));
    },
    onError: (error) => setToast({ type: "error", message: liveErrorText(t, error.message) }),
  });
  const capturing = live.recording || live.finalizing;
  useEffect(() => {
    if (!capturing) return undefined;
    const warn = (event) => event.preventDefault(); // "leave this page?" while recording
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [capturing]);

  const deleteMeeting = async (id) => {
    try {
      const { trash } = await api.deleteMeeting(id);
      if (routeRef.current.id === id) navigate(hashFor.library());
      setLibraryEpoch((n) => n + 1);
      setToast({
        type: "info",
        message: t("ui.library.trashed"),
        action: {
          label: t("ui.common.undo"),
          run: () =>
            api
              .restoreTrash(trash)
              .then(() => setLibraryEpoch((n) => n + 1))
              .catch((error) => setToast({ type: "error", message: error.message })),
        },
      });
    } catch (error) {
      setToast({ type: "error", message: error.message });
    }
  };

  // ------------------------------------------------------------ render
  const ready = Boolean(status?.asr_ready && status?.llm_ready);
  const partial = Boolean(status?.asr_ready && !status?.llm_ready);
  const statusKey = status === null ? "checking" : unreachable ? "unreachable" : ready ? "ready" : partial ? "rules" : "setup";
  const statusClass = status === null ? "checking" : unreachable ? "error" : ready ? "ready" : partial ? "warn" : "error";
  const statusTitle =
    status && !unreachable
      ? [
          t("ui.status.line_asr", { state: t(status.asr_ready ? "ui.status.ok" : "ui.status.missing"), model: status.asr_model, device: status.asr_device || "?" }),
          t("ui.status.line_llm", { state: t(status.llm_ready ? "ui.status.ok" : "ui.status.offline"), model: status.llm_model }),
          t("ui.status.line_tts", { state: t(status.tts_ready ? "ui.status.ok" : status.tts_enabled ? "ui.status.missing" : "ui.common.off") }),
        ].join("\n")
      : t(`ui.status.${statusKey}`);

  const nextLang = UI_LANGUAGES.find((l) => l.id !== lang) || UI_LANGUAGES[0];
  const elsewhere = jobs.active.filter((job) => (job.meeting_id ? job.meeting_id !== meetingId : route.page !== (job.kind === "demo" ? "workspace" : "settings")));
  const openNew = () => {
    if (route.page === "workspace" && !live.recording) setWorkspaceEpoch((n) => n + 1); // clears the form
  };

  return (
    <div className={`app-shell${route.page === "meeting" && result?.audio_url ? " with-player" : ""}`}>
      <header className="site-header">
        <div className="shell header-inner">
          <a className="brand" href={hashFor.workspace()} aria-label={t("ui.nav.home")}>
            <LogoMark />
            <span>katib</span>
            <span className="brand-dot">.</span>
          </a>

          <nav className="main-nav" aria-label={t("ui.nav.main")}>
            {NAV.map((id) => {
              const here = route.page === id || (id === "library" && route.page === "meeting");
              return (
                <a key={id} href={hashFor[id]()} onClick={id === "workspace" ? openNew : undefined} className={here ? "is-active" : ""} aria-current={route.page === id ? "page" : undefined}>
                  {t(`ui.nav.${id === "workspace" ? "new" : id}`)}
                </a>
              );
            })}
          </nav>

          <span className={`header-status status-${statusClass}`} title={statusTitle} role="status">
            <span className="status-dot" aria-hidden="true" />
            <span className="status-label">{t(`ui.status.${statusKey}`)}</span>
          </span>

          {live.recording ? (
            <a className="rec-pill" href={hashFor.workspace()} title={t("ui.live.go")}>
              <span className="rec-dot" aria-hidden="true" />
              REC {Math.floor(live.elapsedS / 60)}:{String(Math.floor(live.elapsedS % 60)).padStart(2, "0")}
            </a>
          ) : null}

          <button type="button" className="btn btn-quiet btn-small lang-toggle" onClick={() => setLang(nextLang.id)} aria-label={t("ui.lang.switch", { name: nextLang.label })} title={t("ui.lang.switch", { name: nextLang.label })}>
            {lang.toUpperCase()}
          </button>

          <button type="button" className="btn btn-quiet btn-small theme-toggle" onClick={toggleTheme} aria-label={t("ui.theme.toggle")} title={t("ui.theme.toggle")}>
            {theme === "light" ? <Moon size={15} fill="currentColor" /> : <Sun size={15} fill="currentColor" />}
            <span className="theme-label">{theme === "light" ? t("ui.theme.dark") : t("ui.theme.light")}</span>
          </button>
        </div>
      </header>

      {unreachable ? (
        <div className="shell top-notices">
          <Notice tone="error" icon={PlugZap}>
            <strong>{t("ui.err.unreachable")}</strong> {t("ui.err.unreachable_hint")}
          </Notice>
        </div>
      ) : null}
      {elsewhere.length ? (
        <div className="shell top-notices">
          {elsewhere.map((job) => (
            <JobLine key={job.id} job={job} />
          ))}
        </div>
      ) : null}

      <main className="page-container">
        {route.page === "library" ? (
          <Library epoch={libraryEpoch} onDemo={startDemo} onDelete={deleteMeeting} onChanged={changed} onToast={setToast} />
        ) : route.page === "settings" ? (
          <Settings status={status} onStatus={loadStatus} onToast={setToast} onLibraryChanged={() => setLibraryEpoch((n) => n + 1)} />
        ) : route.page === "meeting" ? (
          result?.meeting_id === meetingId ? (
            <Results
              result={result}
              status={status}
              job={meetingJob}
              tab={route.tab}
              onTab={(tab) => navigate(hashFor.meeting(meetingId, tab))}
              onStartJob={startJob}
              onRefresh={changed}
              onDelete={deleteMeeting}
              onToast={setToast}
            />
          ) : (
            <section className="results-section">
              <div className="shell">
                {loadError ? (
                  <Notice
                    tone="error"
                    action={
                      <a className="btn btn-secondary btn-small" href={hashFor.library()}>
                        {t("ui.nav.library")}
                      </a>
                    }
                  >
                    {loadError}
                  </Notice>
                ) : (
                  <p className="page-loading" role="status">
                    <Loader2 size={15} className="spin" /> {t("ui.meeting.loading")}
                  </p>
                )}
              </div>
            </section>
          )
        ) : (
          <Workspace key={workspaceEpoch} status={status} starting={starting} live={live} theme={theme} onProcess={startProcess} onDemo={startDemo} onToast={setToast} />
        )}
      </main>

      <footer className={`site-footer compact${route.page === "meeting" && result?.audio_url ? " has-player" : ""}`}>
        <div className="shell compact">
          <div className="footer-bottom compact">
            <span>Katib {status?.version || ""}</span>
            <span>{t("ui.footer.privacy")}</span>
          </div>
        </div>
      </footer>

      {duplicate ? (
        <Dialog
          title={t("ui.duplicate.title")}
          onClose={() => setDuplicate(null)}
          actions={
            <>
              <button type="button" className="btn btn-secondary btn-small" onClick={importAgain}>
                {t("ui.duplicate.again")}
              </button>
              <button
                type="button"
                className="btn btn-primary btn-small"
                onClick={() => {
                  navigate(hashFor.meeting(duplicate.meeting.id));
                  setDuplicate(null);
                }}
                autoFocus
              >
                {t("ui.duplicate.open")}
              </button>
            </>
          }
        >
          <p>{t("ui.duplicate.text", { title: duplicate.meeting?.title || "" })}</p>
        </Dialog>
      ) : null}

      {toast ? (
        <div className={`toast toast-${toast.type}`} role={toast.type === "error" ? "alert" : "status"}>
          <span>{toast.message}</span>
          {toast.action ? (
            <button
              type="button"
              className="toast-action"
              onClick={() => {
                toast.action.run();
                setToast(null);
              }}
            >
              {toast.action.label}
            </button>
          ) : null}
          <button type="button" onClick={() => setToast(null)} aria-label={t("ui.common.close")}>
            <X size={14} />
          </button>
        </div>
      ) : null}
    </div>
  );
}

/** A job that runs while another page is shown. */
function JobLine({ job }) {
  const { t } = useI18n();
  const percent = Number.isFinite(job.detail?.percent) ? Math.round(job.detail.percent * 100) : null;
  const href = job.meeting_id ? hashFor.meeting(job.meeting_id) : job.kind === "demo" ? hashFor.workspace() : hashFor.settings();
  return (
    <a className="job-line" href={href}>
      <Loader2 size={13} className={isActive(job) && job.status === "running" ? "spin" : ""} />
      <span className="job-line-text">
        <strong>{job.title || t(`ui.job.kind_${job.kind || "process"}`)}</strong> · {job.status === "queued" ? t("ui.job.queued") : job.message}
      </span>
      {percent !== null && job.status === "running" ? <span className="job-line-percent">{t("ui.job.percent", { n: percent })}</span> : null}
      <span className="job-line-open">{t("ui.job.follow")}</span>
    </a>
  );
}
