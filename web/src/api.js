// Client for the local Katib API (FastAPI on 127.0.0.1). Every call stays on this machine.
const API = "/api";

// Interface language sent with every request: the server answers errors and warnings in it.
let uiLanguage = "en";
let unreachableText = "Katib is not answering.";
export function setApiLanguage(lang, unreachable) {
  uiLanguage = lang || "en";
  if (unreachable) unreachableText = unreachable;
}

/** An error the interface can react to: ``code`` ("unreachable", "err.duplicate_file"…),
 *  the HTTP status, and the whole answer of the server. */
export class ApiError extends Error {
  constructor(message, { code = "", status = 0, data = null } = {}) {
    super(message);
    this.code = code;
    this.status = status;
    this.data = data;
  }
}

async function request(path, options = {}) {
  const headers = { ...(options.headers || {}), "X-Katib-Lang": uiLanguage };
  let response;
  try {
    response = await fetch(`${API}${path}`, { ...options, headers });
  } catch (error) {
    if (error?.name === "AbortError") throw error;
    throw new ApiError(unreachableText, { code: "unreachable" });
  }
  if (!response.ok) {
    let data = null;
    try {
      data = await response.json();
    } catch {
      // Not JSON: keep the HTTP status.
    }
    const detail = typeof data?.detail === "string" ? data.detail : data?.error;
    throw new ApiError(detail || `HTTP ${response.status}`, { code: data?.code || "", status: response.status, data });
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
    voices_ready: Boolean(health.voices_ready),
    preferences: health.preferences || {},
    tts_voices: health.tts_voices || [],
    tts_enabled: health.defaults?.tts !== false,
    voice: health.defaults?.voice || "",
    voice_fr: health.defaults?.voice_fr || "",
    speed: health.defaults?.speed || 1,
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
    brief_url: detail.has_brief_audio ? `${API}/meetings/${enc(id)}/brief.wav?v=${detail.brief_audio_at || 0}` : null,
    audio_url: detail.has_audio ? `${API}/meetings/${enc(id)}/audio` : null,
    warnings: detail.warnings || [],
    last_error: detail.last_error || null,
    active_job: detail.active_job ? toJob(detail.active_job) : null,
    versions: detail.versions || [],
    removed_items: meta.removed_items || [],
    brief_unverified: Boolean(detail.brief_unverified),
    brief_audio_stale: Boolean(detail.brief_audio_stale),
    can_separate_voices: Boolean(detail.can_separate_voices),
    voices_ready: Boolean(detail.voices_ready),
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
  listMeetings: async (query = "", signal = undefined) => {
    const q = query ? `?q=${enc(query)}` : "";
    const data = await request(`/meetings${q}`, { signal });
    return (data.meetings || []).map(toMeetingRow);
  },
  getMeeting: async (id) => toResult(await request(`/meetings/${enc(id)}`)),
  process: async (formData) => {
    const data = await request("/meetings", { method: "POST", body: formData });
    return { job_id: data.job.id, meeting_id: data.meeting.id, title: data.meeting.title };
  },
  patchMeeting: (id, body) => request(`/meetings/${enc(id)}`, json("PATCH", body)),
  updateSpeakers: (id, mapping) => request(`/meetings/${enc(id)}/speakers`, json("POST", { mapping })),
  deleteMeeting: (id) => request(`/meetings/${enc(id)}`, { method: "DELETE" }),
  listTrash: async () => (await request("/trash")).meetings || [],
  restoreTrash: (name) => request(`/trash/${enc(name)}/restore`, { method: "POST" }),
  restoreVersion: (id, version) => request(`/meetings/${enc(id)}/versions/${enc(version)}/restore`, { method: "POST" }),
  restoreItem: (id, itemId) => request(`/meetings/${enc(id)}/items/${enc(itemId)}/restore`, { method: "POST" }),
  cancelJob: async (id) => toJob(await request(`/jobs/${enc(id)}/cancel`, { method: "POST" })),
  activeJobs: async () => ((await request("/jobs?active=true")).jobs || []).map(toJob),
  savePreferences: (changes) => request("/preferences", json("PUT", changes)),
  previewVoice: async (voice, speed) => {
    const response = await fetch(`${API}/tts/preview`, { ...json("POST", { voice, speed }), headers: { "Content-Type": "application/json", "X-Katib-Lang": uiLanguage } }).catch(() => {
      throw new ApiError(unreachableText, { code: "unreachable" });
    });
    if (!response.ok) {
      const data = await response.json().catch(() => null);
      throw new ApiError(data?.detail || `HTTP ${response.status}`, { code: data?.code, status: response.status });
    }
    return URL.createObjectURL(await response.blob());
  },
  deleteAudio: (id) => request(`/meetings/${enc(id)}/audio`, { method: "DELETE" }),
  startJob: async (id, kind, params = {}) => {
    const data = await request(`/meetings/${enc(id)}/jobs`, json("POST", { kind, params }));
    return { job_id: data.id };
  },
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
  exportUrl: (id, fmt) => `${API}/meetings/${enc(id)}/export/${fmt}`,
};

export const JOB_FINAL = ["done", "error", "cancelled"];

/** Follow a job to its end: WebSocket progress, with HTTP polling as a fallback. When Katib
 *  itself stops answering, keep trying: the job is still there when it comes back.
 *  Returns a stop function. */
export function followJob(jobId, onUpdate, onFailure) {
  let stopped = false;
  let timer = null;
  let socket = null;
  let wait = 1000;

  const update = (job) => {
    if (stopped) return;
    if (JOB_FINAL.includes(job.status)) stopped = true;
    onUpdate(job);
  };

  const poll = async () => {
    if (stopped) return;
    try {
      update(await api.getJob(jobId));
      wait = 1000;
    } catch (error) {
      if (stopped) return;
      if (error.code !== "unreachable") {
        stopped = true;
        onFailure?.(error);
        return;
      }
      wait = Math.min(10000, wait * 1.5);
    }
    if (!stopped) timer = window.setTimeout(poll, wait);
  };

  try {
    const scheme = window.location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(`${scheme}://${window.location.host}${API}/jobs/${enc(jobId)}/ws?lang=${enc(uiLanguage)}`);
    socket.onmessage = (event) => {
      const data = JSON.parse(event.data);
      if (data.id) update(toJob(data)); // anything else: the poll below reads the reason
    };
    // The server closes the socket when the job ends, and a cut closes it too: the poll
    // reads the final state, or follows the job from there.
    socket.onclose = () => poll();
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
