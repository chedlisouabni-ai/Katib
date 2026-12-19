import { useEffect, useMemo, useState } from "react";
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
  Mic,
  Plus,
  Quote,
  RotateCcw,
  Send,
  Volume2,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { api, formatTimestamp } from "../api.js";
import { useI18n } from "../i18n.jsx";
import { AudioPlayer, Badge, CopyButton, Eyebrow } from "./common.jsx";
import { ActionRow, DecisionRow, QuestionRow } from "./MeetingItems.jsx";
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
      <span className="item-state state-verified">{t("ui.item.state_verified")}</span> {t("ui.legend.verified")}
      <span className="item-state state-uncertain">{t("ui.item.state_uncertain")}</span> {t("ui.legend.uncertain")}
      <span className="meta-chip owner-unknown">{t("ui.item.unknown")}</span> {t("ui.legend.unknown_owner")}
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

function Overview({ result, setTab, onSeek, onRefresh, onToast }) {
  const { t, languageName, formatPercent } = useI18n();
  const minutes = result.minutes || {};
  const decisions = minutes.decisions || [];
  const actions = minutes.action_items || [];
  const questions = minutes.open_questions || [];
  const topics = minutes.topics || [];
  const languages = Object.entries(result.languages || {}).filter(([, share]) => share > 0.02);
  const changed = () => onRefresh?.(result.meeting_id);
  const people = (minutes.participants || []).filter((p) => p?.name);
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
              <ActionRow key={item.id} item={item} index={i} {...common} />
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

function RegenerateMinutes({ result, onGenerateMinutes, primary = false }) {
  const { t, languageName } = useI18n();
  const [language, setLanguage] = useState(result.output_language || "fr");
  return (
    <div className="regenerate">
      <select value={language} onChange={(e) => setLanguage(e.target.value)} aria-label={t("ui.form.output_language")}>
        {OUTPUT_LANGUAGES.map((lang) => (
          <option key={lang} value={lang}>
            {languageName(lang)}
          </option>
        ))}
      </select>
      <button
        type="button"
        className={`btn btn-small ${primary ? "btn-primary" : "btn-secondary"}`}
        onClick={() => onGenerateMinutes?.(result.meeting_id, { output_language: language })}
      >
        {primary ? <FileText size={13} /> : <RotateCcw size={13} />}
        {primary ? t("ui.minutes.write") : t("ui.minutes.regenerate")}
      </button>
    </div>
  );
}

function MinutesView({ result, onGenerateMinutes }) {
  const { t } = useI18n();
  if (!result.has_minutes) {
    return (
      <div className="minutes-panel">
        <div className="block-empty minutes-empty">
          <FileText size={22} />
          <h3>{t("ui.minutes.none_title")}</h3>
          <p>{t("ui.minutes.none_text")}</p>
          <RegenerateMinutes result={result} onGenerateMinutes={onGenerateMinutes} primary />
        </div>
      </div>
    );
  }
  const method = result.minutes?.method;
  return (
    <div className="minutes-panel">
      <div className="panel-toolbar">
        <span className="toolbar-note">
          <FileText size={14} /> minutes.md
          {method ? <Badge>{t(`ui.method.${method}`)}</Badge> : null}
        </span>
        <div className="toolbar-right">
          <CopyButton text={result.minutes_md} label={t("ui.minutes.copy")} />
          <RegenerateMinutes result={result} onGenerateMinutes={onGenerateMinutes} />
        </div>
      </div>
      <div className="prose">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{result.minutes_md}</ReactMarkdown>
      </div>
    </div>
  );
}

function BriefView({ result }) {
  const { t } = useI18n();
  const paragraphs = String(result.brief_text || "")
    .split(/\n\s*\n/)
    .map((part) => part.trim())
    .filter(Boolean);
  return (
    <div className="brief-panel">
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
            <p>{result.output_language === "ar" ? t("err.tts_no_arabic") : t("ui.brief.no_audio")}</p>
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
  const ttsReady = Boolean(status?.tts_ready);
  const llmReady = Boolean(status?.llm_ready);

  useEffect(() => {
    setQuestion("");
    setAnswer(null);
    setError("");
  }, [result.meeting_id]);

  const ask = async (event) => {
    event.preventDefault();
    const text = question.trim();
    if (!text || loading) return;
    setLoading(true);
    setError("");
    setAnswer(null);
    try {
      setAnswer(await api.ask({ meeting_id: result.meeting_id, question: text, speak: speak && ttsReady }));
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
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
      <form className="ask-form" onSubmit={ask}>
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
            <button type="button" className="suggestion" key={s} onClick={() => setQuestion(s)}>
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
          <p className="answer-text">{answer.answer}</p>
          {answer.warnings?.length ? <p className="form-note">{answer.warnings.join(" ")}</p> : null}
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

function ProcessingInfo({ result }) {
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

function MeetingPage({ result, status, onNewMeeting, onReprocess, onGenerateMinutes, onRefresh, onToast }) {
  const { t, formatDate, formatDuration, languageName } = useI18n();
  const player = usePlayer();
  const [tab, setTab] = useState(null);
  const [focusTime, setFocusTime] = useState(null);
  const hasMinutes = Boolean(result.has_minutes);

  useEffect(() => {
    setTab(hasMinutes ? "overview" : "transcript");
    setFocusTime(null);
  }, [result.meeting_id, hasMinutes]);

  // Jump to a sentence: play the original from that time and show it in the transcript.
  const seek = (seconds) => {
    const time = Number(seconds);
    if (!Number.isFinite(time)) return;
    if (player?.src) player.seek(time);
    setFocusTime({ t: time, n: Math.random() });
    if (!player?.src) setTab("transcript");
  };

  const warnings = result.warnings || [];
  const minutes = result.minutes || {};

  return (
    <section className="results-section" id="output">
      <div className="shell">
        <div className="result-head">
          <div className="result-title-wrap">
            <Eyebrow>{t("ui.meeting.kicker")}</Eyebrow>
            <h2>{result.title || t("ui.meeting.untitled")}</h2>
            <div className="result-meta">
              <span>
                <CalendarDays size={13} />
                {formatDate(result.started_at)}
              </span>
              <span>
                <Clock3 size={13} />
                {formatDuration(result.duration_s)}
              </span>
              <span>
                <Languages size={13} />
                {languageName(result.language)}
              </span>
              <span className="result-id">{result.meeting_id}</span>
            </div>
          </div>
          <div className="result-actions">
            {result.transcript?.segments?.length ? (
              <button
                type="button"
                className="btn btn-quiet btn-small"
                onClick={() => onReprocess?.(result.meeting_id, { minutes: true, brief: true, output_language: result.output_language })}
                title={t("ui.meeting.reprocess_hint")}
              >
                <RotateCcw size={13} />
                {t("ui.meeting.reprocess")}
              </button>
            ) : null}
            <button type="button" className="btn btn-secondary btn-small" onClick={onNewMeeting}>
              <Plus size={14} />
              {t("ui.nav.new")}
            </button>
          </div>
        </div>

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

        <div className="result-tabs" role="tablist" aria-label={t("ui.meeting.views")}>
          {TABS.map(({ id, icon: Icon }) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              className={`result-tab${tab === id ? " is-active" : ""}`}
              onClick={() => setTab(id)}
              disabled={id === "overview" && !hasMinutes}
            >
              <Icon size={14} />
              {t(`ui.tab.${id}`)}
            </button>
          ))}
        </div>

        <div className="result-content" role="tabpanel">
          {tab === "overview" && hasMinutes ? <Overview result={result} setTab={setTab} onSeek={seek} onRefresh={onRefresh} onToast={onToast} /> : null}
          {tab === "transcript" ? <TranscriptView result={result} focusTime={focusTime} /> : null}
          {tab === "minutes" ? <MinutesView result={result} onGenerateMinutes={onGenerateMinutes} /> : null}
          {tab === "brief" ? <BriefView result={result} /> : null}
          {tab === "ask" ? <AskView result={result} status={status} onSeek={seek} /> : null}
          {tab === "info" ? <ProcessingInfo result={result} /> : null}
        </div>

        <div className="result-foot">
          <span>
            {t("ui.meeting.foot")}
            {result.audio_url ? ` ${t("ui.meeting.foot_audio")}` : ""}
            {minutes.model ? ` ${t("ui.meeting.foot_model", { model: minutes.model })}` : ""}
          </span>
        </div>
      </div>
    </section>
  );
}

export default function Results(props) {
  const { t } = useI18n();
  return (
    <PlayerProvider src={props.result.audio_url}>
      <MeetingPage {...props} />
      <PlayerBar title={t("ui.player.original")} />
    </PlayerProvider>
  );
}
