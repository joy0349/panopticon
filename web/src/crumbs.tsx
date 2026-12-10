import { createContext, useContext, useEffect } from "react";

export interface Part {
  label: string;
  /** where it leads */
  to?: string;
  /** router state sent along, e.g. { reset: true } to open the page clean */
  state?: unknown;
}

/** What follows the page's name in the top bar: the tab, the person or document being looked at. The App shows it, a page sets it. */
export const SetLeaf = createContext<(parts: Part[]) => void>(() => undefined);

export function useCrumb(parts: (Part | null | undefined | false | "")[]) {
  const set = useContext(SetLeaf);
  const shown = parts.filter((p): p is Part => !!p && !!p.label);
  const key = JSON.stringify(shown);
  useEffect(() => {
    set(JSON.parse(key));
    return () => set([]);
  }, [key, set]);
}
