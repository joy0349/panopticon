/*
  One way to write dates, times, money and counts across the portal.
  Dates read "Dec 6" in the current year and "Dec 6, 2025" otherwise; times follow the browser's locale.
*/

import { useSyncExternalStore } from "react";
import { setting } from "./settings";
import { partsOf, zonedTime, zone, type Parts } from "./zone";

/** How dates and times are written; chosen in Settings and kept in this browser. */
export type DateFormat = "auto" | "long" | "iso" | "us" | "eu";
export const DATE_FORMATS: { id: DateFormat; label: string }[] = [
  { id: "iso", label: "2025-12-06 15:05:42" },
  { id: "auto", label: "Dec 6 (year only when not this year)" },
  { id: "long", label: "December 6, 2025" },
  { id: "us", label: "12/06/2025 3:05 PM" },
  { id: "eu", label: "06/12/2025 15:05" },
];
const FKEY = "pn-date-format";
const flisteners = new Set<() => void>();
function storedFormat(): DateFormat {
  try {
    const v = localStorage.getItem(FKEY);
    return DATE_FORMATS.some((f) => f.id === v) ? (v as DateFormat) : "iso";
  } catch {
    return "iso";
  }
}
let fmt: DateFormat = storedFormat();
export function setDateFormat(next: DateFormat) {
  fmt = next;
  try {
    localStorage.setItem(FKEY, next);
  } catch {
    /* private window: lasts until reload */
  }
  flisteners.forEach((l) => l());
}
export const useDateFormat = () =>
  useSyncExternalStore((l) => (flisteners.add(l), () => flisteners.delete(l)), () => fmt);

const p2 = (n: number) => String(n).padStart(2, "0");

/** The calendar fields to print, and the zone for locale names. A bare "YYYY-MM-DD" (or "YYYY-MM") is a day, not an instant: it reads the same in every zone. */
interface Fields extends Parts {
  tz: string;
}
function fieldsOf(v: string | number | Date): Fields | null {
  if (typeof v === "string") {
    const m = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(v);
    if (m) {
      const y = +m[1], mo = +m[2], d = m[3] ? +m[3] : 15;
      return { y, m: mo, d, h: 12, mi: 0, s: 0, dow: new Date(Date.UTC(y, mo - 1, d)).getUTCDay(), tz: "UTC" };
    }
  }
  const t = new Date(v).getTime();
  if (Number.isNaN(t)) return null;
  const tz = zone();
  return { ...partsOf(t, tz), tz };
}
/** a Date that prints as the fields do when formatted in their zone */
const stamp = (f: Fields) => new Date(f.tz === "UTC" ? Date.UTC(f.y, f.m - 1, f.d, 12) : zonedTime(f.y, f.m, f.d, f.h, f.mi, f.tz));
const names = (f: Fields, o: Intl.DateTimeFormatOptions) => stamp(f).toLocaleDateString([], { ...o, timeZone: f.tz });
const thisYear = () => partsOf(Date.now()).y;

/** "Dec 6" or "Dec 6, 2025". Takes a "YYYY-MM-DD" day, a timestamp string, a Date or ms. */
export function day(v: string | number | Date | null | undefined, opts: { year?: boolean; weekday?: boolean } = {}): string {
  if (v === null || v === undefined || v === "") return "—";
  const f = fieldsOf(v);
  if (!f) return "—";
  const wd = opts.weekday ? `${names(f, { weekday: "short" })} ` : "";
  if (fmt === "iso") return `${wd}${f.y}-${p2(f.m)}-${p2(f.d)}`;
  if (fmt === "us") return `${wd}${p2(f.m)}/${p2(f.d)}/${f.y}`;
  if (fmt === "eu") return `${wd}${p2(f.d)}/${p2(f.m)}/${f.y}`;
  if (fmt === "long") return names(f, { month: "long", day: "numeric", year: "numeric", ...(opts.weekday ? { weekday: "short" } : {}) });
  const year = opts.year ?? f.y !== thisYear();
  return names(f, { month: "short", day: "numeric", ...(year ? { year: "numeric" } : {}), ...(opts.weekday ? { weekday: "short" } : {}) });
}

/** "Saturday, December 6, 2025" (or the numeric form of the chosen format, with the weekday in front). */
export function fullDay(v: string | number | Date): string {
  const f = fieldsOf(v);
  if (!f) return "—";
  if (fmt === "auto" || fmt === "long") return names(f, { weekday: "long", month: "long", day: "numeric", year: "numeric" });
  return `${names(f, { weekday: "long" })}, ${day(v)}`;
}

