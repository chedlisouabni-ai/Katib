import { useEffect, useRef, useState } from "react";
import { Check, Pause, Play } from "lucide-react";

import { formatTimestamp } from "../api.js";
import { useI18n } from "../i18n.jsx";

export function LogoMark({ size = 26 }) {
  return (
    <span className="logo-mark" style={{ width: size, height: size }} aria-hidden="true">
      <svg viewBox="0 0 24 24" width={size * 0.66} height={size * 0.66}>
        <path
          d="M2.5 12h3l2-6 3.5 13 2.5-9 1.5 2h6.5"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.1"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </span>
  );
}

export function Eyebrow({ children, dot = true }) {
  return (
    <span className="eyebrow">
      {dot ? <span className="eyebrow-dot" aria-hidden="true" /> : null}
      {children}
    </span>
  );
}

export function SectionHead({ id, eyebrow, title, description, action }) {
  return (
    <div className="section-head" id={id}>
      <div>
        <Eyebrow>{eyebrow}</Eyebrow>
        <h2 className="section-title">{title}</h2>
        {description ? <p className="section-description">{description}</p> : null}
      </div>
      {action ? <div className="section-action">{action}</div> : null}
    </div>
  );
}

export function Badge({ children, tone = "default" }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

export function Waveform({ bars = 28, className = "" }) {
  const heights = [
    28, 52, 38, 74, 46, 88, 60, 34, 66, 92, 48, 30, 58, 82, 44, 70, 96, 54, 36, 78, 62, 42,
    86, 50, 32, 68, 90, 40,
  ];
  return (
    <span className={`waveform ${className}`} aria-hidden="true">
      {Array.from({ length: bars }, (_, index) => (
        <span key={index} style={{ height: `${heights[index % heights.length]}%` }} />
      ))}
    </span>
  );
}

export function AudioPlayer({ src, label, audioRef: externalRef, onTimeUpdate }) {
  const { t } = useI18n();
  const ownRef = useRef(null);
  const audioRef = externalRef || ownRef;
  const [playing, setPlaying] = useState(false);
  const [current, setCurrent] = useState(0);
  const [duration, setDuration] = useState(0);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setPlaying(false);
    setCurrent(0);
    setDuration(0);
    setFailed(false);
  }, [src]);

  if (!src) return null;

  const toggle = async () => {
    const audio = audioRef.current;
    if (!audio) return;
    if (audio.paused) {
      try {
        await audio.play();
      } catch (error) {
        if (error?.name !== "AbortError") setFailed(true); // AbortError: paused while loading
      }
    } else {
      audio.pause();
    }
  };

  const seek = (event) => {
    const audio = audioRef.current;
    if (!audio) return;
    const next = Number(event.target.value);
    audio.currentTime = next;
    setCurrent(next);
  };

  const percent = duration > 0 ? Math.min(100, (current / duration) * 100) : 0;

  return (
    <div className={`audio-player${failed ? " is-failed" : ""}`}>
      <audio
        ref={audioRef}
        src={src}
        preload="metadata"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onTimeUpdate={(event) => {
          const value = event.currentTarget.currentTime || 0;
          setCurrent(value);
          if (onTimeUpdate) onTimeUpdate(value);
        }}
        onLoadedMetadata={(event) => {
          const value = event.currentTarget.duration;
          setDuration(Number.isFinite(value) ? value : 0);
        }}
        onEnded={() => {
          setPlaying(false);
          setCurrent(0);
        }}
        onError={() => setFailed(true)}
        hidden
      />
      <button
        type="button"
        className="player-toggle"
        onClick={toggle}
        aria-label={playing ? t("ui.player.pause") : t("ui.player.play")}
      >
        {playing ? <Pause size={14} fill="currentColor" /> : <Play size={14} fill="currentColor" />}
      </button>
      <div className="player-main">
        <div className="player-row">
          <span className="player-label">{failed ? t("ui.player.failed") : label || t("ui.player.listen")}</span>
          <span className="player-time">
            {formatTimestamp(current)} / {formatTimestamp(duration)}
          </span>
        </div>
        <input
          type="range"
          className="player-range"
          min="0"
          max={duration || 0}
          step="0.1"
          value={Math.min(current, duration || 0)}
          onChange={seek}
          style={{ "--played": `${percent}%` }}
          aria-label={t("ui.player.position")}
        />
      </div>
    </div>
  );
}

export function CopyButton({ text, label, copiedLabel }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);
  const timer = useRef(null);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text || "");
      setCopied(true);
      setFailed(false);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
      setFailed(true);
    }
  };

  return (
    <button type="button" className="btn btn-quiet btn-small" onClick={copy}>
      {copied ? <Check size={13} /> : null}
      {failed ? t("ui.common.copy_failed") : copied ? copiedLabel || t("ui.common.copied") : label || t("ui.common.copy")}
    </button>
  );
}

export function EmptyState({ icon: Icon, title, children, action }) {
  return (
    <div className="empty-state">
      {Icon ? (
        <span className="empty-icon">
          <Icon size={18} />
        </span>
      ) : null}
      <h3>{title}</h3>
      <p>{children}</p>
      {action}
    </div>
  );
}

/** Modal window (native <dialog>: Escape closes it, the focus stays inside). */
export function Dialog({ title, onClose, children, actions }) {
  const { t } = useI18n();
  const ref = useRef(null);
  useEffect(() => {
    const node = ref.current;
    if (node && !node.open) node.showModal();
    return () => node?.close();
  }, []);
  return (
    <dialog
      ref={ref}
      className="dialog"
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onMouseDown={(e) => e.target === ref.current && onClose()}
    >
      <div className="dialog-body">
        <h3>{title}</h3>
        {children}
        <div className="dialog-actions">
          <button type="button" className="btn btn-quiet btn-small" onClick={onClose}>
            {t("ui.common.cancel")}
          </button>
          {actions}
        </div>
      </div>
    </dialog>
  );
}

export function ConfirmDialog({ title, text, confirmLabel, danger = false, onConfirm, onClose }) {
  const [busy, setBusy] = useState(false);
  const confirm = async () => {
    setBusy(true);
    try {
      await onConfirm();
    } finally {
      setBusy(false);
      onClose();
    }
  };
  return (
    <Dialog
      title={title}
      onClose={onClose}
      actions={
        <button type="button" className={`btn btn-small ${danger ? "btn-red" : "btn-primary"}`} onClick={confirm} disabled={busy} autoFocus>
          {confirmLabel}
        </button>
      }
    >
      {text ? <p>{text}</p> : null}
    </Dialog>
  );
}

export function Notice({ icon: Icon, tone = "warn", children, action }) {
  return (
    <div className={`notice notice-${tone}`} role={tone === "error" ? "alert" : undefined}>
      {Icon ? <Icon size={15} className="notice-icon" /> : null}
      <div className="notice-copy">{children}</div>
      {action ? <div className="notice-action">{action}</div> : null}
    </div>
  );
}
