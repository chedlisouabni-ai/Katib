import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import { api, followJob } from "./api.js";

/**
 * Every job of the local server, followed from any page. Processing goes on in the server
 * whatever the page shows: after a reload the active jobs are found again, several can
 * wait in line, and each one can be stopped.
 */
const JobsContext = createContext(null);

export function isActive(job) {
  return job?.status === "queued" || job?.status === "running";
}

export function JobsProvider({ onEnd, lang, children }) {
  const [jobs, setJobs] = useState({});
  const following = useRef(new Map());
  const onEndRef = useRef(onEnd);
  onEndRef.current = onEnd;
  const jobsRef = useRef(jobs);
  jobsRef.current = jobs;

  const follow = useCallback((job) => {
    if (!job?.id || following.current.has(job.id)) return;
    setJobs((all) => ({ ...all, [job.id]: { status: "queued", ...job } }));
    const update = (current) => {
      const merged = { ...job, ...current, meeting_id: current.meeting_id || current.result?.meeting_id || job.meeting_id || null };
      setJobs((all) => {
        // An error without a meeting to show it on stays visible until it is dismissed.
        if (isActive(merged) || (merged.status === "error" && !merged.meeting_id)) return { ...all, [job.id]: merged };
        const { [job.id]: _gone, ...rest } = all;
        return rest;
      });
      if (!isActive(merged)) {
        following.current.delete(job.id);
        onEndRef.current?.(merged);
      }
    };
    following.current.set(
      job.id,
      followJob(job.id, update, (error) => update({ id: job.id, status: "error", error: error.message, message: error.message })),
    );
  }, []);

  const refresh = useCallback(() => api.activeJobs().then((list) => list.forEach(follow)).catch(() => {}), [follow]);

  // Jobs already running when the page opens, and texts in the new language when it changes.
  useEffect(() => {
    const known = [...following.current.keys()];
    following.current.forEach((stop) => stop());
    following.current.clear();
    known.forEach((id) => follow(jobsRef.current[id] || { id }));
    refresh();
  }, [lang, follow, refresh]);
  useEffect(() => () => following.current.forEach((stop) => stop()), []);

  const cancel = useCallback(async (id) => {
    const job = await api.cancelJob(id);
    if (isActive(job)) setJobs((all) => (all[id] ? { ...all, [id]: { ...all[id], ...job } } : all));
  }, []);

  const dismiss = useCallback((id) => setJobs(({ [id]: _gone, ...rest }) => rest), []);

  const value = useMemo(() => {
    const list = Object.values(jobs).sort((a, b) => String(a.created_at || "9").localeCompare(String(b.created_at || "9")));
    return {
      jobs: list,
      active: list.filter(isActive),
      forMeeting: (id) => list.find((j) => j.meeting_id === id && isActive(j)) || null,
      ofKind: (...kinds) => [...list].reverse().find((j) => kinds.includes(j.kind)) || null,
      follow,
      cancel,
      dismiss,
      refresh,
    };
  }, [jobs, follow, cancel, dismiss, refresh]);

  return <JobsContext.Provider value={value}>{children}</JobsContext.Provider>;
}

export function useJobs() {
  return useContext(JobsContext);
}
