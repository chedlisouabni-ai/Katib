import { useEffect, useState } from "react";
import { AlertTriangle, Check, CircleDashed, Cpu, Loader2, MinusCircle, RotateCcw, Square } from "lucide-react";

import { useI18n } from "../i18n.jsx";
import { ConfirmDialog } from "./common.jsx";

/**
 * Progress of a job, stage by stage, as measured by the server (job.detail):
 * the stages planned, the one running with its own real progress when it has one
 * (seconds of audio decoded, windows extracted, megabytes downloaded), the measured
 * duration of finished stages, and the state of the models. An overall percentage and a
 * remaining time are shown only when this computer has measured history for every
 * remaining stage; otherwise the panel says so instead of inventing a number.
 */
export default function JobProgress({ job, title, onDismiss, onCancel, compact = false }) {
  const { t, formatDuration } = useI18n();
  const detail = job?.detail || {};
  const stages = detail.stages || [];
  const failed = job?.status === "error";
  const done = job?.status === "done";
  const waiting = job?.status === "queued";
  const cancelling = job?.code === "cancelling" || job?.stage === "cancelling";
  const [asking, setAsking] = useState(false);

  // Local clock between two server updates, so elapsed times keep moving.
  const [tick, setTick] = useState(0);
  const updatedAt = useUpdatedAt(job);
  useEffect(() => {
    if (failed || done) return undefined;
    const timer = window.setInterval(() => setTick((value) => value + 1), 1000);
    return () => window.clearInterval(timer);
  }, [failed, done]);
  const drift = failed || done ? 0 : Math.max(0, (Date.now() - updatedAt) / 1000);
  void tick;

  const drifting = waiting ? 0 : drift;
  const elapsed = (detail.elapsed_s ?? 0) + drifting;
  const percent = Number.isFinite(detail.percent) ? Math.round(detail.percent * 100) : null;
  const eta = Number.isFinite(detail.eta_s) ? Math.max(0, detail.eta_s - drift) : null;
  const current = stages.find((s) => s.status === "running");
  const models = detail.models || {};

  return (
    <div className={`job-panel${failed ? " job-panel-error" : ""}${compact ? " is-compact" : ""}`} aria-live="polite">
      <div className="job-head">
        <span className={`job-eq${!failed && !done ? " is-live" : ""}`} aria-hidden="true">
          <span />
          <span />
          <span />
          <span />
        </span>
        <div className="job-head-copy">
          <span className="job-kicker">{failed ? t("ui.job.stopped") : done ? t("ui.job.finished") : title || t("ui.job.local")}</span>
          <h3>{failed ? t("ui.job.failed_title") : waiting ? t("ui.job.queued") : job?.message || t("ui.job.starting")}</h3>
        </div>
        <div className="job-clock">
          <span className="job-clock-value">{formatDuration(elapsed)}</span>
          <span className="job-clock-label">{t("ui.job.elapsed")}</span>
        </div>
      </div>

      {!failed ? (
        <>
          {percent !== null ? (
            <>
              <div className="job-bar" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
                <span style={{ width: `${Math.max(2, percent)}%` }} />
              </div>
              <p className="job-eta">
                {t("ui.job.percent", { n: percent })}
                {eta !== null ? ` · ${t("ui.job.eta", { time: formatDuration(eta) })}` : ""}
                <span className="job-eta-note">{t("ui.job.eta_basis")}</span>
              </p>
            </>
          ) : (
            <p className="job-eta is-muted">{done ? "" : waiting ? t("ui.job.waiting_note") : t("ui.job.no_estimate")}</p>
          )}

          {stages.length ? (
            <ol className="stage-list">
              {stages.map((stage) => (
                <StageRow key={stage.key} stage={stage} drift={stage.status === "running" ? drift : 0} />
              ))}
            </ol>
          ) : null}

          {Object.keys(models).length && !compact ? (
            <p className="job-models">
              <Cpu size={13} />
              {Object.entries(models)
                .map(([name, state]) => t("ui.common.labelled", { label: t(`ui.models.${name}`), value: t(`ui.model_state.${state}`) }))
                .join(" · ")}
            </p>
          ) : null}
          {detail.minutes_ready && !done ? <p className="job-note">{t("ui.job.minutes_ready")}</p> : null}
          {!done && !compact ? <p className="job-note">{t("ui.job.can_leave")}</p> : null}
          {onCancel && !done ? (
            <div className="job-actions">
              <button type="button" className="btn btn-quiet btn-small" onClick={() => setAsking(true)} disabled={cancelling}>
                <Square size={12} />
                {cancelling ? t("progress.cancelling") : t("ui.job.stop")}
              </button>
            </div>
          ) : null}
          {current?.key === "model_load" ? <p className="job-note">{t("ui.job.model_load_note")}</p> : null}
        </>
      ) : (
        <div className="job-error-body">
          <p className="job-error-message">
            <AlertTriangle size={14} /> {job?.error || job?.message}
          </p>
          {stages.length ? (
            <ol className="stage-list">
              {stages.map((stage) => (
                <StageRow key={stage.key} stage={stage} drift={0} />
              ))}
            </ol>
          ) : null}
          {onDismiss ? (
            <button type="button" className="btn btn-secondary" onClick={onDismiss}>
              <RotateCcw size={14} />
              {t("ui.job.back")}
            </button>
          ) : null}
        </div>
      )}
      {asking ? (
        <ConfirmDialog
          title={t("ui.job.stop_title")}
          text={t(job?.meeting_id || job?.kind === "process" ? "ui.job.stop_text" : "ui.job.stop_text_other")}
          confirmLabel={t("ui.job.stop")}
          onConfirm={onCancel}
          onClose={() => setAsking(false)}
        />
      ) : null}
    </div>
  );
}

