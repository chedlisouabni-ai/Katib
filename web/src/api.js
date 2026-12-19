// Client for the local Katib API (FastAPI on 127.0.0.1). Every call stays on this machine.
const API = "/api";

// Interface language sent with every request: the server answers errors and warnings in it.
let uiLanguage = "en";
export function setApiLanguage(lang) {
  uiLanguage = lang || "en";
}

async function request(path, options = {}) {
  const headers = { ...(options.headers || {}), "X-Katib-Lang": uiLanguage };
  const response = await fetch(`${API}${path}`, { ...options, headers });
  if (!response.ok) {
    let message = `HTTP ${response.status}`;
    try {
      const body = await response.json();
      message = body.detail || body.error || message;
    } catch {
      // Keep the HTTP status fallback.
    }
    throw new Error(message);
  }
  return response.json();
}

const json = (method, body) => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body ?? {}),
});

const enc = encodeURIComponent;

// ------------------------------------------------------------ normalisers
function toStatus(health) {
  return {
    asr_ready: Boolean(health.asr?.local),
    asr_model: health.asr?.model || "large-v3-turbo",
    asr_device: health.asr?.cuda_devices > 0 ? "GPU" : "CPU",
    llm_ready: Boolean(health.llm?.ready),
    llm_model: health.llm?.name || "qwen2.5:7b-instruct",
    llm_error: health.llm?.error || null,
    tts_ready: Boolean(health.tts?.ok),
    tts_detail: health.tts?.detail || "",
    mic: health.mic,
    asr_loaded: health.asr?.loaded || [],
    ui_language: health.defaults?.ui_language || "en",
    asr_language: health.defaults?.language || "auto",
    output_language: health.defaults?.output_language || "fr",
    diarize: Boolean(health.defaults?.diarize),
    diarize_method: health.defaults?.diarize_method || "none",
    output_languages: health.defaults?.output_languages || ["fr", "en", "ar"],
    version: health.version,
  };
}

function toMeetingRow(m) {
  return {
    ...m,
    has_minutes: Boolean(m.has_minutes),
  };
}

/** Shape the meeting detail for the views (transcript, minutes, brief, audio). */
export function toResult(detail) {
  const summary = detail.summary || {};
  const meta = detail.meta || {};
  const id = summary.id || meta.meeting_id;
  const minutes = detail.minutes || null;
  const segments = detail.transcript?.segments || [];
  const stamp = Date.now();
  return {
    meeting_id: id,
    title: minutes?.title || summary.title || meta.title,
    started_at: meta.started_at || summary.started_at || summary.created_at,
    duration_s: detail.transcript?.duration_s ?? summary.duration_s ?? meta.duration_s,
    language: detail.transcript?.language || summary.language,
    languages: detail.transcript?.languages || summary.languages || {},
    output_language: minutes?.output_language || meta.output_language || summary.output_language || "fr",
    status: minutes?.status || summary.status,
    transcript: detail.transcript,
    transcript_text: segments
      .map((s) => `[${formatTimestamp(s.t_start)}]${s.speaker ? ` ${s.speaker}:` : ""} ${s.text}`)
      .join("\n"),
    minutes,
    minutes_md: detail.minutes_md || "",
    has_minutes: Boolean(minutes),
    notes: detail.notes,
    brief_text: detail.brief_text || "",
    brief_url: detail.has_brief_audio ? `${API}/meetings/${enc(id)}/brief.wav?v=${stamp}` : null,
    audio_url: detail.has_audio ? `${API}/meetings/${enc(id)}/audio` : null,
    warnings: detail.warnings || [],
    jobs: detail.jobs || [],
    agenda: meta.agenda || "",
    glossary: meta.glossary || "",
    meta,
    timings: meta.timings || null,
    models: meta.models || {},
    asr_model: meta.asr_model || meta.models?.asr || null,
    diarization: detail.transcript?.diarization || null,
  };
}

function toJob(j) {
  return {
    ...j,
    status: j.status,
    message: j.message || "",
    progress: Number(j.progress || 0),
  };
}

function toAnswer(a, meetingId) {
  return {
    found: a.found,
    method: a.method,
    answer: a.answer,
    warnings: a.warnings || [],
    citations: (a.citations || []).map((c) => ({
      quote: c.text,
      t_start: c.t_start,
      speaker: c.speaker,
      segment_id: c.segment_id,
    })),
    audio_url: a.audio ? `${API}/meetings/${enc(meetingId)}/answer.wav?v=${Date.now()}` : null,
  };
}

