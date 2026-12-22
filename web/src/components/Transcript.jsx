import { memo, useEffect, useMemo, useRef, useState } from "react";
import { Crosshair, Search } from "lucide-react";

import { formatTimestamp } from "../api.js";
import { useI18n } from "../i18n.jsx";
import { buildIndex, locate } from "../wordsync.js";
import { CopyButton, EmptyState } from "./common.jsx";
import { usePlayer } from "./Player.jsx";

/** Lower case without accents, so "reunion" finds "Réunion". */
const fold = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

/**
 * Transcript synced with the original recording: the word being heard is highlighted,
 * the line follows the audio, a click on a word plays from that word and a click on a
 * time plays the whole line. Highlighting touches two DOM classes per frame instead of
 * re-rendering the list.
 */
export default function TranscriptView({ result, focusTime }) {
  const { t } = useI18n();
  const player = usePlayer();
  const segments = result.transcript?.segments || [];
  const [query, setQuery] = useState("");
  const [follow, setFollow] = useState(true);
  const listRef = useRef(null);
  const current = useRef({ seg: -1, word: -1, wordSeg: -1 });
  const userScrollAt = useRef(0);
  const index = useMemo(() => buildIndex(segments), [segments]);
  const hasAudio = Boolean(player?.src);

  const needle = fold(query.trim());
  const visible = useMemo(
    () =>
      segments
        .map((s, i) => ({ s, i }))
        .filter(({ s }) => !needle || fold(`${s.text} ${s.text_original || ""} ${s.text_raw || ""} ${s.speaker || ""}`).includes(needle)),
    [segments, needle],
  );

  // Highlight driven by the playback clock.
  useEffect(() => {
    if (!player?.subscribe) return undefined;
    const root = listRef.current;
    const apply = (time) => {
      const at = locate(index, time);
      const prev = current.current;
      if (at.seg === prev.seg && at.word === prev.word && at.wordSeg === prev.wordSeg) return;
      if (!root) return;
      if (prev.seg !== at.seg) {
        root.querySelector(`[data-seg="${prev.seg}"]`)?.classList.remove("is-live");
        const line = root.querySelector(`[data-seg="${at.seg}"]`);
        line?.classList.add("is-live");
        const quiet = Date.now() - userScrollAt.current > 4000;
        if (line && follow && quiet && player.playing) line.scrollIntoView({ block: "center", behavior: "smooth" });
      }
      root.querySelector(`[data-w="${prev.wordSeg}:${prev.word}"]`)?.classList.remove("is-word");
      if (at.word >= 0) root.querySelector(`[data-w="${at.wordSeg}:${at.word}"]`)?.classList.add("is-word");
      current.current = at;
    };
    apply(player.now());
    return player.subscribe(apply);
  }, [player, index, follow, visible]);

  // A timestamp clicked elsewhere on the page (evidence, topic, answer).
  useEffect(() => {
    if (focusTime == null) return;
    const at = locate(index, focusTime.t + 0.001);
    const target = at.seg >= 0 ? at.seg : 0;
    window.setTimeout(() => listRef.current?.querySelector(`[data-seg="${target}"]`)?.scrollIntoView({ block: "center" }), 60);
  }, [focusTime, index]);

  const onScroll = () => {
    userScrollAt.current = Date.now();
  };

  return (
    <div className="transcript-panel">
      <div className="panel-toolbar">
        <label className="search-field">
          <Search size={14} />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t("ui.transcript.search")}
            aria-label={t("ui.transcript.search")}
          />
        </label>
        <div className="toolbar-right">
          {hasAudio ? (
            <button
              type="button"
              className={`btn btn-small ${follow ? "btn-secondary" : "btn-quiet"}`}
              onClick={() => {
                setFollow(!follow);
                userScrollAt.current = 0;
              }}
              aria-pressed={follow}
              title={t("ui.transcript.follow_hint")}
            >
              <Crosshair size={13} />
              {t("ui.transcript.follow")}
            </button>
          ) : null}
          <CopyButton text={result.transcript_text} label={t("ui.transcript.copy")} />
          <span className="line-count">{needle ? t("ui.transcript.found", { n: visible.length, total: segments.length }) : t("ui.transcript.segments", { n: segments.length })}</span>
        </div>
      </div>
      {hasAudio ? <p className="transcript-hint">{t("ui.transcript.hint")}</p> : <p className="transcript-hint">{t("ui.transcript.no_audio")}</p>}

      {visible.length ? (
        <ol className="transcript-list" ref={listRef} onWheel={onScroll} onTouchMove={onScroll}>
          {visible.map(({ s, i }) => (
            <Line key={s.id ?? i} seg={s} index={i} hasAudio={hasAudio} onSeek={player?.seek} />
          ))}
        </ol>
      ) : (
        <EmptyState icon={Search} title={segments.length ? t("ui.transcript.no_match") : t("ui.transcript.empty")}>
          {segments.length ? t("ui.transcript.no_match_hint") : t("ui.transcript.empty_hint")}
        </EmptyState>
      )}
    </div>
  );
}

const Line = memo(function Line({ seg, index, hasAudio, onSeek }) {
  const { t, languageName } = useI18n();
  const words = seg.words || [];
  const changed = seg.text_raw && seg.text_raw !== seg.text;
  const redecoded = Boolean(seg.text_first_pass);
  return (
    <li className="transcript-line" data-seg={index}>
      <button
        type="button"
        className="transcript-time"
        onClick={() => hasAudio && onSeek?.(seg.t_start)}
        disabled={!hasAudio}
        title={hasAudio ? t("ui.transcript.play_from", { time: formatTimestamp(seg.t_start) }) : undefined}
      >
        {formatTimestamp(seg.t_start)}
      </button>
      <div className="transcript-body">
        {seg.speaker ? (
          <strong className={`transcript-speaker${seg.speaker_uncertain ? " is-unsure" : ""}`} title={seg.speaker_uncertain ? t("ui.transcript.unsure_voice") : undefined}>
            {seg.speaker}
            {seg.speaker_uncertain ? " ?" : ""}
          </strong>
        ) : null}
        <span className="transcript-text">
          {words.length && hasAudio
            ? words.map((w, wi) => (
                <span
                  key={wi}
                  className={`w${w.p !== undefined && w.p < 0.5 ? " is-unsure" : ""}`}
                  data-w={`${index}:${wi}`}
                  onClick={() => onSeek?.(w.s)}
                  title={w.p !== undefined && w.p < 0.5 ? t("ui.transcript.unsure_word") : undefined}
                >
                  {w.w}{" "}
                </span>
              ))
            : seg.text}
        </span>
        {seg.text_original ? (
          <span className="transcript-original" dir="rtl" lang="ar">
            {seg.text_original}
          </span>
        ) : null}
        {changed ? <span className="transcript-note">{t("ui.transcript.corrected", { text: seg.text_raw })}</span> : null}
        {redecoded ? (
          <span className="transcript-note" title={seg.text_first_pass}>
            {t("ui.transcript.redecoded", { lang: languageName(seg.redecode?.lang) })}
          </span>
        ) : null}
      </div>
      {seg.lang ? (
        <span className={`lang-tag lang-${seg.lang}`} title={seg.mix?.length ? t("ui.transcript.also", { langs: seg.mix.map(languageName).join(", ") }) : undefined}>
          {seg.lang === "aeb" ? "darija" : seg.lang}
          {seg.mix?.length ? "+" : ""}
        </span>
      ) : null}
    </li>
  );
});