function useUpdatedAt(job) {
  const [at, setAt] = useState(Date.now());
  const key = `${job?.updated_at || ""}|${job?.detail?.elapsed_s ?? ""}|${job?.status || ""}`;
  useEffect(() => setAt(Date.now()), [key]);
  return at;
}

function StageRow({ stage, drift }) {
  const { t, formatDuration } = useI18n();
  const running = stage.status === "running";
  const Icon =
    stage.status === "done" ? Check : stage.status === "skipped" ? MinusCircle : stage.status === "error" ? AlertTriangle : running ? Loader2 : CircleDashed;
  const fraction = Number.isFinite(stage.fraction) ? stage.fraction : null;
  let info = "";
  if (stage.status === "done") info = formatDuration(stage.seconds);
  else if (stage.status === "skipped") info = t("ui.job.skipped");
  else if (running) {
    info = formatDuration((stage.elapsed || 0) + drift);
    if (stage.estimate) info += ` / ≈ ${formatDuration(stage.estimate)}`;
  } else if (stage.estimate) info = `≈ ${formatDuration(stage.estimate)}`;
  return (
    <li className={`stage-row is-${stage.status}`}>
      <span className="stage-icon">
        <Icon size={13} className={running ? "spin" : ""} />
      </span>
      <span className="stage-name">
        {t(`stage.${stage.key}`)}
        {running && stage.detail ? <span className="stage-detail">{stageDetail(stage, t)}</span> : null}
      </span>
      <span className="stage-time">{info}</span>
      {running && fraction !== null ? (
        <span className="stage-bar" aria-hidden="true">
          <span style={{ width: `${Math.round(fraction * 100)}%` }} />
        </span>
      ) : null}
    </li>
  );
}

function stageDetail(stage, t) {
  const [a, b] = String(stage.detail).split("/");
  if (b === undefined) return "";
  if (stage.key === "transcription") return t("ui.job.detail_audio", { a, b });
  if (stage.key === "extraction") return t("ui.job.detail_windows", { a, b });
  if (stage.key === "download") return t("ui.job.detail_mb", { a, b });
  return `${a}/${b}`;
}
