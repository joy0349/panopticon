import { Classes } from "@blueprintjs/core";
import { useSyncExternalStore } from "react";

/** What the person chose; "system" follows the operating system's light or dark setting. */
export type ThemeMode = "system" | "light" | "dark" | "darker";
export type Theme = "light" | "dark";

const KEY = "pn-theme";
const query = window.matchMedia("(prefers-color-scheme: dark)");
const listeners = new Set<() => void>();

function stored(): ThemeMode {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "dark" || v === "darker" ? v : "system";
  } catch {
    return "system";
  }
}

let mode: ThemeMode = stored();
let theme: Theme = resolve();

function resolve(): Theme {
  return mode === "system" ? (query.matches ? "dark" : "light") : mode === "light" ? "light" : "dark";
}

function apply() {
  theme = resolve();
  document.body.classList.toggle(Classes.DARK, theme === "dark");
  document.documentElement.style.colorScheme = theme;
  document.documentElement.dataset.theme = theme;
  document.documentElement.dataset.variant = mode === "darker" ? "darker" : "";
  listeners.forEach((l) => l());
}

export function setThemeMode(next: ThemeMode) {
  mode = next;
  try {
    if (next === "system") localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, next);
  } catch {
    /* private window: the choice lasts until reload */
  }
  apply();
}

query.addEventListener("change", () => mode === "system" && apply());
apply();

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

/** The theme in force, light or dark. */
export const useTheme = () => useSyncExternalStore(subscribe, () => theme);
/** The person's choice, including "system". */
export const useThemeMode = () => useSyncExternalStore(subscribe, () => mode);
export const currentTheme = () => theme;
