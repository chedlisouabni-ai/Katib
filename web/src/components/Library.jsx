import { useEffect, useRef, useState } from "react";
import { AudioLines, ChevronDown, FlaskConical, Pencil, RefreshCw, RotateCcw, Search, Trash2 } from "lucide-react";

import { api, formatTimestamp } from "../api.js";
import { useI18n } from "../i18n.jsx";
import { useJobs } from "../jobs.jsx";
import { hashFor } from "../route.js";
import { Badge, ConfirmDialog, EmptyState, Notice, SectionHead } from "./common.jsx";

const FILTERS = ["all", "to_review", "reviewed", "no_minutes", "problem"];

function stateOf(meeting, job) {
  if (job) return "processing";
  if (meeting.status === "error" || meeting.status === "interrupted") return "problem";
  if (!meeting.has_minutes) return "no_minutes";
  return meeting.status === "reviewed" ? "reviewed" : "to_review";
}

export default function Library({ epoch, onDemo, onDelete, onChanged, onToast }) {
  const { t, formatDateTime, formatDuration } = useI18n();
  const { forMeeting } = useJobs();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  const [meetings, setMeetings] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [toDelete, setToDelete] = useState(null);
  const [renaming, setRenaming] = useState(null);
  const [reload, setReload] = useState(0);

  // The search looks in titles, minutes and every sentence said; accents and case do not matter.
  useEffect(() => {
    const abort = new AbortController();
    const timer = window.setTimeout(
      async () => {
        setLoading(true);
        try {
          setMeetings(await api.listMeetings(query.trim(), abort.signal));
          setError("");
        } catch (err) {
          if (err.name !== "AbortError") setError(err.message);
        } finally {
          if (!abort.signal.aborted) setLoading(false);
        }
      },
      query.trim() ? 200 : 0,
    );
    return () => {
      window.clearTimeout(timer);
      abort.abort();
    };
  }, [query, epoch, reload]);

  const rows = (meetings || []).map((m) => ({ ...m, state: stateOf(m, forMeeting(m.id)) }));
  const shown = rows.filter((m) => filter === "all" || m.state === filter);
  const nothingYet = meetings && !meetings.length && !query.trim();

  const rename = async (id, title) => {
    setRenaming(null);
    try {
      await api.patchMeeting(id, { title });
      onChanged(id);
    } catch (err) {
      onToast({ type: "error", message: err.message });
    }
  };

  return (
    <section className="library-section" id="library">
      <div className="shell">
        <SectionHead
          eyebrow={t("ui.nav.library")}
          title={t("ui.library.title")}
          description={t("ui.library.intro")}
          action={
            <button type="button" className="btn btn-quiet btn-small" onClick={() => setReload((n) => n + 1)} disabled={loading}>
              <RefreshCw size={13} className={loading ? "spin" : ""} />
              {t("ui.common.refresh")}
            </button>
          }
        />

        {nothingYet ? null : (
          <div className="library-tools">
            <label className="search-field">
              <Search size={14} />
              <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("ui.library.search")} aria-label={t("ui.library.search")} />
            </label>
            <select value={filter} onChange={(e) => setFilter(e.target.value)} aria-label={t("ui.library.filter")}>
              {FILTERS.map((id) => (
                <option key={id} value={id}>
                  {t(`ui.library.filter_${id}`)} ({id === "all" ? rows.length : rows.filter((m) => m.state === id).length})
                </option>
              ))}
            </select>
          </div>
        )}

        <div className="library-table">
          {!meetings && !error ? (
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
            <Notice
              tone="error"
              action={
                <button type="button" className="btn btn-secondary btn-small" onClick={() => setReload((n) => n + 1)}>
                  <RefreshCw size={13} />
                  {t("ui.common.retry")}
                </button>
              }
            >
              {error}
            </Notice>
          ) : null}

          {nothingYet ? (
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
          ) : meetings && !shown.length ? (
            <EmptyState
              icon={Search}
              title={t("ui.library.no_match")}
              action={
                <button
                  type="button"
                  className="btn btn-secondary btn-small"
                  onClick={() => {
                    setQuery("");
                    setFilter("all");
                  }}
                >
                  {t("ui.library.show_all")}
                </button>
              }
            >
              {t("ui.library.no_match_hint")}
            </EmptyState>
          ) : null}

          {shown.length ? (
            <ul className="meeting-list">
              {shown.map((meeting) => (
                <li key={meeting.id} className="meeting-row">
                  {renaming === meeting.id ? (
                    <RenameForm title={meeting.title} onSave={(title) => rename(meeting.id, title)} onCancel={() => setRenaming(null)} />
                  ) : (
                    <a className="meeting-main" href={hashFor.meeting(meeting.id)}>
                      <strong>{meeting.title}</strong>
                      <span className="meeting-sub">
                        {formatDateTime(meeting.started_at || meeting.created_at)} · {formatDuration(meeting.duration_s)}
                        {meeting.match ? (
                          <span className="meeting-match">
                            [{formatTimestamp(meeting.match.t_start)}] “{meeting.match.text}”
                          </span>
                        ) : null}
                      </span>
                    </a>
                  )}
                  <span className="meeting-badges">
                    <StateBadge meeting={meeting} />
                    {meeting.is_test ? <Badge>{t("ui.library.test")}</Badge> : null}
                  </span>
                  <span className="meeting-tools">
                    <button type="button" className="icon-button" onClick={() => setRenaming(meeting.id)} title={t("ui.library.rename")} aria-label={t("ui.library.rename_of", { title: meeting.title })}>
                      <Pencil size={14} />
                    </button>
                    <button type="button" className="icon-button" onClick={() => setToDelete(meeting)} title={t("ui.library.to_trash")} aria-label={t("ui.library.delete", { title: meeting.title })}>
                      <Trash2 size={14} />
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
        </div>

        <Trash epoch={epoch} onRestored={() => onChanged()} onToast={onToast} />

        {toDelete ? (
          <ConfirmDialog
            title={t("ui.library.confirm_title", { title: toDelete.title })}
            text={t("ui.library.confirm")}
            confirmLabel={t("ui.library.to_trash")}
            danger
            onConfirm={() => onDelete(toDelete.id)}
            onClose={() => setToDelete(null)}
          />
        ) : null}
      </div>
    </section>
  );
}

function StateBadge({ meeting }) {
  const { t } = useI18n();
  if (meeting.state === "processing") return <Badge tone="red">{t("ui.library.processing")}</Badge>;
  if (meeting.state === "problem") return <Badge tone="warn">{t(meeting.status === "interrupted" ? "ui.library.interrupted" : "ui.library.failed")}</Badge>;
  if (meeting.state === "no_minutes") return <Badge tone="warn">{t("ui.library.no_minutes")}</Badge>;
  if (meeting.legacy) return <Badge tone="warn">{t("ui.library.legacy")}</Badge>;
  return meeting.state === "reviewed" ? <Badge>{t("ui.library.reviewed")}</Badge> : <Badge tone="red">{t("ui.library.draft")}</Badge>;
}

export function RenameForm({ title, onSave, onCancel }) {
  const { t } = useI18n();
  const [value, setValue] = useState(title || "");
  const ref = useRef(null);
  useEffect(() => ref.current?.select(), []);
  return (
    <form
      className="rename-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!value.trim() || value.trim() === title) onCancel();
        else onSave(value.trim());
      }}
    >
      <input
        ref={ref}
        type="text"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => e.key === "Escape" && onCancel()}
        maxLength={300}
        aria-label={t("ui.form.title")}
        autoFocus
      />
      <button type="submit" className="btn btn-primary btn-small" disabled={!value.trim()}>
        {t("ui.common.save")}
      </button>
      <button type="button" className="btn btn-quiet btn-small" onClick={onCancel}>
        {t("ui.common.cancel")}
      </button>
    </form>
  );
}

function Trash({ epoch, onRestored, onToast }) {
  const { t, formatDateTime, formatDuration } = useI18n();
  const [items, setItems] = useState([]);
  const [busy, setBusy] = useState("");
  useEffect(() => {
    api
      .listTrash()
      .then(setItems)
      .catch(() => setItems([]));
  }, [epoch]);
  if (!items.length) return null;
  const restore = async (name) => {
    setBusy(name);
    try {
      await api.restoreTrash(name);
      onToast({ type: "info", message: t("ui.trash.restored") });
      onRestored();
    } catch (err) {
      onToast({ type: "error", message: err.message });
    } finally {
      setBusy("");
    }
  };
  return (
    <details className="trash">
      <summary>
        <Trash2 size={13} /> {t("ui.trash.title", { n: items.length })}
        <ChevronDown size={13} className="run-notes-chevron" />
      </summary>
      <p className="form-note">{t("ui.trash.note")}</p>
      <ul>
        {items.map((m) => (
          <li key={m.name}>
            <span className="trash-copy">
              <strong>{m.title}</strong>
              <span className="meeting-sub">
                {formatDateTime(m.started_at)} · {formatDuration(m.duration_s)} · {t("ui.trash.deleted_at", { date: formatDateTime(m.deleted_at) })}
              </span>
            </span>
            <button type="button" className="btn btn-quiet btn-small" onClick={() => restore(m.name)} disabled={Boolean(busy)}>
              <RotateCcw size={13} /> {t("ui.trash.restore")}
            </button>
          </li>
        ))}
      </ul>
    </details>
  );
}