/** "December 2025", or "Dec 2025" when short. Takes "YYYY-MM" or "YYYY-MM-DD". */
export function monthYear(v: string | number | Date, short = false): string {
  const f = fieldsOf(v);
  if (!f) return "—";
  if (fmt === "iso") return `${f.y}-${p2(f.m)}`;
  if (fmt === "us" || fmt === "eu") return `${p2(f.m)}/${f.y}`;
  return names(f, { month: short ? "short" : "long", year: "numeric" });
}

/** "Mon 6": weekday name and day of the month, read in the chosen time zone. */
export function weekdayNum(v: string | number | Date): string {
  const f = fieldsOf(v);
  return f ? `${names(f, { weekday: "short" })} ${f.d}` : "—";
}

/** A day without its year, for chart axes: "Dec 6", "12-06", "12/06", "06/12". */
export function shortDay(v: string | number | Date): string {
  const f = fieldsOf(v);
  if (!f) return "—";
  if (fmt === "iso") return `${p2(f.m)}-${p2(f.d)}`;
  if (fmt === "us") return `${p2(f.m)}/${p2(f.d)}`;
  if (fmt === "eu") return `${p2(f.d)}/${p2(f.m)}`;
  return names(f, { month: "short", day: "numeric" });
}

/** Whether clocks use 24 hours: the Settings choice, else what the date format implies. */
const hours24 = () => {
  const c = setting("clock");
  return c === "auto" ? fmt === "iso" || fmt === "eu" : c === "24";
};
const to12 = (h: number) => (h % 12 === 0 ? 12 : h % 12);

/** An hour mark on a time axis: "3 PM" or "15:00"; with minutes "3:05 PM" or "15:05". */
export function hourMark(t: number | Date, minutes = false): string {
  const f = fieldsOf(t);
  if (!f) return "—";
  if (hours24()) return `${p2(f.h)}:${p2(f.mi)}`;
  const ampm = f.h < 12 ? "AM" : "PM";
  return minutes ? `${to12(f.h)}:${p2(f.mi)} ${ampm}` : `${to12(f.h)} ${ampm}`;
}

/** "3:05 PM", or "15:05"; with seconds in the ISO format. */
export function clock(v: string | number | Date | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  const f = fieldsOf(v);
  if (!f) return "—";
  if (hours24()) return `${p2(f.h)}:${p2(f.mi)}${fmt === "iso" ? `:${p2(f.s)}` : ""}`;
  return `${to12(f.h)}:${p2(f.mi)}${fmt === "iso" ? `:${p2(f.s)}` : ""} ${f.h < 12 ? "AM" : "PM"}`;
}

/** "Dec 6, 3:05 PM". */
export function dateTime(v: string | number | Date | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  return `${day(v)}${fmt === "iso" || fmt === "us" || fmt === "eu" ? " " : ", "}${clock(v)}`;
}

/* Units: values arrive as kilometres, kilograms, degrees Fahrenheit (weather) or Celsius (skin) and inches of rain. */

const KM_PER_MI = 1.609344;
const LB_PER_KG = 2.2046226;
const M_PER_LUS = 299.792458; // light travels this far in a microsecond

/** Units chosen in Settings: label, and what one kilometre / kilogram is in them. */
const LENGTH = { km: ["km", 1], mi: ["mi", 1 / KM_PER_MI], m: ["m", 1000], lus: ["light-µs", 1000 / M_PER_LUS] } as const;
const MASS = { kg: ["kg", 1], lb: ["lb", LB_PER_KG], g: ["g", 1000] } as const;
/** From °C: label, and the conversion. Kelvin has no degree sign. */
const TEMP = {
  f: ["°F", (c: number) => (c * 9) / 5 + 32],
  c: ["°C", (c: number) => c],
  k: ["K", (c: number) => c + 273.15],
  r: ["°R", (c: number) => ((c + 273.15) * 9) / 5],
} as const;
const toCelsius = (f: number) => ((f - 32) * 5) / 9;

/** A distance given in km, written in the chosen unit: "12.3 km", "7.6 mi", "12,300 m". */
export function distance(km: number | null | undefined, digits = 1): string {
  if (km === null || km === undefined) return "—";
  const [label, per] = LENGTH[setting("distance")];
  return `${(km * per).toLocaleString([], { maximumFractionDigits: digits })} ${label}`;
}

/** A weather temperature given in °F: "41°" with the unit chosen (no degree sign in kelvin). */
export function degrees(f: number | null | undefined): string {
  if (f === null || f === undefined) return "—";
  const t = setting("temperature");
  const v = Math.round(t === "f" ? f : TEMP[t][1](toCelsius(f)));
  return t === "k" ? `${v}` : `${v}°`;
}
export const degreeUnit = () => TEMP[setting("temperature")][0].replace("°", "");

