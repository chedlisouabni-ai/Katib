import { useEffect, useState } from "react";

/**
 * The page is in the address (#/library, #/meeting/<id>/transcript): reloading keeps it,
 * the browser's Back and Forward buttons work, and a meeting can be bookmarked.
 */
export const MEETING_TABS = ["overview", "transcript", "minutes", "brief", "ask", "info"];

export function parseHash(hash) {
  const [page, id, tab] = (hash || "")
    .replace(/^#\/?/, "")
    .split("/")
    .map((part) => {
      try {
        return decodeURIComponent(part);
      } catch {
        return part;
      }
    });
  if (page === "library" || page === "settings") return { page };
  if (page === "meeting" && id) return { page: "meeting", id, tab: MEETING_TABS.includes(tab) ? tab : null };
  return { page: "workspace" };
}

export const hashFor = {
  workspace: () => "#/",
  library: () => "#/library",
  settings: () => "#/settings",
  meeting: (id, tab) => `#/meeting/${encodeURIComponent(id)}${tab ? `/${tab}` : ""}`,
};

export function navigate(hash, { replace = false } = {}) {
  if (window.location.hash === hash) return;
  if (replace) {
    window.history.replaceState(null, "", hash);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  } else window.location.hash = hash;
}

export function useRoute() {
  const [route, setRoute] = useState(() => parseHash(window.location.hash));
  useEffect(() => {
    const onChange = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}
