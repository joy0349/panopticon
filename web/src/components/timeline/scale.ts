import { hourMark, shortDay, weekdayNum } from "../../format";
import { isoDay } from "../../api";
import { zonedTime } from "../../zone";

/** The part of time on screen, and the arithmetic of moving and zooming it. All times in ms. */
export interface View {
  from: number;
  to: number;
}

export const MIN = 60_000;
export const HOUR = 60 * MIN;
export const DAY = 24 * HOUR;
export const SHORTEST = 30 * MIN;
export const LONGEST = 91 * DAY; // touches at most 92 dates, as far as the server counts
/** up to this long every thing is shown; beyond it only how much of each there was */
export const DETAIL = 8 * DAY;

export function midnight(date: string, shift = 0): number {
  const [y, m, d] = date.split("-").map(Number);
  return zonedTime(y, m, d + shift);
}

export function bounds(date: string): [number, number] {
  return [midnight(date), midnight(date, 1)];
}

export function shiftDay(date: string, by: number): string {
  return isoDay(new Date(midnight(date, by)));
}

export const centre = (v: View) => (v.from + v.to) / 2;
export const span = (v: View) => v.to - v.from;
export const detailed = (v: View) => span(v) <= DETAIL;

/** every local date the view touches */
export function dates(v: View): string[] {
  const out: string[] = [];
  for (let d = isoDay(new Date(v.from)); midnight(d) < v.to && out.length < 100; d = shiftDay(d, 1)) out.push(d);
  return out;
}

export function around(at: number, length: number): View {
  const size = Math.min(Math.max(length, SHORTEST), LONGEST);
  return { from: at - size / 2, to: at + size / 2 };
}

export const pan = (v: View, by: number): View => ({ from: v.from + by, to: v.to + by });

/** factor < 1 zooms in; the moment `anchor` stays under the pointer */
export function zoom(v: View, factor: number, anchor = centre(v)): View {
  const size = Math.min(Math.max(span(v) * factor, SHORTEST), LONGEST);
  const part = (anchor - v.from) / span(v);
  return { from: anchor - part * size, to: anchor + (1 - part) * size };
}

export interface Preset {
  key: string;
  label: string;
  view: (at: number) => View;
}

const days = (before: number, count: number) => (at: number): View => {
  const d = isoDay(new Date(at));
  return { from: midnight(d, -before), to: midnight(d, count - before) };
};

export const PRESETS: Preset[] = [
  { key: "1h", label: "1 h", view: (at) => around(at, HOUR) },
  { key: "6h", label: "6 h", view: (at) => around(at, 6 * HOUR) },
  { key: "day", label: "Day", view: days(0, 1) },
  { key: "3d", label: "3 days", view: days(1, 3) },
  { key: "week", label: "Week", view: days(3, 7) },
  { key: "month", label: "Month", view: days(15, 31) },
];

/** which preset this view is, if it is exactly one */
export function presetOf(v: View): string {
  return PRESETS.find((p) => {
    const w = p.view(centre(v));
    return Math.abs(w.from - v.from) < MIN && Math.abs(w.to - v.to) < MIN;
  })?.key ?? "";
}

/** The view as address parameters: a bare ?date= is that whole day. */
export function toParams(v: View): Record<string, string> {
  const date = isoDay(new Date(centre(v)));
  const [from, to] = bounds(date);
  if (Math.abs(v.from - from) < MIN && Math.abs(v.to - to) < MIN) return { date };
  return { date, zoom: String(Math.round(span(v) / MIN)), at: String(Math.round((centre(v) - from) / MIN)) };
}

export function fromParams(params: URLSearchParams): View {
  const given = params.get("date") ?? "";
  const date = /^\d{4}-\d{2}-\d{2}$/.test(given) ? given : isoDay(new Date());
  const size = Number(params.get("zoom"));
  const [from, to] = bounds(date);
  if (!(size > 0)) return { from, to };
  const at = params.get("at");
  return around(at === null || Number.isNaN(Number(at)) ? (from + to) / 2 : from + Number(at) * MIN, size * MIN);
}

const STEPS = [5, 15, 30, 60, 180, 360, 720, 1440, 2880, 10080].map((m) => m * MIN);

export interface Tick {
  t: number;
  label: string;
  strong: boolean; // a midnight
}

/** Gridlines on the local clock, spaced at least `gap` pixels apart. */
export function ticks(v: View, width: number, gap = 64): Tick[] {
  const step = STEPS.find((s) => (s / span(v)) * width >= gap) ?? STEPS[STEPS.length - 1];
  const out: Tick[] = [];
  const shown = dates(v);
  for (const date of shown) {
    const [y, m, d] = date.split("-").map(Number);
    if (step >= DAY) {
      const every = Math.round(step / DAY);
      if (Math.round(midnight(date) / DAY) % every === 0) out.push({ t: midnight(date), label: shortDay(date), strong: true });
      continue;
    }
    for (let minute = 0; minute < 1440; minute += step / MIN) {
      const t = zonedTime(y, m, d, 0, minute);
      if (out.length && t <= out[out.length - 1].t) continue; // the hour that clocks skip
      const dated = minute === 0 && shown.length > 1;
      out.push({ t, strong: minute === 0, label: dated
        ? weekdayNum(t)
        : hourMark(t, step < HOUR) });
    }
  }
  return out.filter((k) => k.t >= v.from && k.t < v.to);
}

/** Items that fall in the same `cell` pixels become one mark. */
export function binned<T>(items: T[], at: (i: T) => number, v: View, width: number, cell = 8): { x: number; items: T[] }[] {
  const found = new Map<number, T[]>();
  for (const item of items) {
    const t = at(item);
    if (t < v.from || t >= v.to) continue;
    const n = Math.floor((((t - v.from) / span(v)) * width) / cell);
    const list = found.get(n);
    if (list) list.push(item);
    else found.set(n, [item]);
  }
  return [...found.entries()].sort((a, b) => a[0] - b[0]).map(([n, list]) => ({ x: (n + 0.5) * cell, items: list }));
}
