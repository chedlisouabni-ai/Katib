import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { Pause, Play, RotateCcw, RotateCw, Volume1, Volume2, VolumeX } from "lucide-react";

import { formatTimestamp } from "../api.js";
import { useI18n } from "../i18n.jsx";

/**
 * One audio element for the meeting page: the original recording (the WAV Katib
 * transcribed, so the transcript times match it exactly). The bar stays visible across
 * the tabs; the transcript subscribes to the playback clock to highlight words without
 * re-rendering the page sixty times a second.
 */
const PlayerContext = createContext(null);
const RATES = [0.75, 1, 1.25, 1.5, 2];

export function PlayerProvider({ src, children }) {
  const audioRef = useRef(null);
  const listeners = useRef(new Set());
  const frame = useRef(0);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [volume, setVolumeState] = useState(() => {
    try {
      const saved = Number(localStorage.getItem("katib-volume"));
      return Number.isFinite(saved) && saved > 0 ? Math.min(1, saved) : 1;
    } catch {
      return 1;
    }
  });
  const [muted, setMuted] = useState(false);
  const [rate, setRateState] = useState(1);
  const [failed, setFailed] = useState(false);
  // play() is rejected with AbortError when a pause or a new position interrupts it: not a failure.
  const onPlayError = useCallback((error) => error?.name !== "AbortError" && setFailed(true), []);

  const emit = useCallback((t) => {
    listeners.current.forEach((fn) => fn(t));
  }, []);

  // Precise clock while playing (requestAnimationFrame), coarse state for the bar.
  useEffect(() => {
    let lastShown = -1;
    const loop = () => {
      const audio = audioRef.current;
      if (audio) {
        const t = audio.currentTime;
        emit(t);
        if (Math.abs(t - lastShown) >= 0.25) {
          lastShown = t;
          setTime(t);
        }
      }
      frame.current = window.requestAnimationFrame(loop);
    };
    if (playing) frame.current = window.requestAnimationFrame(loop);
    return () => window.cancelAnimationFrame(frame.current);
  }, [playing, emit]);

  useEffect(() => {
    setPlaying(false);
    setTime(0);
    setDuration(0);
    setFailed(false);
  }, [src]);

  useEffect(() => {
    if (audioRef.current) {
      audioRef.current.volume = volume;
      audioRef.current.muted = muted;
      audioRef.current.defaultPlaybackRate = rate; // kept when the source is loaded again
      audioRef.current.playbackRate = rate;
    }
  }, [volume, muted, rate, src]);

  const api = useMemo(() => {
    const audio = () => audioRef.current;
    return {
      seek: (t, { play = true } = {}) => {
        const el = audio();
        if (!el || !Number.isFinite(Number(t))) return;
        el.currentTime = Math.max(0, Number(t)); // exact decimal time
        setTime(el.currentTime);
        emit(el.currentTime);
        if (play) el.play().catch(onPlayError);
      },
      toggle: () => {
        const el = audio();
        if (!el) return;
        if (el.paused) el.play().catch(onPlayError);
        else el.pause();
      },
      skip: (delta) => {
        const el = audio();
        if (!el) return;
        el.currentTime = Math.max(0, Math.min(el.duration || Infinity, el.currentTime + delta));
        setTime(el.currentTime);
        emit(el.currentTime);
      },
      setVolume: (v) => {
        setVolumeState(v);
        setMuted(v === 0);
        try {
          localStorage.setItem("katib-volume", String(v));
        } catch {
          // ignore
        }
      },
      toggleMute: () => setMuted((m) => !m),
      setRate: setRateState,
      subscribe: (fn) => {
        listeners.current.add(fn);
        return () => listeners.current.delete(fn);
      },
      now: () => audio()?.currentTime || 0,
    };
  }, [emit, onPlayError]);

  const value = { ...api, src, playing, time, duration, volume, muted, rate, failed };

  return (
    <PlayerContext.Provider value={value}>
      {src ? (
        <audio
          ref={audioRef}
          src={src}
          preload="auto"
          onPlay={() => setPlaying(true)}
          onPause={() => {
            setPlaying(false);
            if (audioRef.current) {
              setTime(audioRef.current.currentTime);
              emit(audioRef.current.currentTime);
            }
          }}
          onSeeked={() => audioRef.current && emit(audioRef.current.currentTime)}
          onLoadedMetadata={(e) => setDuration(Number.isFinite(e.currentTarget.duration) ? e.currentTarget.duration : 0)}
          onEnded={() => setPlaying(false)}
          onError={() => setFailed(true)}
          hidden
        />
      ) : null}
      {children}
    </PlayerContext.Provider>
  );
}