/** Rain given in inches: "0.25 in", "6 mm", or in light-microseconds (millimetres follow the metric lengths). */
export function rain(inches: number): string {
  const d = setting("distance");
  if (d === "mi") return `${inches.toFixed(2)} in`;
  if (d === "lus") return `${((inches * 0.0254) / M_PER_LUS).toFixed(5)} light-µs`;
  return `${Math.round(inches * 25.4)} mm`;
}

/** The unit names the server and devices use, as one of ours (a device may say "degC" or "Celsius"). */
function canon(unit: string): string {
  const u = unit.trim().toLowerCase().replace(/[\s°º]/g, "");
  if (u === "c" || u === "degc" || u === "celsius") return "°C";
  if (u === "f" || u === "degf" || u === "fahrenheit") return "°F";
  if (u === "kilometers" || u === "kilometres") return "km";
  if (u === "kilograms") return "kg";
  return unit;
}

/** A value with its unit, moved to the unit chosen when it is a distance, weight or temperature. */
export function convert(value: number | null, unit: string): { value: number | null; unit: string } {
  const u = canon(unit);
  const go = (f: (x: number) => number, label: string) => ({ value: value === null ? value : f(value), unit: label });
  if (u === "km") { const [label, per] = LENGTH[setting("distance")]; return go((x) => x * per, label); }
  if (u === "kg") { const [label, per] = MASS[setting("weight")]; return go((x) => x * per, label); }
  if (u === "°C" || u === "°F") { const [label, fromC] = TEMP[setting("temperature")]; return go((x) => fromC(u === "°F" ? toCelsius(x) : x), label); }
  return { value, unit };
}

/** Prose the server or the local model wrote with figures in fixed units ("33.1 °C", "12 km", "70 °F"):
 *  each figure moved to the unit chosen in Settings. */
export function localize(text: string): string {
  return text.replace(/(-?\d[\d,]*(?:\.\d+)?)\s?(°\s?[CF]|km|kg)(?![A-Za-z])/g, (whole, n: string, unit: string) => {
    const x = Number(n.replace(/,/g, ""));
    if (!Number.isFinite(x)) return whole;
    const c = convert(x, unit.replace(/\s/g, ""));
    if (c.unit === unit.replace(/\s/g, "")) return whole;
    const digits = Math.abs(c.value!) >= 100 ? 0 : 1;
    return `${c.value!.toLocaleString([], { maximumFractionDigits: digits })} ${c.unit}`;
  });
}

/** "45 min", "2 h 5 min". */
export function minutes(total: number): string {
  const m = Math.max(0, Math.round(total));
  if (m < 60) return `${m} min`;
  return `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
}

/** "$1,234.50". */
export function usd(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return v.toLocaleString(undefined, { style: "currency", currency: "USD" });
}

/** A day's spending. `waiting`: nothing bought is on record and the bank feed does not reach the day yet. */
export function spentOn(date: string, rows: { amount: number; spending: boolean }[] | null | undefined, through: string | null | undefined) {
  const bought = (rows ?? []).filter((t) => t.spending);
  return { total: bought.reduce((n, t) => n - Number(t.amount), 0), n: bought.length, waiting: !bought.length && (!through || date > through) };
}

/** A count with grouping: "12,345". */
export function count(n: number | null | undefined): string {
  return n === null || n === undefined ? "—" : n.toLocaleString();
}

/** A measurement: whole numbers from 100 up, one decimal under. */
export function amount(v: number | null | undefined, unit = ""): string {
  if (v === null || v === undefined) return "—";
  return `${v.toLocaleString([], { maximumFractionDigits: Math.abs(v) >= 100 ? 0 : 1 })}${unit ? ` ${unit}` : ""}`;
}

/** "1 photo", "12 photos". */
export function plural(n: number, word: string, many = `${word}s`): string {
  return `${n.toLocaleString()} ${n === 1 ? word : many}`;
}

/** How a value compares with usual, as words: "+12% vs usual". Null when there is nothing to compare. */
export function versus(value: number | null | undefined, usual: number | null | undefined): { text: string; change: number } | null {
  if (value === null || value === undefined || !usual) return null;
  const change = (value - usual) / usual;
  const pct = Math.round(change * 100);
  if (pct === 0) return { text: "same as usual", change: 0 };
  return { text: `${pct > 0 ? "+" : "−"}${Math.abs(pct)}% vs usual`, change };
}
