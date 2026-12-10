import { AnchorButton, Button, Tooltip } from "@blueprintjs/core";
import { useEffect, useRef, useState } from "react";
import { useSetting } from "../settings";
import { useNavigate } from "react-router-dom";
import { DATA, NAV, SETTINGS, placeOf, type NavEntry } from "../nav";

// wide landscape screens have the room for names; squarer, portrait and small ones start with icons
const ROOMY = "(min-width: 1100px) and (min-aspect-ratio: 7/5)";
const TIGHT = "(max-width: 900px)"; // too narrow to push the page aside: the open menu covers it
// an unfolded foldable held sideways (e.g. a foldable phone): a touch screen nearly as tall as wide. Names show, in a slimmer menu
// by shape rather than width, which depends on the screen zoom chosen; an ordinary phone on its side is far wider than tall
export const FOLD = "(pointer: coarse) and (min-width: 700px) and (min-aspect-ratio: 11/10) and (max-aspect-ratio: 15/8)";

export function useQuery(query: string) {
  const [matches, setMatches] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const list = window.matchMedia(query);
    const changed = () => setMatches(list.matches);
    list.addEventListener("change", changed);
    return () => list.removeEventListener("change", changed);
  }, [query]);
  return matches;
}

function stored(key: string): boolean | null {
  const value = localStorage.getItem(key);
  return value === "open" ? true : value === "icons" ? false : null;
}

/** Whether the side menu shows names. The default follows the shape of the screen; a choice made by
 * hand is remembered for that kind of shape, so a laptop and a tablet keep their own. */
export function useSideNav(path: string) {
  const roomy = useQuery(ROOMY);
  const fold = useQuery(FOLD);
  const tight = useQuery(TIGHT) && !fold;
  const key = fold ? "pn-nav-fold" : roomy ? "pn-nav-wide" : "pn-nav-compact";
  const [choice, setChoice] = useState<Record<string, boolean | null>>(() => ({
    "pn-nav-wide": stored("pn-nav-wide"),
    "pn-nav-compact": stored("pn-nav-compact"),
    "pn-nav-fold": stored("pn-nav-fold"),
  }));
  const [over, setOver] = useState(false);
  useEffect(() => setOver(false), [path, tight]);
  const pref = useSetting("nav");
  const first = useRef(true);
  // a new default from Settings replaces what was remembered from toggling by hand
  useEffect(() => {
    if (first.current) return void (first.current = false);
    for (const k of ["pn-nav-wide", "pn-nav-compact", "pn-nav-fold"]) localStorage.removeItem(k);
    setChoice({ "pn-nav-wide": null, "pn-nav-compact": null, "pn-nav-fold": null });
  }, [pref]);
  const open = tight ? over : choice[key] ?? (pref === "open" ? true : pref === "icons" ? false : fold || roomy);
  const toggle = () => {
    if (tight) return setOver((o) => !o);
    localStorage.setItem(key, open ? "icons" : "open");
    setChoice({ ...choice, [key]: !open });
  };
  return { open, fold, covering: tight && over, toggle, close: () => setOver(false) };
}

export default function SideNav({ path, menu }: { path: string; menu: ReturnType<typeof useSideNav> }) {
  const navigate = useNavigate();
  const here = placeOf(path)?.entry.path;
  const item = (entry: NavEntry) => (
    <Tooltip key={entry.path} content={entry.label} placement="right" disabled={menu.open} fill hoverOpenDelay={100}>
      <AnchorButton variant="minimal" fill alignText="start" icon={entry.icon} text={menu.open ? entry.label : undefined}
        aria-label={entry.label} aria-current={here === entry.path ? "page" : undefined}
        className="pn-navitem" href={entry.path}
        onClick={(e: React.MouseEvent) => {
          if (e.ctrlKey || e.metaKey || e.shiftKey) return; // a new tab or window, as for any link
          e.preventDefault();
          menu.close();
          navigate(entry.path);
        }} />
    </Tooltip>
  );
  return (
    <>
      {menu.covering && <div className="pn-backdrop" onClick={menu.close} />}
      <nav className="pn-sidebar" id="pn-nav" aria-label="Sections">
        <div className="pn-navlist">
          {NAV.map(({ group, entries }) => (
            <section key={group} aria-label={group}>
              <div className="pn-navgroup" aria-hidden>{group}</div>
              {entries.map(item)}
            </section>
          ))}
        </div>
        <div className="pn-navfoot">
          {item(DATA)}
          {item(SETTINGS)}
          <Button variant="minimal" fill alignText="start" className="pn-navitem" icon={menu.open ? "double-chevron-left" : "double-chevron-right"}
            text={menu.open ? "Collapse" : undefined} aria-label={menu.open ? "Collapse menu" : "Expand menu"} title={`${menu.open ? "Collapse" : "Expand"} menu  [`}
            aria-expanded={menu.open} aria-controls="pn-nav" onClick={menu.toggle} />
        </div>
      </nav>
    </>
  );
}
