import { useState } from "react";
import { ArrowUpRight, AudioLines, FlaskConical, RefreshCw, Trash2, X } from "lucide-react";

import { useI18n } from "../i18n.jsx";
import { Badge, EmptyState, SectionHead } from "./common.jsx";

export default function Library({
  meetings,
  loading,
  error,
  onOpen,
  onDemo,
  onRefresh,
  onDelete,
  activeId,
}) {
  const { t, formatDate, formatDuration } = useI18n();
  const [deleting, setDeleting] = useState(null);
  const [deleteConfirm, setDeleteConfirm] = useState(null);

  const [confirmTarget, setConfirmTarget] = useState(null);

  const handleDelete = (meetingId, meetingTitle) => {
    setDeleteConfirm(meetingId);
    setConfirmTarget(meetingTitle || meetingId);
  };

  const confirmDelete = async () => {
    const id = deleteConfirm;
    if (!id) return;
    setDeleting(id);
    // The parent owns the DELETE request, result clearing and toast; calling it
    // here as well would issue a second request for an already-deleted meeting.
    try {
      if (onDelete) await onDelete(id);
    } finally {
      setDeleting(null);
      setDeleteConfirm(null);
      setConfirmTarget(null);
      if (onRefresh) onRefresh();
    }
  };

  const cancelDelete = () => {
    setDeleteConfirm(null);
    setConfirmTarget(null);
  };

  return (
    <section className="library-section" id="library">
      <div className="shell">
        <SectionHead
          eyebrow={t("ui.nav.library")}
          title={t("ui.library.title")}
          description={t("ui.library.intro")}
          action={
            <button
              type="button"
              className="btn btn-quiet btn-small"
              onClick={onRefresh}
              disabled={loading}
            >
              <RefreshCw size={13} className={loading ? "spin" : ""} />
              {t("ui.common.refresh")}
            </button>
          }
        />

        <div className="library-table">
          <div className="library-head-row" aria-hidden="true">
            <span>#</span>
            <span>{t("ui.library.meeting")}</span>
            <span>{t("ui.library.date")}</span>
            <span>{t("ui.library.duration")}</span>
            <span />
          </div>

          {loading && !meetings.length ? (
            <div className="library-skeleton" aria-hidden="true">
              {[0, 1, 2].map((row) => (
                <div className="skeleton-row" key={row}>
                  <span />
                  <span />
                  <span />
                </div>
              ))}
            </div>
          ) : null}

          {error ? (
            <div className="library-error">
              <p>{error}</p>
              <button type="button" className="btn btn-secondary btn-small" onClick={onRefresh}>
                <RefreshCw size={13} />
                {t("ui.common.retry")}
              </button>
            </div>
          ) : null}

          {!loading && !error && !meetings.length ? (
            <EmptyState
              icon={AudioLines}
              title={t("ui.library.empty")}
              action={
                <button type="button" className="btn btn-secondary btn-small" onClick={onDemo}>
                  <FlaskConical size={14} />
                  {t("ui.library.run_demo")}
                </button>
              }
            >
              {t("ui.library.empty_hint")}
            </EmptyState>
          ) : null}

          {meetings.length ? (
            <ul className="meeting-list">
              {meetings.map((meeting, index) => (
                <li key={meeting.id}>
                  <button
                    type="button"
                    className={`meeting-row${activeId === meeting.id ? " is-active" : ""}`}
                    onClick={() => onOpen(meeting.id)}
                    aria-label={t("ui.library.open", { title: meeting.title })}
                  >
                    <span className="meeting-index">{String(index + 1).padStart(2, "0")}</span>
                    <span className="meeting-title">
                      <strong>{meeting.title}</strong>
                      <span className="meeting-sub">
                        {formatDate(meeting.started_at || meeting.created_at)} ·{" "}
                        {formatDuration(meeting.duration_s)}
                      </span>
                      {meeting.has_minutes === false ? (
                        <Badge tone="warn">{t("ui.library.no_minutes")}</Badge>
                      ) : meeting.legacy ? (
                        <Badge tone="warn">{t("ui.library.legacy")}</Badge>
                      ) : meeting.status === "reviewed" ? (
                        <Badge>{t("ui.library.reviewed")}</Badge>
                      ) : (
                        <Badge tone="red">{t("ui.library.draft")}</Badge>
                      )}
                      {meeting.is_test ? <Badge tone="warn">{t("ui.library.test")}</Badge> : null}
                    </span>
                    <span className="meeting-date">
                      {formatDate(meeting.started_at || meeting.created_at)}
                    </span>
                    <span className="meeting-duration">{formatDuration(meeting.duration_s)}</span>
                    <span className="meeting-open">
                      <ArrowUpRight size={15} />
                    </span>
                    {deleting === meeting.id ? (
                      <button
                        type="button"
                        className="btn btn-quiet btn-small"
                        onClick={(e) => {
                          e.stopPropagation();
                          cancelDelete();
                        }}
                        disabled={deleting !== meeting.id}
                        aria-label={t("ui.library.cancel_delete")}
                      >
                        <X size={12} />
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="icon-button meeting-delete"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleDelete(meeting.id, meeting.title);
                        }}
                        aria-label={t("ui.library.delete", { title: meeting.title })}
                      >
                        <Trash2 size={13} />
                      </button>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          ) : null}

          {deleteConfirm ? (
            <div className="library-delete-confirm">
              <p>
                <strong>{confirmTarget}</strong> — {t("ui.library.confirm")}
              </p>
              <div className="library-delete-actions">
                <button
                  type="button"
                  className="btn btn-quiet btn-small"
                  onClick={cancelDelete}
                >
                  {t("ui.common.cancel")}
                </button>
                <button
                  type="button"
                  className="btn btn-red btn-small"
                  onClick={confirmDelete}
                  disabled={deleting}
                >
                  {deleting ? t("ui.library.deleting") : t("ui.library.to_trash")}
                </button>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </section>
  );
}
