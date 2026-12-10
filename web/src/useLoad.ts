import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";

export interface Loaded<T> {
  data: T | null;
  error: unknown;
  loading: boolean;
  /** fetch again, keeping what is shown until the answer arrives */
  reload: () => void;
  /** change what is shown without asking the server, after an action that returns the new state */
  setData: (d: T | null | ((old: T | null) => T | null)) => void;
}

/** The last answer for each path: a page you come back to shows it at once while the fresh one is fetched. */
const answers = new Map<string, unknown>();

/** GET a path and keep its answer. A null path loads nothing. Answers to an older path are dropped. */
export function useLoad<T>(path: string | null): Loaded<T> {
  const [data, setRaw] = useState<T | null>(() => (path !== null && (answers.get(path) as T | undefined)) || null);
  const shown = useRef(path);
  const setData = useCallback((d: T | null | ((old: T | null) => T | null)) => {
    setRaw((old) => {
      const next = typeof d === "function" ? (d as (o: T | null) => T | null)(old) : d;
      if (shown.current !== null) next === null ? answers.delete(shown.current) : answers.set(shown.current, next);
      return next;
    });
  }, []);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(path !== null);
  const asked = useRef(0);
  shown.current = path;

  const load = useCallback(() => {
    if (path === null) return;
    const n = ++asked.current;
    if (answers.has(path)) setRaw(answers.get(path) as T);
    setLoading(true);
    api<T>(path)
      .then((d) => {
        if (n !== asked.current) return;
        answers.set(path, d);
        setRaw(d);
        setError(null);
      })
      .catch((e) => n === asked.current && setError(e))
      .finally(() => n === asked.current && setLoading(false));
  }, [path]);

  useEffect(load, [load]);
  return { data, error, loading, reload: load, setData };
}

/** A value that follows `value` after it has held still for `ms`; for searches that ask the server as you type. */
export function useDebounced<T>(value: T, ms = 250): T {
  const [held, setHeld] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setHeld(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return held;
}
