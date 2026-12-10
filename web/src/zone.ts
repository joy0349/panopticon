import { browserZone, setting } from "./settings";

/** The time zone days and clocks are read in: the one chosen in Settings, else the browser's. */
export const zone = (): string => {
  const z = setting("zone");
  return z === "browser" ? browserZone : z;
};

const formatters = new Map<string, Intl.DateTimeFormat>();
function parter(tz: string) {
  let f = formatters.get(tz);
  if (!f) {
    f = new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", second: "numeric" });
    formatters.set(tz, f);
  }
  return f;
}

export interface Parts {
  y: number;
  m: number; // 1-12
  d: number;
  h: number;
  mi: number;
  s: number;
  dow: number; // 0 = Sunday
}

/** The calendar fields of an instant, in the chosen zone. */
export function partsOf(ms: number, tz = zone()): Parts {
  const got: Record<string, number> = {};
  for (const p of parter(tz).formatToParts(ms)) if (p.type !== "literal") got[p.type] = Number(p.value);
  const y = got.year, m = got.month, d = got.day;
  return { y, m, d, h: got.hour % 24, mi: got.minute, s: got.second, dow: new Date(Date.UTC(y, m - 1, d)).getUTCDay() };
}

const offset = (ms: number, tz: string) => {
  const p = partsOf(ms, tz);
  return Date.UTC(p.y, p.m - 1, p.d, p.h, p.mi, p.s) - Math.floor(ms / 1000) * 1000;
};

/** The instant at which the zone's clock reads this date and time (month 1-12; days and minutes may overflow). */
export function zonedTime(y: number, m: number, d: number, h = 0, mi = 0, tz = zone()): number {
  const guess = Date.UTC(y, m - 1, d, h, mi);
  const first = guess - offset(guess, tz);
  return guess - offset(first, tz);
}

/** 0 = Sunday, of a "YYYY-MM-DD" day (the same in every zone). */
export const weekdayOf = (date: string): number => {
  const [y, m, d] = date.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).getUTCDay();
};
