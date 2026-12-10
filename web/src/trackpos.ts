import type { MapData } from "./api";

/** Where the phone was at a moment, worked out from the day's location track. */
export type Spot = [number, number]; // lon, lat

const HOUR = 3_600_000;
const NEAR = 2 * HOUR; // farther than this from any reading, the place is unknown

export interface Track {
  at: (t: number) => Spot | null;
  /** the points up to t, as lines that break across gaps of over an hour */
  upTo: (t: number) => Spot[][];
  /** the newest reading up to t, however long ago */
  last: (t: number) => { at: Spot; t: number } | null;
}

export function track(data: MapData | null): Track {
  // several devices may report: follow the one with the most points, so the path does not jump between them
  const counts = new Map<string, number>();
  for (const p of data?.points ?? []) counts.set(`${p.source}|${p.device}`, (counts.get(`${p.source}|${p.device}`) ?? 0) + 1);
  const main = [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0];
  const pts = (data?.points ?? []).filter((p) => `${p.source}|${p.device}` === main).map((p) => ({ t: Date.parse(p.ts), s: [p.lon, p.lat] as Spot }));
  pts.sort((a, b) => a.t - b.t);

  const after = (t: number) => {
    let lo = 0;
    let hi = pts.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (pts[mid].t < t) lo = mid + 1;
      else hi = mid;
    }
    return lo; // index of the first point at or after t
  };

  return {
    last(t) {
      const p = pts[after(t + 1) - 1];
      return p ? { at: p.s, t: p.t } : null;
    },
    at(t) {
      if (!pts.length) return null;
      const i = after(t);
      const next = pts[i];
      const prev = pts[i - 1];
      if (prev && next && next.t - prev.t <= HOUR) {
        const f = (t - prev.t) / (next.t - prev.t || 1);
        return [prev.s[0] + (next.s[0] - prev.s[0]) * f, prev.s[1] + (next.s[1] - prev.s[1]) * f];
      }
      const near = [prev, next].filter(Boolean).sort((a, b) => Math.abs(a!.t - t) - Math.abs(b!.t - t))[0];
      return near && Math.abs(near.t - t) <= NEAR ? near.s : null;
    },
    upTo(t) {
      const lines: Spot[][] = [];
      let last = -Infinity;
      for (const p of pts) {
        if (p.t > t) break;
        if (p.t - last > HOUR) lines.push([]);
        lines[lines.length - 1].push(p.s);
        last = p.t;
      }
      return lines.filter((l) => l.length > 1);
    },
  };
}