export function usePlayer() {
  return useContext(PlayerContext);
}

export function PlayerBar({ title }) {
  const { t } = useI18n();
  const player = usePlayer();
  const [scrub, setScrub] = useState(null);

  // Space plays or pauses, the arrows move by 5 seconds, unless a control has the focus.
  useEffect(() => {
    if (!player?.src) return undefined;
    const onKey = (event) => {
      const tag = event.target?.tagName;
      if (["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(tag) || event.target?.isContentEditable) return;
      if (event.ctrlKey || event.altKey || event.metaKey || document.querySelector("dialog[open]")) return;
      if (event.code === "Space") player.toggle();
      else if (event.code === "ArrowLeft") player.skip(-5);
      else if (event.code === "ArrowRight") player.skip(5);
      else return;
      event.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [player]);

  if (!player?.src) return null;
  const shown = scrub ?? player.time;
  const percent = player.duration > 0 ? Math.min(100, (shown / player.duration) * 100) : 0;
  const VolumeIcon = player.muted || player.volume === 0 ? VolumeX : player.volume < 0.5 ? Volume1 : Volume2;

  return (
    <div className={`player-bar${player.failed ? " is-failed" : ""}`} role="region" aria-label={t("ui.player.region")}>
      <div className="player-bar-inner shell">
        <div className="player-buttons">
          <button type="button" className="icon-button" onClick={() => player.skip(-5)} aria-label={t("ui.player.back5")} title={t("ui.player.back5")}>
            <RotateCcw size={15} />
          </button>
          <button type="button" className="player-toggle" onClick={player.toggle} aria-label={player.playing ? t("ui.player.pause") : t("ui.player.play")}>
            {player.playing ? <Pause size={15} fill="currentColor" /> : <Play size={15} fill="currentColor" />}
          </button>
          <button type="button" className="icon-button" onClick={() => player.skip(5)} aria-label={t("ui.player.forward5")} title={t("ui.player.forward5")}>
            <RotateCw size={15} />
          </button>
        </div>
        <div className="player-track">
          <div className="player-row">
            <span className="player-label">{player.failed ? t("ui.player.failed") : title || t("ui.player.original")}</span>
            <span className="player-time">
              {formatTimestamp(shown)} / {formatTimestamp(player.duration)}
            </span>
          </div>
          <input
            type="range"
            className="player-range"
            min="0"
            max={player.duration || 0}
            step="0.01"
            value={Math.min(shown, player.duration || 0)}
            onChange={(e) => setScrub(Number(e.target.value))}
            onPointerUp={(e) => {
              player.seek(Number(e.currentTarget.value), { play: player.playing });
              setScrub(null);
            }}
            onKeyUp={(e) => {
              player.seek(Number(e.currentTarget.value), { play: player.playing });
              setScrub(null);
            }}
            style={{ "--played": `${percent}%` }}
            aria-label={t("ui.player.position")}
          />
        </div>
        <div className="player-extras">
          <button type="button" className="icon-button" onClick={player.toggleMute} aria-label={t("ui.player.mute")} title={t("ui.player.mute")}>
            <VolumeIcon size={15} />
          </button>
          <input
            type="range"
            className="player-volume"
            min="0"
            max="1"
            step="0.05"
            value={player.muted ? 0 : player.volume}
            onChange={(e) => player.setVolume(Number(e.target.value))}
            aria-label={t("ui.player.volume")}
          />
          <select
            className="player-rate"
            value={player.rate}
            onChange={(e) => player.setRate(Number(e.target.value))}
            aria-label={t("ui.player.speed")}
          >
            {RATES.map((r) => (
              <option key={r} value={r}>
                {r}×
              </option>
            ))}
          </select>
        </div>
      </div>
    </div>
  );
}
