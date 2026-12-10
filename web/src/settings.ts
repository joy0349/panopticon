import { useSyncExternalStore } from "react";

/*
  The portal's preferences besides theme and date format (those keep their own modules). Each one lives in
  this browser under "pn-<key>"; a value that is not one of the allowed ones falls back to the default.
*/

export const ACCENTS = ["blue", "teal", "green", "violet", "orange", "rose"] as const;

const ALLOWED = {
  clock: ["auto", "12", "24"],
  week: ["mon", "sun", "sat"],
  distance: ["km", "mi", "m", "lus"],
  temperature: ["f", "c", "k", "r"],
  weight: ["kg", "lb", "g"],
  accent: ACCENTS,
  nav: ["auto", "open", "icons"],
} as const;

type Allowed = typeof ALLOWED;
export type SettingKey = keyof Allowed | "zone";
export type Settings = { [K in keyof Allowed]: Allowed[K][number] } & { zone: string };

const DEFAULTS: Settings = { clock: "auto", week: "mon", distance: "km", temperature: "f", weight: "kg", accent: "blue", nav: "auto", zone: "browser" };

export const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone;

function valid(zone: string): boolean {
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: zone });
    return true;
  } catch {
    return false;
  }
}

function load(): Settings {
  const out = { ...DEFAULTS };
  for (const key of Object.keys(DEFAULTS) as SettingKey[]) {
    let v: string | null = null;
    try {
      v = localStorage.getItem(`pn-${key}`);
    } catch {
      /* private window */
    }
    if (v === null) continue;
    if (key === "zone") {
      if (v === "browser" || valid(v)) out.zone = v;
    } else if ((ALLOWED[key] as readonly string[]).includes(v)) (out as Record<string, string>)[key] = v;
  }
  return out;
}

let state = load();
let version = 0;
const listeners = new Set<() => void>();

export const setting = <K extends SettingKey>(key: K): Settings[K] => state[key];

export function setSetting<K extends SettingKey>(key: K, value: Settings[K]) {
  state = { ...state, [key]: value };
  try {
    if (value === DEFAULTS[key]) localStorage.removeItem(`pn-${key}`);
    else localStorage.setItem(`pn-${key}`, String(value));
  } catch {
    /* lasts until reload */
  }
  version++;
  apply();
  listeners.forEach((l) => l());
}

/** Back to every default (theme and date format are reset by their own controls). */
export function resetSettings() {
  for (const key of Object.keys(DEFAULTS) as SettingKey[]) setSetting(key, DEFAULTS[key] as never);
}

export function apply() {
  const root = document.documentElement;
  if (state.accent === "blue") delete root.dataset.accent;
  else root.dataset.accent = state.accent;
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

export const useSetting = <K extends SettingKey>(key: K): Settings[K] => useSyncExternalStore(subscribe, () => state[key]);
/** Changes whenever any setting does, for views that must draw again. */
export const useSettingsVersion = () => useSyncExternalStore(subscribe, () => version);

apply();