// ------------------------------------------------------------------ calls
export const api = {
  status: async () => toStatus(await request("/health")),
  listMeetings: async (query = "") => {
    const q = query ? `?q=${enc(query)}` : "";
    const data = await request(`/meetings${q}`);
    return (data.meetings || []).map(toMeetingRow);
  },
  getMeeting: async (id) => toResult(await request(`/meetings/${enc(id)}`)),
  process: async (formData) => {
    const data = await request("/meetings", { method: "POST", body: formData });
    return { job_id: data.job.id, meeting_id: data.meeting.id };
  },
  patchMeeting: (id, body) => request(`/meetings/${enc(id)}`, json("PATCH", body)),
  updateSpeakers: (id, mapping) => request(`/meetings/${enc(id)}/speakers`, json("POST", { mapping })),
  deleteMeeting: (id) => request(`/meetings/${enc(id)}`, { method: "DELETE" }),
  deleteAudio: (id) => request(`/meetings/${enc(id)}/audio`, { method: "DELETE" }),
  startJob: async (id, kind, params = {}) => {
    const data = await request(`/meetings/${enc(id)}/jobs`, json("POST", { kind, params }));
    return { job_id: data.id };
  },
  generateMinutes: (id, { output_language } = {}) =>
    api.startJob(id, "minutes", { output_language, brief: true }),
  updateItem: (id, itemId, changes) => request(`/meetings/${enc(id)}/items/${enc(itemId)}`, json("PATCH", changes)),
  removeItem: (id, itemId) => request(`/meetings/${enc(id)}/items/${enc(itemId)}`, { method: "DELETE" }),
  review: (id, reviewed = true) => request(`/meetings/${enc(id)}/review`, json("POST", { reviewed })),
  whisperModels: () => request("/models/whisper"),
  downloadWhisper: async (name) => {
    const data = await request(`/models/whisper/${enc(name)}/download`, { method: "POST" });
    return { job_id: data.id };
  },
  downloadVoice: async () => {
    const data = await request("/models/voice/download", { method: "POST" });
    return { job_id: data.id };
  },
  importSources: () => request("/library/import"),
  importPreview: (path) => request("/library/import/preview", json("POST", { path })),
  importLibrary: async (path) => {
    const data = await request("/library/import", json("POST", { path }));
    return { job_id: data.id };
  },
  getGlossary: () => request("/glossary"),
  saveGlossary: (text) => request("/glossary", json("PUT", { text })),
  demo: async () => {
    const data = await request("/demo", json("POST", { fast: true }));
    return { job_id: data.id };
  },
  getJob: async (id) => toJob(await request(`/jobs/${enc(id)}`)),
  ask: async ({ meeting_id, question, speak }) =>
    toAnswer(await request(`/meetings/${enc(meeting_id)}/ask`, json("POST", { question, speak })), meeting_id),
  search: async (q) => (await request(`/search?q=${enc(q)}`)).results || [],
  exportUrl: (id, fmt) => `${API}/meetings/${enc(id)}/export/${fmt}`,
};

/** Follow a job: WebSocket progress, with HTTP polling as a fallback. Returns a stop function. */
export function followJob(jobId, onUpdate, onFailure) {
  let stopped = false;
  let timer = null;
  let socket = null;

  const poll = async () => {
    if (stopped) return;
    try {
      const job = await api.getJob(jobId);
      if (stopped) return;
      onUpdate(job);
      if (job.status === "done" || job.status === "error") return;
    } catch (error) {
      if (!stopped) onFailure?.(error);
      return;
    }
    timer = window.setTimeout(poll, 1000);
  };

  try {
    const scheme = window.location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${scheme}://${window.location.host}${API}/jobs/${enc(jobId)}/ws?lang=${enc(uiLanguage)}`);
    let gotMessage = false;
    socket.onmessage = (event) => {
      gotMessage = true;
      const data = JSON.parse(event.data);
      if (data.error) {
        onFailure?.(new Error(data.error));
        return;
      }
      if (!stopped) onUpdate(toJob(data));
    };
    socket.onerror = () => {
      if (!gotMessage && !stopped) poll();
    };
    socket.onclose = () => {
      // The server closes the socket when the job ends; one last poll reads the final state.
      if (!stopped) poll();
    };
  } catch {
    poll();
  }

  return () => {
    stopped = true;
    window.clearTimeout(timer);
    if (socket && socket.readyState <= 1) socket.close();
  };
}

// ---------------------------------------------------------------- formats
// Clock time shown next to a line (mm:ss). Display only: seeking always uses the exact
// decimal times from the transcript.
export function formatTimestamp(seconds) {
  if (!Number.isFinite(Number(seconds))) return "00:00";
  const total = Math.max(0, Math.floor(Number(seconds)));
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  const hours = Math.floor(minutes / 60);
  if (hours) return `${hours}:${String(minutes % 60).padStart(2, "0")}:${String(rest).padStart(2, "0")}`;
  return `${String(minutes).padStart(2, "0")}:${String(rest).padStart(2, "0")}`;
}

export function liveUrl(params) {
  const scheme = window.location.protocol === "https:" ? "wss" : "ws";
  const query = new URLSearchParams({ ...params, lang: uiLanguage });
  return `${scheme}://${window.location.host}${API}/live?${query}`;
}
