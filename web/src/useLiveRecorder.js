import { useCallback, useEffect, useRef, useState } from "react";

import { liveUrl } from "./api.js";

const TARGET_RATE = 16000;
const CHUNK_SECONDS = 0.5;
const CHUNK_FRAMES = TARGET_RATE * CHUNK_SECONDS;

/**
 * Live recording with captions over one WebSocket (/api/live).
 *
 * The microphone is captured in the browser, downsampled to 16 kHz mono int16 PCM and
 * streamed in small binary frames to the local server. The server answers with caption
 * updates ({type: "caption", committed, draft, duration}). Stopping sends {"type": "stop"};
 * the server saves the recording, queues the full-quality processing job and replies
 * {"type": "saved", meeting_id, job_id}. The server also saves the recording when the page
 * closes or the connection drops: only {"type": "cancel"} throws it away.
 *
 * Errors are reported as codes (``ui.live.err.<code>`` in the catalog) or as text the
 * server already translated. The AudioContext is created inside the click that starts
 * the recording (browsers only allow sound capture to start from a user gesture), and a
 * long digital silence (muted or wrong microphone) raises a warning instead of producing
 * an empty meeting.
 */
const SILENCE_LEVEL = 0.004;
const SILENCE_WARN_S = 6;
export default function useLiveRecorder({ onFinish, onError } = {}) {
  const [recording, setRecording] = useState(false);
  const [finalizing, setFinalizing] = useState(false);
  const [segments, setSegments] = useState([]);
  const [draftText, setDraftText] = useState("");
  const [draftStart, setDraftStart] = useState(0);
  const [phase, setPhase] = useState(null);
  const [elapsedS, setElapsedS] = useState(0);
  const [level, setLevel] = useState(0);
  const [error, setError] = useState("");
  const [silent, setSilent] = useState(false);

  const socketRef = useRef(null);
  const streamRef = useRef(null);
  const contextRef = useRef(null);
  const processorRef = useRef(null);
  const sourceRef = useRef(null);
  const pendingRef = useRef([]);
  const pendingFrames = useRef(0);
  const startedAtRef = useRef(0);
  const clockRef = useRef(null);
  const finishedRef = useRef(false);
  const lastSoundRef = useRef(0);

  const report = useCallback(
    (message) => {
      setError(message);
      onError?.(Object.assign(new Error(message), { code: message }));
    },
    [onError],
  );

  const stopMedia = useCallback(() => {
    if (processorRef.current) {
      try {
        processorRef.current.onaudioprocess = null;
        processorRef.current.disconnect();
      } catch {
        // Already torn down.
      }
      processorRef.current = null;
    }
    if (sourceRef.current) {
      try {
        sourceRef.current.disconnect();
      } catch {
        // Already torn down.
      }
      sourceRef.current = null;
    }
    if (contextRef.current) {
      contextRef.current.close().catch(() => {});
      contextRef.current = null;
    }
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    window.clearInterval(clockRef.current);
    setLevel(0);
  }, []);

  const flush = useCallback(() => {
    const socket = socketRef.current;
    if (!socket || socket.readyState !== WebSocket.OPEN || !pendingFrames.current) return;
    const merged = new Int16Array(pendingFrames.current);
    let offset = 0;
    for (const chunk of pendingRef.current) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }
    pendingRef.current = [];
    pendingFrames.current = 0;
    socket.send(merged.buffer);
  }, []);

  const reset = () => {
    setSegments([]);
    setDraftText("");
    setDraftStart(0);
    setElapsedS(0);
    setError("");
    setSilent(false);
    pendingRef.current = [];
    pendingFrames.current = 0;
    finishedRef.current = false;
  };

  const start = useCallback(
    async ({ title = "", language = "auto", output_language = "fr", diarize = false, auto_minutes = true, glossary = "", agenda = "", deviceId = "" } = {}) => {
      if (recording || finalizing) return;
      reset();
      if (!navigator.mediaDevices?.getUserMedia) {
        report("mic_unsupported");
        return;
      }
      // Created during the click: an AudioContext made later may stay suspended.
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const context = new AudioCtx();
      context.resume().catch(() => {});
      contextRef.current = context;
      let stream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            channelCount: 1,
            ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
          },
        });
      } catch (err) {
        context.close().catch(() => {});
        contextRef.current = null;
        report(err?.name === "NotAllowedError" ? "mic_denied" : err?.name === "NotFoundError" || err?.name === "OverconstrainedError" ? "mic_missing" : "mic_failed");
        return;
      }
      streamRef.current = stream;

      const socket = new WebSocket(
        liveUrl({
          title,
          language,
          output_language,
          diarize: diarize ? "true" : "false",
          auto_minutes: auto_minutes ? "true" : "false",
          glossary: glossary.slice(0, 2000), // in the address of the socket: keep it short
          agenda: agenda.slice(0, 2000),
        }),
      );
      socket.binaryType = "arraybuffer";
      socketRef.current = socket;
      setPhase("warming up");

      socket.onmessage = (event) => {
        const msg = JSON.parse(event.data);
        if (msg.type === "caption") {
          if (msg.committed?.length) {
            setSegments((prev) => [...prev, ...msg.committed.map((line, i) => ({ id: `${prev.length + i}`, ...line }))]);
            setDraftStart(msg.committed[msg.committed.length - 1].t_end);
          }
          setDraftText(msg.draft || "");
          setPhase("decoding");
        } else if (msg.type === "captions") {
          setPhase(msg.state === "paused" ? "paused" : "decoding");
        } else if (msg.type === "warning") {
          setPhase("no-captions");
          setError(msg.message);
        } else if (msg.type === "error") {
          finishedRef.current = true; // the reason is known: no "connection lost" on top of it
          stopMedia();
          setRecording(false);
          setFinalizing(false);
          report(msg.message);
        } else if (msg.type === "saved") {
          finishedRef.current = true;
          setFinalizing(false);
          onFinish?.({ job_id: msg.job_id, meeting_id: msg.meeting_id });
        }
      };
      socket.onclose = () => {
        socketRef.current = null;
        if (!finishedRef.current) {
          stopMedia();
          setRecording(false);
          setFinalizing(false);
          report("connection_lost");
        }
      };
      socket.onopen = () => {
        context.resume().catch(() => {});
        const source = context.createMediaStreamSource(stream);
        sourceRef.current = source;
        const processor = context.createScriptProcessor(4096, 1, 1);
        processorRef.current = processor;
        processor.onaudioprocess = (event) => {
          const input = event.inputBuffer.getChannelData(0);
          const ratio = context.sampleRate / TARGET_RATE;
          const outLength = Math.floor(input.length / ratio);
          if (!outLength) return;
          const out = new Int16Array(outLength);
          let peak = 0;
          for (let i = 0; i < outLength; i += 1) {
            // Average the samples that fall into each output slot (simple low-pass).
            const from = Math.floor(i * ratio);
            const to = Math.min(input.length, Math.floor((i + 1) * ratio));
            let sum = 0;
            for (let j = from; j < to; j += 1) sum += input[j];
            const value = to > from ? sum / (to - from) : 0;
            peak = Math.max(peak, Math.abs(value));
            const clamped = Math.max(-1, Math.min(1, value));
            out[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
          }
          setLevel(Math.min(1, peak * 1.6));
          const now = Date.now();
          if (peak > SILENCE_LEVEL) {
            lastSoundRef.current = now;
            setSilent(false);
          } else if (now - lastSoundRef.current > SILENCE_WARN_S * 1000) {
            setSilent(true);
          }
          pendingRef.current.push(out);
          pendingFrames.current += out.length;
          if (pendingFrames.current >= CHUNK_FRAMES) flush();
        };
        source.connect(processor);
        // The processor must be connected to fire, but must stay silent.
        const mute = context.createGain();
        mute.gain.value = 0;
        processor.connect(mute);
        mute.connect(context.destination);

        startedAtRef.current = Date.now();
        lastSoundRef.current = Date.now();
        clockRef.current = window.setInterval(() => setElapsedS((Date.now() - startedAtRef.current) / 1000), 500);
        setRecording(true);
      };
    },
    [finalizing, flush, onFinish, recording, report, stopMedia],
  );

  const stop = useCallback(() => {
    const socket = socketRef.current;
    if (!socket || finalizing) return;
    setFinalizing(true);
    setRecording(false);
    flush();
    stopMedia();
    if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "stop" }));
  }, [finalizing, flush, stopMedia]);

  const cancel = useCallback(() => {
    finishedRef.current = true; // on purpose: no error message
    stopMedia();
    const socket = socketRef.current;
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "cancel" })); // the server closes
    else socket?.close();
    socketRef.current = null;
    setRecording(false);
    setFinalizing(false);
    reset();
    finishedRef.current = true; // reset() cleared it; the socket closes after this
  }, [stopMedia]);

  useEffect(
    () => () => {
      finishedRef.current = true;
      stopMedia();
      socketRef.current?.close();
    },
    [stopMedia],
  );

  return {
    recording,
    finalizing,
    level,
    error,
    silent,
    segments,
    draft: draftText ? [{ t_start: draftStart, text: draftText }] : [],
    phase,
    elapsedS,
    start,
    stop,
    cancel,
    clearError: () => setError(""),
  };
}
