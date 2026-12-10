import { useCallback, useEffect, useRef, useState } from "react";
import { zone } from "../../zone";
import { api, isoDay, type Day, type DocumentList, type MapData } from "../../api";

const AT_ONCE = 2; // a day is a fair amount of work for the server

interface Slot {
  day?: Day;
  error?: string;
  at: number; // which round of loading it came from
  fetched: number;
}

const STALE = 5 * 60_000; // today is still happening: ask again after this long

/** Days as they are wanted, kept while the page is open. The first of `wanted` are fetched first. */
export function useDays(wanted: string[]) {
  const cache = useRef(new Map<string, Slot>());
  const busy = useRef(new Set<string>());
  const [round, setRound] = useState(0); // a new round fetches everything again, keeping what is shown until then
  const [version, setVersion] = useState(0);
  const key = wanted.join(",");

  useEffect(() => {
    for (const date of key ? key.split(",") : []) {
      if (busy.current.size >= AT_ONCE) break;
      const have = cache.current.get(date);
      const growing = date >= isoDay(new Date()) && have !== undefined && Date.now() - have.fetched > STALE;
      if (busy.current.has(date) || (have?.at === round && !growing)) continue;
      busy.current.add(date);
      api<Day>(`/api/day?date=${date}&tz=${encodeURIComponent(zone())}`)
        .then((day) => cache.current.set(date, { day, at: round, fetched: Date.now() }))
        .catch((e) => cache.current.set(date, { day: cache.current.get(date)?.day, error: String(e.message ?? e), at: round, fetched: Date.now() }))
        .finally(() => {
          busy.current.delete(date);
          setVersion((v) => v + 1);
        });
    }
  }, [key, round, version]);

  const reload = useCallback(() => setRound((r) => r + 1), []);
  return { get: (date: string) => cache.current.get(date), version, reload };
}

export interface Density {
  step_hours: number;
  lasting: string[]; // kinds measured in minutes; the others are counts
  missing: string[];
  kinds: Record<string, [string, number][]>;
}

function useFetched<T>(path: string | null, round: number, wait = 250) {
  const [state, setState] = useState<{ path: string; data?: T; error?: string } | null>(null);
  useEffect(() => {
    if (!path) return;
    let stale = false;
    const timer = setTimeout(() => {
      api<T>(path)
        .then((data) => !stale && setState({ path, data }))
        .catch((e) => !stale && setState({ path, error: String(e.message ?? e) }));
    }, wait);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [path, round, wait]);
  // what was fetched before stays on screen while the next one is on its way
  return { data: path ? state?.data ?? null : null, error: state?.path === path ? state?.error : undefined, loading: !!path && state?.path !== path };
}

const range = (first: string, last: string) => `start=${first}&end=${last}&tz=${encodeURIComponent(zone())}`;

export const useDensity = (first: string, last: string, on: boolean) => useFetched<Density>(on ? `/api/timeline/density?${range(first, last)}` : null, 0);
export const useMap = (first: string, last: string, on: boolean, round: number) => useFetched<MapData>(on ? `/api/map?${range(first, last)}` : null, round);
// documents are dated by day, not by time
export const useDocuments = (date: string) => useFetched<DocumentList>(`/api/documents?start=${date}&end=${date}`, 0);
