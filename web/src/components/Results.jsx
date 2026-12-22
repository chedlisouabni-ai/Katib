import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CalendarDays,
  CheckCircle2,
  ChevronDown,
  Clock3,
  Cpu,
  Download,
  FileText,
  Languages,
  ListChecks,
  MessageCircle,
  History,
  Mic,
  Pencil,
  Play,
  Quote,
  RotateCcw,
  Send,
  Trash2,
  UsersRound,
  Volume2,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { api, formatTimestamp } from "../api.js";
import { useI18n } from "../i18n.jsx";
import { useJobs } from "../jobs.jsx";
import { AudioPlayer, Badge, ConfirmDialog, CopyButton, Dialog, Eyebrow, Notice } from "./common.jsx";
import JobProgress from "./JobProgress.jsx";
import { RenameForm } from "./Library.jsx";
import { ActionRow, DecisionRow, KeyPointRow, QuestionRow } from "./MeetingItems.jsx";
import { PlayerBar, PlayerProvider, usePlayer } from "./Player.jsx";
import TranscriptView from "./Transcript.jsx";

const TABS = [
  { id: "overview", icon: ListChecks },
  { id: "transcript", icon: Mic },
  { id: "minutes", icon: FileText },
  { id: "brief", icon: Volume2 },
  { id: "ask", icon: MessageCircle },
  { id: "info", icon: Cpu },
];
const OUTPUT_LANGUAGES = ["fr", "en", "ar"];
const EXPORTS = ["md", "txt", "whatsapp", "docx", "pdf", "json"];

function ReviewBanner({ result, onRefresh, onToast }) {
  const { t } = useI18n();
  const minutes = result.minutes;
  const [busy, setBusy] = useState(false);
  if (!minutes) return null;
  const reviewed = minutes.status === "reviewed";
  const toggle = async () => {
    setBusy(true);
    try {
      await api.review(result.meeting_id, !reviewed);
      onRefresh?.(result.meeting_id);
    } catch (error) {
      onToast?.({ type: "error", message: error.message });
    } finally {
      setBusy(false);
    }
  };
  const note = minutes.legacy ? t("ui.review.legacy") : minutes.method === "rules" ? t("ui.review.rules") : t("ui.review.default");
  return (
    <div className={`review-banner${reviewed ? " is-reviewed" : ""}`}>
      <span className="review-icon">{reviewed ? <CheckCircle2 size={16} /> : <AlertTriangle size={16} />}</span>
      <div className="review-copy">
        <strong>{reviewed ? t("ui.review.reviewed") : t("ui.review.draft")}</strong>
        <span>{note}</span>
      </div>
      <button type="button" className={`btn btn-small ${reviewed ? "btn-quiet" : "btn-primary"}`} onClick={toggle} disabled={busy}>
        {reviewed ? t("ui.review.back_to_draft") : t("ui.review.mark")}
      </button>
    </div>
  );
}

function Legend() {
  const { t } = useI18n();
  return (
    <p className="item-legend">
      <span>
        <span className="item-state state-verified">{t("ui.item.state_verified")}</span> {t("ui.legend.verified")}
      </span>
      <span>
        <span className="item-state state-uncertain">{t("ui.item.state_uncertain")}</span> {t("ui.legend.uncertain")}
      </span>
      <span>
        <span className="meta-chip owner-unknown">{t("ui.item.unknown")}</span> {t("ui.legend.unknown_owner")}
      </span>
    </p>
  );
}

function Block({ index, title, count, empty, children }) {
  return (
    <section className="block">
      <div className="block-head">
        <h3>
          <span className="block-index">{index}</span>
          {title}
        </h3>
        <span className="block-count">{count}</span>
      </div>
      {count ? children : <p className="block-empty">{empty}</p>}
    </section>
  );
}

