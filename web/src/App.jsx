import { useEffect, useRef, useState } from "react";
import { Moon, Sun, X } from "lucide-react";

import { api, followJob } from "./api.js";
import { I18nProvider, UI_LANGUAGES, useI18n } from "./i18n.jsx";
import useLiveRecorder from "./useLiveRecorder.js";
import { LogoMark } from "./components/common.jsx";
import Workspace, { liveErrorText } from "./components/Workspace.jsx";
import Library from "./components/Library.jsx";
import Results from "./components/Results.jsx";
import Settings from "./components/Settings.jsx";

const NAV = ["workspace", "library", "settings"];

export default function App() {
  const [serverLanguage, setServerLanguage] = useState(null);
  return (
    <I18nProvider serverDefault={serverLanguage}>
      <Shell onServerLanguage={setServerLanguage} />
    </I18nProvider>
  );
}

function Shell({ onServerLanguage }) {
  const { t, lang, setLang } = useI18n();
  const [status, setStatus] = useState(null);
  const [meetings, setMeetings] = useState([]);
  const [meetingsLoading, setMeetingsLoading] = useState(true);
  const [meetingsError, setMeetingsError] = useState("");
  const [job, setJob] = useState(null);
  const [result, setResult] = useState(null);
  const [workspaceEpoch, setWorkspaceEpoch] = useState(0);
  const [page, setPage] = useState("workspace");
  const [toast, setToast] = useState(null);
  const [theme, setTheme] = useState(() => {
    try {
      const saved = localStorage.getItem("katib-theme");
      if (saved === "light" || saved === "dark" || saved === "system") return saved;
    } catch {
      // Private window.
    }
    return "system";
  });
  const [resolvedTheme, setResolvedTheme] = useState("dark");
  const unfollowRef = useRef(null);

  const busy = Boolean(job && (job.status === "queued" || job.status === "running"));

  const loadMeetings = async () => {
    setMeetingsLoading(true);
    setMeetingsError("");
    try {
      setMeetings(await api.listMeetings());
    } catch (error) {
      setMeetingsError(error.message);
    } finally {
      setMeetingsLoading(false);
    }
  };

  const loadStatus = () =>
    api
      .status()
      .then((value) => {
        setStatus(value);
        onServerLanguage?.(value.ui_language);
      })
      .catch(() => setStatus({ asr_ready: false, llm_ready: false, tts_ready: false, unreachable: true }));

  useEffect(() => {
    loadStatus();
    loadMeetings();
  }, []);

  // Server texts (warnings, job messages) follow the interface language.
  useEffect(() => {
    if (result?.meeting_id) refreshMeeting(result.meeting_id, { quiet: true });
    loadStatus();
  }, [lang]);

  useEffect(() => {
    const root = document.documentElement;
    const apply = (value) => {
      root.setAttribute("data-theme", value);
      root.style.colorScheme = value;
      const meta = document.querySelector('meta[name="theme-color"]');
      if (meta) meta.setAttribute("content", value === "light" ? "#f7f7f8" : "#08080a");
      setResolvedTheme(value);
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

  const toggleTheme = () => {
    const next = resolvedTheme === "light" ? "dark" : "light";
    setTheme(next);
    try {
      localStorage.setItem("katib-theme", next);
    } catch {
      // Private window.
    }
  };
  useEffect(() => () => unfollowRef.current?.(), []);

  useEffect(() => {
    if (!toast) return undefined;
    const timer = window.setTimeout(() => setToast(null), 6000);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const stopPolling = () => {
    unfollowRef.current?.();
    unfollowRef.current = null;
  };

  const openMeeting = async (meetingId) => {
    try {
      setResult(await api.getMeeting(meetingId));
      setPage("results");
    } catch (error) {
      setToast({ type: "error", message: error.message });
    }
  };

  const watchJob = (jobId, meetingId = null) => {
    stopPolling();
    setJob({ id: jobId, status: "queued", message: t("ui.job.queued"), error: null });
    unfollowRef.current = followJob(
      jobId,
      (current) => {
        setJob(current);
        if (current.status === "done") {
          stopPolling();
          setJob(null);
          setWorkspaceEpoch((v) => v + 1);
          loadMeetings();
          loadStatus();
          const target = current.meeting_id || current.result?.meeting_id || meetingId;
          if (target) openMeeting(target);
        }
      },
      (error) => setJob({ id: jobId, status: "error", message: error.message, error: error.message }),
    );
  };

  const liveRecorder = useLiveRecorder({
    onFinish: (response) => {
      setToast({ type: "info", message: t("ui.live.saved") });
      watchJob(response.job_id, response.meeting_id);
    },
    onError: (error) => setToast({ type: "error", message: liveErrorText(t, error.message) }),
  });

  const startWith = async (call, message) => {
    if (busy) return;
    stopPolling();
    setJob({ id: "starting", status: "queued", message, error: null });
    try {
      const response = await call();
      watchJob(response.job_id, response.meeting_id);
    } catch (error) {
      setJob({ id: "failed", status: "error", message: error.message, error: error.message });
    }
  };

  const startProcess = (formData) => startWith(() => api.process(formData), t("ui.job.starting"));
  const startDemo = () => startWith(() => api.demo(), t("ui.job.demo"));
  const startMeetingJob = (meetingId, kind, params, message) => {
    setPage("workspace");
    return startWith(async () => ({ ...(await api.startJob(meetingId, kind, params)), meeting_id: meetingId }), message);
  };
  const startReprocess = (meetingId, params = {}) => startMeetingJob(meetingId, "process", params, t("ui.job.reprocess"));
  const startMinutes = (meetingId, { output_language } = {}) =>
    startMeetingJob(meetingId, "minutes", { output_language, brief: true }, t("ui.job.minutes"));

  async function refreshMeeting(meetingId, { quiet = false } = {}) {
    try {
      setResult(await api.getMeeting(meetingId));
      if (!quiet) loadMeetings();
    } catch (error) {
      if (!quiet) setToast({ type: "error", message: error.message });
    }
  }

  const dismissJob = () => {
    stopPolling();
    setJob(null);
  };

  const go = (target) => {
    if (target === "workspace") {
      setResult(null);
      setWorkspaceEpoch((v) => v + 1);
    }
    setPage(target);
  };

  const handleDelete = async (meetingId) => {
    try {
      await api.deleteMeeting(meetingId);
      if (result?.meeting_id === meetingId) {
        setResult(null);
        setWorkspaceEpoch((v) => v + 1);
        setPage("library");
      }
      loadMeetings();
      setToast({ type: "info", message: t("ui.library.trashed") });
    } catch (err) {
      setToast({ type: "error", message: err.message });
    }
  };

  const ready = Boolean(status?.asr_ready && status?.llm_ready);
  const partial = Boolean(status?.asr_ready && !status?.llm_ready);
  const statusKey = status === null ? "checking" : status.unreachable ? "unreachable" : ready ? "ready" : partial ? "rules" : "setup";
  const statusClass = status === null ? "checking" : ready ? "ready" : partial ? "warn" : "error";
  const statusTitle = status && !status.unreachable
    ? [
        t("ui.status.line_asr", { state: t(status.asr_ready ? "ui.status.ok" : "ui.status.missing"), model: status.asr_model, device: status.asr_device || "?" }),
        t("ui.status.line_llm", { state: t(status.llm_ready ? "ui.status.ok" : "ui.status.offline"), model: status.llm_model }),
        t("ui.status.line_tts", { state: t(status.tts_ready ? "ui.status.ok" : "ui.status.missing") }),
      ].join("\n")
    : t("ui.status.checking");

  const showResult = result && page === "results";
  const nextLang = UI_LANGUAGES.find((l) => l.id !== lang) || UI_LANGUAGES[0];

  return (
    <div className="app-shell">
      <header className="site-header">
        <div className="shell header-inner">
          <a className="brand" href="#" onClick={(e) => { e.preventDefault(); go("workspace"); }} aria-label={t("ui.nav.home")}>
            <LogoMark />
            <span>katib</span>
            <span className="brand-dot">.</span>
          </a>

          <nav className="main-nav" aria-label={t("ui.nav.main")}>
            {NAV.map((id) => (
              <a key={id} href="#" onClick={(e) => { e.preventDefault(); go(id); }} className={page === id ? "is-active" : ""}>
                {t(`ui.nav.${id === "workspace" ? "new" : id}`)}
              </a>
            ))}
          </nav>

          <span className={`header-status status-${statusClass}`} title={statusTitle} role="status">
            <span className="status-dot" aria-hidden="true" />
            <span className="status-label">{t(`ui.status.${statusKey}`)}</span>
          </span>

          {liveRecorder.recording ? (
            <button type="button" className="rec-pill" onClick={() => liveRecorder.stop()} title={t("ui.live.stop")}>
              <span className="rec-dot" aria-hidden="true" />
              REC {Math.floor(liveRecorder.elapsedS / 60)}:{String(Math.floor(liveRecorder.elapsedS % 60)).padStart(2, "0")}
            </button>
          ) : null}

          <button
            type="button"
            className="btn btn-quiet btn-small lang-toggle"
            onClick={() => setLang(nextLang.id)}
            aria-label={t("ui.settings.language")}
            title={t("ui.settings.language")}
          >
            {lang.toUpperCase()}
          </button>

          <button type="button" className="btn btn-quiet btn-small theme-toggle" onClick={toggleTheme} aria-label={t("ui.theme.toggle")} title={t("ui.theme.toggle")}>
            {resolvedTheme === "light" ? <Moon size={15} fill="currentColor" /> : <Sun size={15} fill="currentColor" />}
            <span className="theme-label">{resolvedTheme === "light" ? t("ui.theme.dark") : t("ui.theme.light")}</span>
          </button>
        </div>
      </header>

      <main className="page-container">
        {page === "workspace" ? (
          <Workspace
            key={workspaceEpoch}
            status={status}
            job={job}
            result={result}
            live={liveRecorder}
            theme={resolvedTheme}
            onProcess={startProcess}
            onDemo={startDemo}
            onDismissJob={dismissJob}
          />
        ) : page === "library" ? (
          <Library
            meetings={meetings}
            loading={meetingsLoading}
            error={meetingsError}
            onOpen={openMeeting}
            onDemo={() => {
              setPage("workspace");
              startDemo();
            }}
            onRefresh={loadMeetings}
            onDelete={handleDelete}
            activeId={result?.meeting_id}
          />
        ) : page === "settings" ? (
          <Settings onToast={setToast} />
        ) : showResult ? (
          <Results
            result={result}
            status={status}
            onNewMeeting={() => go("workspace")}
            onReprocess={startReprocess}
            onGenerateMinutes={startMinutes}
            onRefresh={refreshMeeting}
            onToast={setToast}
          />
        ) : null}
      </main>

      <footer className={`site-footer compact${showResult && result.audio_url ? " has-player" : ""}`}>
        <div className="shell compact">
          <div className="footer-grid compact">
            <div className="footer-brand">
              <a className="brand" href="#" onClick={(e) => { e.preventDefault(); go("workspace"); }} aria-label={t("ui.nav.home")}>
                <LogoMark />
                <span>katib</span>
                <span className="brand-dot">.</span>
              </a>
              <p>{t("ui.footer.tagline")}</p>
              <span className="footer-local">
                <span className="status-dot ready" aria-hidden="true" />
                {status?.asr_ready ? t("ui.footer.available") : t("ui.footer.install")}
              </span>
            </div>
            <div className="footer-col">
              <span className="footer-heading">{t("ui.footer.product")}</span>
              {NAV.map((id) => (
                <a key={id} href="#" onClick={(e) => { e.preventDefault(); go(id); }}>
                  {t(`ui.nav.${id === "workspace" ? "new" : id}`)}
                </a>
              ))}
            </div>
            <div className="footer-col">
              <span className="footer-heading">{t("ui.footer.models")}</span>
              <span>faster-whisper {status?.asr_model || "large-v3-turbo"}</span>
              <span>{status?.llm_model || "qwen2.5:7b-instruct"} · Ollama</span>
              <span>Kokoro-82M</span>
              <span>SQLite · BM25</span>
            </div>
            <div className="footer-col">
              <span className="footer-heading">{t("ui.footer.principles")}</span>
              <span>{t("ui.footer.p1")}</span>
              <span>{t("ui.footer.p2")}</span>
              <span>{t("ui.footer.p3")}</span>
            </div>
          </div>
          <div className="footer-bottom compact">
            <span>Katib {status?.version || "2"}</span>
            <span>{t("ui.footer.privacy")}</span>
          </div>
        </div>
      </footer>

      {toast ? (
        <div className={`toast toast-${toast.type}`} role="status">
          <span>{toast.message}</span>
          <button type="button" onClick={() => setToast(null)} aria-label={t("ui.common.close")}>
            <X size={14} />
          </button>
        </div>
      ) : null}
    </div>
  );
}
