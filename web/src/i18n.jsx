// Interface language. The texts live in src/katib/locales/<lang>.json, shared with the
// server and the command line. English is the default; the choice is saved in this
// browser and sent to the server with every request, so its messages match.
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import en from "../../src/katib/locales/en.json";
import fr from "../../src/katib/locales/fr.json";
import { setApiLanguage } from "./api.js";

export const CATALOGS = { en, fr };
export const UI_LANGUAGES = [
  { id: "en", label: "English" },
  { id: "fr", label: "Français" },
];
const STORAGE_KEY = "katib-ui-lang";
const LOCALES = { en: "en-GB", fr: "fr-FR" };

function savedLanguage() {
  try {
    const value = localStorage.getItem(STORAGE_KEY);
    if (value && CATALOGS[value]) return value;
  } catch {
    // Private window: no storage.
  }
  return null;
}

export function translate(lang, key, params) {
  const text = CATALOGS[lang]?.[key] ?? CATALOGS.en[key] ?? key;
  if (!params) return text.replace(/\{\{/g, "{").replace(/\}\}/g, "}");
  return text
    .replace(/\{(\w+)\}/g, (match, name) => (params[name] === undefined || params[name] === null ? match : String(params[name])))
    .replace(/\{\{/g, "{")
    .replace(/\}\}/g, "}");
}

const I18nContext = createContext(null);

export function I18nProvider({ serverDefault, children }) {
  const [lang, setLangState] = useState(() => savedLanguage() || "en");
  const [explicit, setExplicit] = useState(() => Boolean(savedLanguage()));

  // Without a choice saved in this browser, follow [app] ui_language from the server.
  useEffect(() => {
    if (!explicit && serverDefault && CATALOGS[serverDefault]) setLangState(serverDefault);
  }, [explicit, serverDefault]);

  // Set during render (not in an effect): child effects run first and may already fetch.
  setApiLanguage(lang, translate(lang, "ui.err.unreachable"));
  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  const setLang = useCallback((value) => {
    if (!CATALOGS[value]) return;
    setLangState(value);
    setExplicit(true);
    try {
      localStorage.setItem(STORAGE_KEY, value);
    } catch {
      // Private window: the choice lasts for this tab only.
    }
  }, []);

  const value = useMemo(() => {
    const locale = LOCALES[lang] || "en-GB";
    const t = (key, params) => translate(lang, key, params);
    return {
      lang,
      setLang,
      t,
      locale,
      formatDate: (input) => {
        if (!input) return t("ui.common.no_date");
        const date = new Date(input);
        if (Number.isNaN(date.getTime())) return String(input);
        return new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", year: "numeric" }).format(date);
      },
      formatDateTime: (input) => {
        if (!input) return t("ui.common.no_date");
        const date = new Date(input);
        if (Number.isNaN(date.getTime())) return String(input);
        return new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }).format(date);
      },
      formatDay: (iso) => {
        const date = new Date(`${iso}T00:00:00`);
        if (Number.isNaN(date.getTime())) return iso;
        return new Intl.DateTimeFormat(locale, { weekday: "short", day: "numeric", month: "long" }).format(date);
      },
      formatDuration: (seconds) => {
        if (!Number.isFinite(Number(seconds))) return "—";
        const total = Math.max(0, Math.round(Number(seconds)));
        const minutes = Math.floor(total / 60);
        if (minutes >= 60) return t("ui.time.hours", { h: Math.floor(minutes / 60), m: String(minutes % 60).padStart(2, "0") });
        if (minutes === 0) return t("ui.time.seconds", { s: total });
        return t("ui.time.minutes", { m: minutes, s: String(total % 60).padStart(2, "0") });
      },
      formatSize: (mb) => {
        if (!Number.isFinite(Number(mb))) return "—";
        const n = Number(mb);
        const fmt = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 });
        return n >= 1000 ? t("ui.size.gb", { n: fmt.format(n / 1000) }) : t("ui.size.mb", { n: fmt.format(Math.round(n)) });
      },
      formatPercent: (share) => new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 0 }).format(share),
      languageName: (code) => {
        if (!code) return t("ui.lang.unknown");
        const key = `ui.lang.${code}`;
        const text = t(key);
        return text === key ? code : text;
      },
    };
  }, [lang, setLang]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n() {
  const ctx = useContext(I18nContext);
  if (!ctx) throw new Error("useI18n outside I18nProvider");
  return ctx;
}