function Overview({ result, setTab, onSeek, onRefresh, onStartJob, onToast }) {
  const { t, languageName, formatPercent } = useI18n();
  const minutes = result.minutes || {};
  const decisions = minutes.decisions || [];
  const actions = minutes.action_items || [];
  const questions = minutes.open_questions || [];
  const topics = minutes.topics || [];
  const keyPoints = minutes.key_points || [];
  const languages = Object.entries(result.languages || {}).filter(([, share]) => share > 0.02);
  const changed = () => onRefresh?.(result.meeting_id);
  const people = (minutes.participants || []).filter((p) => p?.name);
  const names = [...new Set([...people.map((p) => p.name), ...actions.map((a) => a.owner)].filter(Boolean))];
  const common = { meetingId: result.meeting_id, onChanged: changed, onToast, onSeek };

  return (
    <div className="overview-grid">
      <div className="overview-main">
        <ReviewBanner result={result} onRefresh={onRefresh} onToast={onToast} />

        <div className="summary-panel">
          <span className="panel-kicker">{t("ui.meeting.summary")}</span>
          <p className="summary-text">{minutes.summary || t("ui.meeting.no_summary")}</p>
          {people.length ? (
            <div className="participants">
              <span className="participants-label">{t("ui.meeting.people")}</span>
              <div className="participant-list">
                {people.map((person) => (
                  <Badge key={person.name}>{person.name}</Badge>
                ))}
              </div>
            </div>
          ) : null}
        </div>

        <Legend />

        {keyPoints.length ? (
          <section className="block">
            <div className="block-head">
              <h3>{t("ui.meeting.key_points")}</h3>
              <span className="block-count">{keyPoints.length}</span>
            </div>
            <ul className="key-point-list">
              {keyPoints.map((item) => (
                <KeyPointRow key={item.id} item={item} {...common} />
              ))}
            </ul>
          </section>
        ) : null}

        <Block index="01" title={t("ui.meeting.decisions")} count={decisions.length} empty={t("ui.meeting.no_decisions")}>
          <ol className="decision-list">
            {decisions.map((item, i) => (
              <DecisionRow key={item.id} item={item} index={i} {...common} />
            ))}
          </ol>
        </Block>
        <Block index="02" title={t("ui.meeting.actions")} count={actions.length} empty={t("ui.meeting.no_actions")}>
          <ul className="action-list">
            {actions.map((item, i) => (
              <ActionRow key={item.id} item={item} index={i} people={names} {...common} />
            ))}
          </ul>
        </Block>
        <Block index="03" title={t("ui.meeting.questions")} count={questions.length} empty={t("ui.meeting.no_questions")}>
          <ul className="question-list">
            {questions.map((item) => (
              <QuestionRow key={item.id} item={item} {...common} />
            ))}
          </ul>
        </Block>
      </div>

      <aside className="overview-side">
        <div className="side-card">
          <span className="side-kicker">{t("ui.meeting.at_a_glance")}</span>
          <div className="stat-grid">
            <Stat value={decisions.length} label={t("ui.meeting.decisions")} />
            <Stat value={actions.length} label={t("ui.meeting.actions")} />
            <Stat value={questions.length} label={t("ui.meeting.questions_short")} />
            <Stat value={topics.length || "—"} label={t("ui.meeting.topics")} />
          </div>
          {languages.length ? (
            <p className="side-languages">
              <Languages size={13} />{" "}
              {languages
                .sort((a, b) => b[1] - a[1])
                .map(([lang, share]) => `${languageName(lang)} ${formatPercent(share)}`)
                .join(" · ")}
            </p>
          ) : null}
        </div>

        {topics.length ? (
          <div className="side-card">
            <span className="side-kicker">{t("ui.meeting.topics")}</span>
            <ul className="topic-list">
              {topics.map((topic, index) => (
                <li key={`${topic.title}-${index}`}>
                  <div className="topic-head">
                    <strong>{topic.title}</strong>
                    <button type="button" className="evidence-seek" onClick={() => onSeek(topic.t_start)}>
                      {formatTimestamp(topic.t_start)}–{formatTimestamp(topic.t_end)}
                    </button>
                  </div>
                  {topic.summary ? <p>{topic.summary}</p> : null}
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        <ExportCard result={result} />

        <div className="side-card speakers-card">
          <span className="side-kicker">{t("ui.meeting.voices")}</span>
          <p>{t("ui.speakers.intro")}</p>
          {result.diarization ? <p className="form-note">{t("ui.speakers.approximate")}</p> : null}
          <SpeakerManager result={result} onRefresh={onRefresh} onToast={onToast} />
          <VoicesOffer result={result} onStartJob={onStartJob} onToast={onToast} />
        </div>

        <div className="side-card ask-card">
          <span className="ask-card-icon">
            <MessageCircle size={17} />
          </span>
          <h3>{t("ui.ask.card_title")}</h3>
          <p>{t("ui.ask.card_text")}</p>
          <button type="button" className="text-link" onClick={() => setTab("ask")}>
            {t("ui.ask.card_button")}
            <ArrowRight size={14} />
          </button>
        </div>
      </aside>
    </div>
  );
}

function Stat({ value, label }) {
  return (
    <div className="stat">
      <span className="stat-value">{value}</span>
      <span className="stat-label">{label}</span>
    </div>
  );
}

function ExportCard({ result }) {
  const { t } = useI18n();
  if (!result.minutes) return null;
  return (
    <div className="side-card export-card">
      <span className="side-kicker">{t("ui.export.title")}</span>
      <div className="export-grid">
        {EXPORTS.map((fmt) => (
          <a key={fmt} className="btn btn-quiet btn-small" href={api.exportUrl(result.meeting_id, fmt)} download>
            <Download size={13} />
            {t(`ui.export.${fmt}`)}
          </a>
        ))}
        {result.brief_url ? (
          <a className="btn btn-quiet btn-small" href={api.exportUrl(result.meeting_id, "ogg")} download>
            <Volume2 size={13} />
            {t("ui.export.ogg")}
          </a>
        ) : null}
      </div>
    </div>
  );
}

function SpeakerManager({ result, onRefresh, onToast }) {
  const { t } = useI18n();
  const segments = result.transcript?.segments || [];
  const speakers = useMemo(() => Array.from(new Set(segments.map((s) => s.speaker).filter(Boolean))).sort(), [segments]);
  const [edits, setEdits] = useState({});
  const [saving, setSaving] = useState(false);
  useEffect(() => setEdits({}), [result.meeting_id, speakers.join("\u0000")]);

  const save = async () => {
    const mapping = {};
    Object.entries(edits).forEach(([key, value]) => {
      if (value.trim() && value.trim() !== key) mapping[key] = value.trim();
    });
    if (!Object.keys(mapping).length) return;
    setSaving(true);
    try {
      await api.updateSpeakers(result.meeting_id, mapping);
      onToast?.({ type: "info", message: t("ui.speakers.saved") });
      onRefresh?.(result.meeting_id);
    } catch (error) {
      onToast?.({ type: "error", message: error.message });
    } finally {
      setSaving(false);
    }
  };

  if (!speakers.length) return <div className="speaker-empty">{t("ui.speakers.none")}</div>;
  return (
    <div className="speaker-manager">
      <ul className="speaker-list">
        {speakers.map((speaker) => (
          <li key={speaker} className="speaker-row">
            <span className="speaker-label">{speaker}</span>
            <input
              type="text"
              className="speaker-input"
              value={edits[speaker] ?? ""}
              onChange={(e) => setEdits((prev) => ({ ...prev, [speaker]: e.target.value }))}
              placeholder={t("ui.speakers.new_name")}
              title={t("ui.speakers.rename", { name: speaker })}
            />
          </li>
        ))}
      </ul>
      <div className="speaker-actions">
        <button type="button" className="btn btn-primary btn-small" onClick={save} disabled={saving || !Object.values(edits).some((v) => v.trim())}>
          {saving ? t("ui.common.saving") : t("ui.speakers.save")}
        </button>
      </div>
    </div>
  );
}

/** Voices not separated yet: do it now, or get the model that is missing, in one click. */
function VoicesOffer({ result, onStartJob, onToast }) {
  const { t } = useI18n();
  const jobs = useJobs();
  if (!result.can_separate_voices && (result.voices_ready || result.diarization || !result.audio_url)) return null;
  const downloading = jobs.ofKind("download_model");
  const download = async () => {
    try {
      const { job_id } = await api.downloadVoice();
      jobs.follow({ id: job_id, kind: "download_model" });
    } catch (error) {
      onToast?.({ type: "error", message: error.message });
    }
  };
  return (
    <div className="voices-offer">
      <p className="form-note">{t(result.voices_ready ? "ui.speakers.can_separate" : "ui.speakers.model_missing")}</p>
      {result.voices_ready ? (
        <button type="button" className="btn btn-secondary btn-small" onClick={() => onStartJob(result.meeting_id, "process", { redo: "voices", minutes: Boolean(result.has_minutes), brief: Boolean(result.has_minutes), output_language: result.output_language })}>
          <UsersRound size={13} /> {t("ui.speakers.separate")}
        </button>
      ) : (
        <button type="button" className="btn btn-secondary btn-small" onClick={download} disabled={Boolean(downloading && downloading.status !== "error")}>
          <Download size={13} /> {downloading && downloading.status !== "error" ? t("ui.models.downloading") : t("ui.speakers.download_model")}
        </button>
      )}
    </div>
  );
}

/** Process again: what exactly, in which language. The present version is kept. */
function ReprocessDialog({ result, onStartJob, onClose }) {
  const { t, languageName } = useI18n();
  const hasText = Boolean(result.transcript?.segments?.length);
  const hasAudio = Boolean(result.audio_url);
  const choices = [
    { id: "minutes", can: hasText },
    { id: "voices", can: hasText && hasAudio && result.voices_ready, why: hasAudio ? "ui.reprocess.no_voice_model" : "ui.reprocess.no_audio" },
    { id: "transcript", can: hasAudio, why: "ui.reprocess.no_audio" },
  ];
  const [what, setWhat] = useState(choices.find((c) => c.can)?.id);
  const [language, setLanguage] = useState(result.output_language || "fr");
  const run = () => {
    const params = { minutes: true, brief: true, output_language: language };
    onStartJob(result.meeting_id, "process", what === "minutes" ? params : { ...params, redo: what });
    onClose();
  };
  return (
    <Dialog
      title={t("ui.meeting.reprocess")}
      onClose={onClose}
      actions={
        <button type="button" className="btn btn-primary btn-small" onClick={run} disabled={!what}>
          <RotateCcw size={13} /> {t("ui.reprocess.run")}
        </button>
      }
    >
      <div className="choice-list" role="radiogroup" aria-label={t("ui.meeting.reprocess")}>
        {choices.map((c) => (
          <label key={c.id} className={`choice${c.can ? "" : " is-disabled"}`}>
            <input type="radio" name="reprocess" value={c.id} checked={what === c.id} disabled={!c.can} onChange={() => setWhat(c.id)} />
            <span>
              <strong>{t(`ui.reprocess.${c.id}`)}</strong>
              <span className="form-note">{t(c.can ? `ui.reprocess.${c.id}_note` : c.why || "ui.transcript.empty")}</span>
            </span>
          </label>
        ))}
      </div>
      <label className="field">
        <span>{t("ui.form.output_language")}</span>
        <select value={language} onChange={(e) => setLanguage(e.target.value)}>
          {OUTPUT_LANGUAGES.map((lang) => (
            <option key={lang} value={lang}>
              {languageName(lang)}
              {lang === "ar" ? ` (${t("ui.form.text_only")})` : ""}
            </option>
          ))}
        </select>
      </label>
      {result.has_minutes ? <p className="form-note">{t("ui.reprocess.kept")}</p> : null}
    </Dialog>
  );
}

/** Earlier versions of the texts, kept before each new processing. */
function VersionsCard({ result, onRefresh, onToast }) {
  const { t, formatDateTime } = useI18n();
  const [asked, setAsked] = useState(null);
  if (!result.versions.length) return null;
  const restore = async (version) => {
    try {
      await api.restoreVersion(result.meeting_id, version.id);
      onToast?.({ type: "info", message: t("ui.versions.restored") });
      onRefresh?.(result.meeting_id);
    } catch (error) {
      onToast?.({ type: "error", message: error.message });
    }
  };
  return (
    <div className="side-card">
      <span className="side-kicker">
        <History size={13} /> {t("ui.versions.title")}
      </span>
      <p className="form-note">{t("ui.versions.note")}</p>
      <ul className="version-list">
        {result.versions.map((v) => (
          <li key={v.id}>
            <span>
              <strong>{formatDateTime(v.saved_at)}</strong>
              <span className="form-note">
                {v.method ? t("ui.versions.counts", { d: v.counts?.[0] ?? 0, a: v.counts?.[1] ?? 0, q: v.counts?.[2] ?? 0 }) : t("ui.versions.transcript_only")}
                {v.reviewed ? ` · ${t("ui.library.reviewed")}` : v.edited ? ` · ${t("ui.versions.edited")}` : ""}
              </span>
            </span>
            <button type="button" className="btn btn-quiet btn-small" onClick={() => setAsked(v)}>
              <RotateCcw size={13} /> {t("ui.versions.restore")}
            </button>
          </li>
        ))}
      </ul>
      {asked ? (
        <ConfirmDialog
          title={t("ui.versions.confirm", { date: formatDateTime(asked.saved_at) })}
          text={t("ui.versions.confirm_text")}
          confirmLabel={t("ui.versions.restore")}
          onConfirm={() => restore(asked)}
          onClose={() => setAsked(null)}
        />
      ) : null}
    </div>
  );
}

function MinutesView({ result, busy, onReprocess }) {
  const { t } = useI18n();
  if (!result.has_minutes) {
    return (
      <div className="minutes-panel">
        <div className="block-empty minutes-empty">
          <FileText size={22} />
          <h3>{t("ui.minutes.none_title")}</h3>
          <p>{t("ui.minutes.none_text")}</p>
          <button type="button" className="btn btn-primary btn-small" onClick={onReprocess} disabled={busy}>
            <FileText size={13} />
            {t("ui.minutes.write")}
          </button>
        </div>
      </div>
    );
  }
  const method = result.minutes?.method;
  return (
    <div className="minutes-panel">
      <div className="panel-toolbar">
        <span className="toolbar-note">
          <FileText size={14} /> {t("ui.tab.minutes")}
          {method ? <Badge>{t(`ui.method.${method}`)}</Badge> : null}
        </span>
        <div className="toolbar-right">
          <CopyButton text={result.minutes_md} label={t("ui.minutes.copy")} />
        </div>
      </div>
      <div className="prose">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{result.minutes_md}</ReactMarkdown>
      </div>
    </div>
  );
}

function BriefView({ result, busy, status, onStartJob }) {
  const { t } = useI18n();
  const canSpeak = result.output_language !== "ar" && Boolean(status?.tts_ready);
  const redo = result.has_minutes ? (
    <button type="button" className="btn btn-secondary btn-small" onClick={() => onStartJob(result.meeting_id, "brief", {})} disabled={busy}>
      <RotateCcw size={13} />
      {t(canSpeak ? "ui.brief.redo" : "ui.brief.redo_text")}
    </button>
  ) : null;
  const paragraphs = String(result.brief_text || "")
    .split(/\n\s*\n/)
    .map((part) => part.trim())
    .filter(Boolean);
  return (
    <div className="brief-panel">
      {result.brief_unverified || (result.brief_audio_stale && canSpeak) ? (
        <Notice icon={AlertTriangle} action={redo}>
          {t(result.brief_unverified ? "ui.brief.unverified" : "ui.brief.stale")}
        </Notice>
      ) : null}
      <div className="brief-copy">
        <span className="panel-kicker">{t("ui.tab.brief")}</span>
        {paragraphs.length ? (
          paragraphs.map((paragraph, index) => (
            <p key={index} className="brief-text">
              {paragraph}
            </p>
          ))
        ) : (
          <p className="block-empty">{t("ui.brief.none")}</p>
        )}
        <div className="brief-note">
          <Volume2 size={14} /> {t("ui.brief.local")}
        </div>
      </div>
      <div className="brief-side">
        {result.brief_url ? (
          <div className="brief-player">
            <AudioPlayer src={result.brief_url} label={t("ui.brief.listen")} />
          </div>
        ) : (
          <div className="side-card">
            <span className="side-kicker">{t("ui.brief.audio")}</span>
            <p>
              {result.output_language === "ar"
                ? t("err.tts_no_arabic")
                : status?.tts_ready
                  ? t("ui.brief.no_audio_yet")
                  : status?.tts_enabled === false
                    ? t("ui.brief.tts_off")
                    : t("ui.brief.no_audio")}
            </p>
            {canSpeak ? redo : null}
          </div>
        )}
        {result.brief_url ? (
          <a className="btn btn-quiet btn-small" href={api.exportUrl(result.meeting_id, "ogg")} download>
            <Download size={13} />
            {t("ui.export.ogg_whatsapp")}
          </a>
        ) : null}
      </div>
    </div>
  );
}

function AskView({ result, status, onSeek }) {
  const { t } = useI18n();
  const [question, setQuestion] = useState("");
  const [speak, setSpeak] = useState(false);
  const [answer, setAnswer] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const latest = useRef(0);
  const ttsReady = Boolean(status?.tts_ready);
  const llmReady = Boolean(status?.llm_ready);

  useEffect(() => {
    setQuestion("");
    setAnswer(null);
    setError("");
    setLoading(false);
    latest.current += 1; // an answer about another meeting that arrives late is dropped
  }, [result.meeting_id]);

  const ask = async (value) => {
    const text = value.trim();
    if (!text || loading) return;
    const turn = ++latest.current;
    setLoading(true);
    setError("");
    setAnswer(null);
    try {
      const next = await api.ask({ meeting_id: result.meeting_id, question: text, speak: speak && ttsReady });
      if (turn === latest.current) setAnswer({ ...next, question: text });
    } catch (err) {
      if (turn === latest.current) setError(err.message);
    } finally {
      if (turn === latest.current) setLoading(false);
    }
  };

  const suggestions = [t("ui.ask.s1"), t("ui.ask.s2"), t("ui.ask.s3")];
  const kicker = answer ? (answer.found ? t("ui.ask.answer") : answer.method === "retrieval_only" ? t("ui.ask.passages") : t("ui.ask.no_answer")) : "";

  return (
    <div className="ask-panel">
      <div className="ask-intro">
        <span className="panel-kicker">{t("ui.ask.kicker")}</span>
        <h3>{t("ui.ask.title")}</h3>
        <p>{t("ui.ask.intro")}</p>
      </div>
      <form
        className="ask-form"
        onSubmit={(event) => {
          event.preventDefault();
          ask(question);
        }}
      >
        <input
          type="text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={t("ui.ask.placeholder")}
          aria-label={t("ui.ask.label")}
          maxLength={500}
        />
        <button type="submit" className="btn btn-primary" disabled={!question.trim() || loading}>
          <Send size={14} />
          {loading ? t("ui.ask.searching") : t("ui.ask.submit")}
        </button>
      </form>
      <div className="ask-options">
        <div className="suggestion-row">
          {suggestions.map((s) => (
            <button
              type="button"
              className="suggestion"
              key={s}
              disabled={loading}
              onClick={() => {
                setQuestion(s);
                ask(s);
              }}
            >
              {s}
            </button>
          ))}
        </div>
        <label className={`switch${ttsReady ? "" : " is-disabled"}`}>
          <input type="checkbox" checked={speak && ttsReady} disabled={!ttsReady} onChange={(e) => setSpeak(e.target.checked)} />
          <span className="switch-track" aria-hidden="true">
            <span />
          </span>
          {t("ui.ask.speak")}
        </label>
      </div>
      {!llmReady ? <p className="ask-mode-note">{t("ui.ask.offline")}</p> : null}
      {loading ? (
        <div className="ask-loading" aria-live="polite">
          <span className="ask-dots" aria-hidden="true">
            <span />
            <span />
            <span />
          </span>
          {t("ui.ask.loading")}
        </div>
      ) : null}
      {error ? <p className="inline-error">{error}</p> : null}
      {answer ? (
        <div className={`answer-card${answer.found ? "" : " is-empty"}`}>
          <span className="answer-kicker">{kicker}</span>
          <p className="answer-question">{answer.question}</p>
          <p className="answer-text">{answer.answer}</p>
          {(answer.warnings || []).map((w) => (
            <p className="inline-warning" key={w}>
              <AlertTriangle size={14} /> {w}
            </p>
          ))}
          {answer.audio_url ? <AudioPlayer src={answer.audio_url} label={t("ui.ask.read")} /> : null}
          {answer.citations?.length ? (
            <div className="citations">
              <span className="citations-kicker">{t("ui.ask.sources")}</span>
              {answer.citations.map((c) => (
                <blockquote className="citation" key={c.segment_id}>
                  <Quote size={13} />
                  <div>
                    <p>
                      {c.speaker ? <strong>{c.speaker}: </strong> : null}“{c.quote}”
                    </p>
                    <button type="button" className="evidence-seek" onClick={() => onSeek(c.t_start)}>
                      [{formatTimestamp(c.t_start)}]
                    </button>
                  </div>
                </blockquote>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function ProcessingInfo({ result, onRefresh, onToast }) {
  const { t, formatDuration, languageName } = useI18n();
  const timings = result.timings;
  const models = result.models || {};
  const minutes = result.minutes || {};
  const segments = result.transcript?.segments || [];
  const redecoded = segments.filter((s) => s.text_first_pass).length;
  const corrected = segments.filter((s) => s.text_raw && s.text_raw !== s.text).length;
  const removed = minutes.removed_sentences || [];
  const calls = timings?.llm_calls || [];
  const rows = [
    [t("ui.info.asr"), [models.asr, models.asr_device, models.asr_compute_type].filter(Boolean).join(" · ") || "—"],
    [t("ui.info.llm"), minutes.model || timings?.llm_model || "—"],
    [t("ui.info.method"), minutes.method ? t(`ui.method.${minutes.method}`) : "—"],
    [t("ui.info.prompts"), [result.notes?.prompt, minutes.prompt].filter(Boolean).join(" · ") || "—"],
    [t("ui.info.tts"), models.tts || "—"],
    [t("ui.info.diarization"), result.diarization ? t("ui.info.diarization_on", { n: result.diarization.speakers }) : t("ui.info.off")],
    [t("ui.info.minutes_language"), languageName(result.output_language)],
    [t("ui.info.redecoded"), String(redecoded)],
    [t("ui.info.name_corrections"), String(corrected)],
    [t("ui.info.removed_sentences"), String(removed.length)],
  ];
  return (
    <div className="info-panel">
      <div className="side-card">
        <span className="side-kicker">{t("ui.info.models")}</span>
        <dl className="info-list">
          {rows.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      </div>
      <div className="side-card">
        <span className="side-kicker">{t("ui.info.timings")}</span>
        {timings ? (
          <>
            <dl className="info-list">
              {Object.entries(timings.stages_s || {}).map(([stage, secs]) => (
                <div key={stage}>
                  <dt>{t(`stage.${stage}`)}</dt>
                  <dd>{formatDuration(secs)}</dd>
                </div>
              ))}
              <div className="is-total">
                <dt>{t("ui.info.total")}</dt>
                <dd>{formatDuration(timings.total_s)}</dd>
              </div>
            </dl>
            <p className="form-note">
              {timings.realtime_factor ? t("ui.info.realtime", { x: timings.realtime_factor }) : ""}{" "}
              {Object.entries(timings.cold || {})
                .filter(([, cold]) => cold)
                .map(([name]) => t("ui.info.cold", { name: t(`ui.models.${name === "whisper" ? "whisper" : name === "llm" ? "llm" : "tts"}`) }))
                .join(" ")}
            </p>
            {calls.length ? (
              <p className="form-note">
                {t("ui.info.llm_calls", {
                  n: calls.length,
                  tokens: calls.reduce((sum, c) => sum + (c.output_tokens || 0), 0),
                  secs: Math.round(calls.reduce((sum, c) => sum + (c.wall_s || 0), 0)),
                })}
              </p>
            ) : null}
            {timings.gpu ? <p className="form-note">{t("ui.info.gpu", { name: timings.gpu.name, mb: timings.gpu.total_mb })}</p> : null}
          </>
        ) : (
          <p className="form-note">{t("ui.info.no_timings")}</p>
        )}
      </div>
      <VersionsCard result={result} onRefresh={onRefresh} onToast={onToast} />
      <RemovedItems result={result} onRefresh={onRefresh} onToast={onToast} />
      {removed.length ? (
        <div className="side-card">
          <span className="side-kicker">{t("ui.info.removed_title")}</span>
          <ul className="removed-list">
            {removed.map((r, i) => (
              <li key={i}>{typeof r === "string" ? r : r.sentence || r.text || JSON.stringify(r)}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

/** Items the reader removed: they can come back at any time. */
function RemovedItems({ result, onRefresh, onToast }) {
  const { t } = useI18n();
  if (!result.removed_items.length || !result.has_minutes) return null;
  const restore = async (id) => {
    try {
      await api.restoreItem(result.meeting_id, id);
      onRefresh?.(result.meeting_id);
    } catch (error) {
      onToast?.({ type: "error", message: error.message });
    }
  };
  return (
    <div className="side-card">
      <span className="side-kicker">{t("ui.removed.title")}</span>
      <ul className="version-list">
        {result.removed_items.map((item) => (
          <li key={`${item.id}-${item.removed_at}`}>
            <span>{item.text}</span>
            <button type="button" className="btn btn-quiet btn-small" onClick={() => restore(item.id)}>
              <RotateCcw size={13} /> {t("ui.removed.restore")}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function MeetingPage({ result, status, job, tab: wanted, onTab, onStartJob, onRefresh, onDelete, onToast }) {
  const { t, formatDateTime, formatDuration, languageName } = useI18n();
  const player = usePlayer();
  const { cancel } = useJobs();
  const [focusTime, setFocusTime] = useState(null);
  const [renaming, setRenaming] = useState(false);
  const [reprocessing, setReprocessing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const hasMinutes = Boolean(result.has_minutes);
  const hasText = Boolean(result.transcript?.segments?.length);
  const busy = Boolean(job);
  // recording the audio summary only reads the minutes: corrections stay possible
  const locked = busy && job.kind !== "brief" && job.stage !== "tts";
  const tab = wanted && (wanted !== "overview" || hasMinutes) ? wanted : hasMinutes ? "overview" : "transcript";
  const empty = !result.transcript; // nothing to show yet: only the progress, or how to continue

  useEffect(() => setFocusTime(null), [result.meeting_id]);

  // Jump to a sentence: play the original from that time and show it in the transcript.
  const seek = (seconds) => {
    const time = Number(seconds);
    if (!Number.isFinite(time)) return;
    if (player?.src) player.seek(time);
    setFocusTime({ t: time, n: Math.random() });
    if (!player?.src) onTab("transcript");
  };

  const rename = async (title) => {
    setRenaming(false);
    try {
      await api.patchMeeting(result.meeting_id, { title });
      onRefresh(result.meeting_id);
    } catch (error) {
      onToast({ type: "error", message: error.message });
    }
  };
  const processNow = () => onStartJob(result.meeting_id, "process", { minutes: true, brief: true, output_language: result.output_language });

  const warnings = result.warnings || [];
  const minutes = result.minutes || {};

  return (
    <section className="results-section" id="output">
      <div className="shell">
        <div className="result-head">
          <div className="result-title-wrap">
            <Eyebrow>{t("ui.meeting.kicker")}</Eyebrow>
            {renaming ? (
              <RenameForm title={result.title} onSave={rename} onCancel={() => setRenaming(false)} />
            ) : (
              <h2>
                {result.title || t("ui.meeting.untitled")}
                <button type="button" className="icon-button title-edit" onClick={() => setRenaming(true)} disabled={locked} title={t("ui.library.rename")} aria-label={t("ui.library.rename")}>
                  <Pencil size={14} />
                </button>
              </h2>
            )}
            <div className="result-meta">
              <span>
                <CalendarDays size={13} />
                {formatDateTime(result.started_at)}
              </span>
              <span>
                <Clock3 size={13} />
                {formatDuration(result.duration_s)}
              </span>
              {result.language && result.transcript ? (
                <span>
                  <Languages size={13} />
                  {languageName(result.language)}
                </span>
              ) : null}
            </div>
          </div>
          <div className="result-actions">
            {hasText || result.audio_url ? (
              <button type="button" className="btn btn-quiet btn-small" onClick={() => setReprocessing(true)} disabled={busy}>
                <RotateCcw size={13} />
                {t("ui.meeting.reprocess")}
              </button>
            ) : null}
            <button type="button" className="btn btn-quiet btn-small" onClick={() => setDeleting(true)} disabled={busy} title={t("ui.library.to_trash")}>
              <Trash2 size={13} />
              {t("ui.common.delete")}
            </button>
          </div>
        </div>

        {job ? (
          <JobProgress job={job} title={t(`ui.job.kind_${job.kind || "process"}`)} onCancel={() => cancel(job.id).catch((error) => onToast({ type: "error", message: error.message }))} />
        ) : result.last_error || empty ? (
          <Notice
            icon={AlertTriangle}
            tone={result.last_error ? "error" : "warn"}
            action={
              result.audio_url && !hasMinutes ? (
                <button type="button" className="btn btn-primary btn-small" onClick={processNow}>
                  <Play size={13} /> {t("ui.meeting.process_now")}
                </button>
              ) : null
            }
          >
            {result.last_error || t(result.audio_url ? "ui.meeting.not_processed" : "ui.meeting.nothing")}
          </Notice>
        ) : null}

        {warnings.length ? (
          <details className="run-notes">
            <summary>
              <AlertTriangle size={13} />
              {t("ui.meeting.notes", { n: warnings.length })}
              <ChevronDown size={13} className="run-notes-chevron" />
            </summary>
            <ul>
              {warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          </details>
        ) : null}

        {empty ? null : (
          <>
            <div className="result-tabs" role="tablist" aria-label={t("ui.meeting.views")}>
              {TABS.map(({ id, icon: Icon }) => (
                <button key={id} type="button" role="tab" aria-selected={tab === id} className={`result-tab${tab === id ? " is-active" : ""}`} onClick={() => onTab(id)} disabled={id === "overview" && !hasMinutes}>
                  <Icon size={14} />
                  {t(`ui.tab.${id}`)}
                </button>
              ))}
            </div>

            <div className="result-content" role="tabpanel">
              {tab === "overview" ? <Overview result={result} setTab={onTab} onSeek={seek} onRefresh={onRefresh} onStartJob={onStartJob} onToast={onToast} /> : null}
              {tab === "transcript" ? <TranscriptView result={result} focusTime={focusTime} /> : null}
              {tab === "minutes" ? <MinutesView result={result} busy={busy} onReprocess={() => setReprocessing(true)} /> : null}
              {tab === "brief" ? <BriefView result={result} busy={busy} status={status} onStartJob={onStartJob} /> : null}
              {tab === "ask" ? <AskView result={result} status={status} onSeek={seek} /> : null}
              {tab === "info" ? <ProcessingInfo result={result} onRefresh={onRefresh} onToast={onToast} /> : null}
            </div>

            <div className="result-foot">
              <span>
                {t("ui.meeting.foot")}
                {result.audio_url ? ` ${t("ui.meeting.foot_audio")}` : ""}
                {minutes.model ? ` ${t("ui.meeting.foot_model", { model: minutes.model })}` : ""}
              </span>
            </div>
          </>
        )}
      </div>
      {reprocessing ? <ReprocessDialog result={result} onStartJob={onStartJob} onClose={() => setReprocessing(false)} /> : null}
      {deleting ? (
        <ConfirmDialog
          title={t("ui.library.confirm_title", { title: result.title })}
          text={t("ui.library.confirm")}
          confirmLabel={t("ui.library.to_trash")}
          danger
          onConfirm={() => onDelete(result.meeting_id)}
          onClose={() => setDeleting(false)}
        />
      ) : null}
    </section>
  );
}

export default function Results(props) {
  return (
    <PlayerProvider src={props.result.audio_url}>
      <MeetingPage {...props} />
      <PlayerBar title={props.result.title} />
    </PlayerProvider>
  );
}
