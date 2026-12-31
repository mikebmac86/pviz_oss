// SPDX-License-Identifier: AGPL-3.0-only
// lib/theme.ts — the colour theme: the visitor's choice (System, Light or Dark), what it resolves to, and the pre-paint
// script that applies it before the first frame so a light-theme visitor never sees a dark flash.
//
// The theme is the `data-theme` attribute of <html> ("light" or "dark"); app/theme-light.css gives Tailwind's colour
// variables their light values under it. The choice is kept in localStorage ("pviz-theme": "light" | "dark"; absent
// means System, which follows the operating system and changes with it).

export type ThemePreference = "system" | "light" | "dark";
export type Theme = "light" | "dark";

export const THEME_KEY = "pviz-theme";
const SYSTEM_DARK = "(prefers-color-scheme: dark)";

/** What a stored choice and the system setting come to. A browser that cannot say gets the site's original dark look. */
export function resolveTheme(preference: string | null | undefined, systemDark: boolean | null): Theme {
  if (preference === "light" || preference === "dark") return preference;
  return systemDark === false ? "light" : "dark";
}

/** The script that runs in <head> before the page paints. Plain ES5 on purpose; it must never throw. */
export const THEME_SCRIPT = `(function(){var t="dark";try{var p=localStorage.getItem("${THEME_KEY}");var m=window.matchMedia?window.matchMedia("${SYSTEM_DARK}").matches:null;t=p==="light"||p==="dark"?p:(m===false?"light":"dark");}catch(e){}document.documentElement.setAttribute("data-theme",t);})();`;

function systemIsDark(): boolean | null {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" ? window.matchMedia(SYSTEM_DARK).matches : null;
}

export function readPreference(): ThemePreference {
  try {
    const v = window.localStorage.getItem(THEME_KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
}

/** The theme in effect now, as the page was drawn with it. */
export function currentTheme(): Theme {
  return typeof document !== "undefined" && document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
}

const listeners = new Set<() => void>();

/** Apply a choice: set the attribute, remember it (System is remembered as "nothing stored"), tell the subscribers. */
export function setPreference(preference: ThemePreference): Theme {
  const theme = resolveTheme(preference, systemIsDark());
  document.documentElement.setAttribute("data-theme", theme);
  try {
    if (preference === "system") window.localStorage.removeItem(THEME_KEY);
    else window.localStorage.setItem(THEME_KEY, preference);
  } catch {
    // storage can be blocked (private windows, site data off): the choice then lasts until the page is closed
  }
  listeners.forEach((l) => l());
  return theme;
}

/** For useSyncExternalStore: re-reads when a choice is made here or in another tab, and, while the choice is System,
 * when the operating system changes theme. */
export function subscribe(onChange: () => void): () => void {
  listeners.add(onChange);
  const mq = typeof window.matchMedia === "function" ? window.matchMedia(SYSTEM_DARK) : null;
  const onSystem = () => {
    if (readPreference() === "system") setPreference("system");
    else onChange();
  };
  const onStorage = (e: StorageEvent) => {
    if (e.key === THEME_KEY || e.key === null) {
      document.documentElement.setAttribute("data-theme", resolveTheme(readPreference(), systemIsDark()));
      onChange();
    }
  };
  mq?.addEventListener("change", onSystem);
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(onChange);
    mq?.removeEventListener("change", onSystem);
    window.removeEventListener("storage", onStorage);
  };
}
