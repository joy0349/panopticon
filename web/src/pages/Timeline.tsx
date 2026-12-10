import { Button, ButtonGroup, Callout, Classes, HTMLSelect, InputGroup, Intent, Spinner, Tag } from "@blueprintjs/core";
import { fullDay, shortDay, day as fmtDay } from "../format";
import type { IconName } from "@blueprintjs/icons";
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { isoDay } from "../api";
import { setting } from "../settings";
import { weekdayOf } from "../zone";
import MapView, { type Marker, type Overlay } from "../components/MapView";
import { FOLD, useQuery } from "../components/SideNav";
import { clock, dayName, DEFAULT_SOURCES, entries, KINDS, kindHex, merge, MOST, ORDER, type Entry, type Kind } from "../components/timeline/entries";
import Inspector, { Line } from "../components/timeline/Inspector";
import Lanes from "../components/timeline/Lanes";
import { around, centre, dates, DAY, detailed, fromParams, HOUR, MIN, midnight, pan, PRESETS, presetOf, shiftDay, span, toParams, type View } from "../components/timeline/scale";
import Panel from "../components/timeline/Panel";
import Sources from "../components/timeline/Sources";
import Summary, { Overview } from "../components/timeline/Summary";
import { useDays, useDensity, useDocuments, useMap } from "../components/timeline/useDays";
import { track } from "../trackpos";
import { useTheme } from "../theme";

const HIDDEN = "pn-timeline-hidden";
const SOURCES = "pn-timeline-sources"; // the lanes saved as the default, in this browser
const SPEEDS: [number, string][] = [[5, "5 min/s"], [15, "15 min/s"], [60, "1 h/s"], [180, "3 h/s"], [1440, "1 day/s"]];
const PRESET_DAYS: Record<string, number> = { day: 1, "3d": 3, week: 7, month: 31 };

function stored<T>(key: string, fallback: T): T {
  try {
    return JSON.parse(localStorage.getItem(key) ?? "") ?? fallback;
  } catch {
    return fallback;
  }
}

/** a saved choice of lanes, in their usual order and no more than there is room for */
function savedSources(): Kind[] {
  const saved = stored<unknown>(SOURCES, null);
  return Array.isArray(saved) ? ORDER.filter((k) => saved.includes(k)).slice(0, MOST) : DEFAULT_SOURCES;
}

const noonOf = (date: string) => midnight(date) + 12 * HOUR;

function heading(v: View): string {
  const first = new Date(v.from);
  const last = new Date(v.to - 1);
  if (first.toDateString() === last.toDateString()) {
    const day = fullDay(first);
    return presetOf(v) === "day" ? day : `${day}, ${clock(v.from)} – ${clock(v.to)}`;
  }
  return `${shortDay(first)} – ${fmtDay(last, { year: true })}`;
}

/** The view lives in the page; the address follows it a moment later, without adding to the history. */
function useView(): [View, (v: View) => void] {
  const [params, setParams] = useSearchParams();
  const address = params.toString();
  const [view, setView] = useState(() => fromParams(params));
  const written = useRef(address);
  useEffect(() => {
    if (address === written.current) return;
    written.current = address; // someone else changed it: a link, or the back button
    setView(fromParams(new URLSearchParams(address)));
  }, [address]);
  useEffect(() => {
    const timer = setTimeout(() => {
      const next = new URLSearchParams(toParams(view)).toString();
      if (next === written.current) return;
      written.current = next;
      setParams(new URLSearchParams(next), { replace: true });
    }, 400);
    return () => clearTimeout(timer);
    // setParams changes with the address; only a new view is to be written
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view]);
  return [view, setView];
}

/** Follows `value`, but no more often than every `ms`: a drag that runs on crosses many dates a second. */
function usePaced(value: string, ms = 700): string {
  const [shown, setShown] = useState(value);
  const last = useRef(0);
  useEffect(() => {
    const timer = setTimeout(() => {
      last.current = Date.now();
      setShown(value);
    }, Math.max(0, last.current + ms - Date.now()));
    return () => clearTimeout(timer);
  }, [value, ms]);
  return shown;
}

/** The dates a longer fetch asks for: whole weeks around the view, so that small moves ask nothing new. */
function padded(all: string[]): [string, string] {
  const first = { mon: 1, sun: 0, sat: 6 }[setting("week")];
  const back = (weekdayOf(all[0]) - first + 7) % 7;
  const ahead = 6 - ((weekdayOf(all[all.length - 1]) - first + 7) % 7);
  const wide = all.length + back + ahead <= 92;
  return wide ? [shiftDay(all[0], -back), shiftDay(all[all.length - 1], ahead)] : [all[0], all[all.length - 1]];
}

export default function TimelinePage() {
  const [view, setView] = useView();
  const theme = useTheme(); // the map's marker colours follow it
  const narrow = useQuery("(max-width: 700px)"); // a phone held upright; an unfolded Fold is wider
  const fold = useQuery(FOLD); // little height: one row of controls, so that the lanes end about a third of the way down
  const detail = detailed(view);
  const inView = dates(view);
  const middle = isoDay(new Date(centre(view)));
  const visible = detail ? inView : [];

  // the middle day first, then the rest outwards, then the days just off screen
  const near = [...visible].sort((a, b) => Math.abs(noonOf(a) - centre(view)) - Math.abs(noonOf(b) - centre(view)));
  const wanted = [...new Set([middle, ...near, ...(detail ? [shiftDay(inView[0], -1), shiftDay(inView[inView.length - 1], 1)] : [])])];
  const days = useDays(wanted);
  const [round, setRound] = useState(0);
  const [farFirst, farLast] = usePaced(padded(inView).join(":")).split(":");
  const [nearFirst, nearLast] = usePaced(`${inView[0]}:${inView[inView.length - 1]}`).split(":");
  const density = useDensity(farFirst, farLast, !detail);
  const docs = useDocuments(usePaced(middle));

  const [box, setBox] = useState(""); // which mailbox's mail to show; "" is all
  // the days just off screen count too, once here: tonight's sleep arrives with tomorrow
  const nearby = detail ? [shiftDay(inView[0], -1), ...inView, shiftDay(inView[inView.length - 1], 1)] : [];
  const loaded = nearby.map((d) => days.get(d)?.day).filter((d) => d !== undefined);
  const boxes = [...new Set(loaded.flatMap((d) => d.emails ?? []).map((m) => m.mailbox))].sort();
  const chosen = boxes.includes(box) ? box : "";
  const everything = useMemo(() => {
    const all = merge(loaded);
    if (!all) return [];
    return entries(chosen && all.emails ? { ...all, emails: all.emails.filter((m) => m.mailbox === chosen) } : all);
    // `loaded` is a new array every time; what it holds changes only with these
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days.version, nearby.join(","), chosen]);

  // which lanes there are: ticked in the menu, kept only if saved as the default
  const [fallback, setFallback] = useState(savedSources);
  const [sources, setSources] = useState(fallback);
  const list = useMemo(() => everything.filter((e) => sources.includes(e.kind)), [everything, sources]);

  const [hidden, setHidden] = useState<Kind[]>(() => stored<Kind[]>(HIDDEN, []));
  const hide = (k: Kind) => {
    const next = hidden.includes(k) ? hidden.filter((x) => x !== k) : [...hidden, k];
    setHidden(next);
    localStorage.setItem(HIDDEN, JSON.stringify(next));
  };
  const onScreen = useMemo(() => list.filter((e) => !hidden.includes(e.kind) && e.start < view.to && Math.max(e.end, e.start + 1) > view.from), [list, hidden, view]);

  // selection
  const [picked, setPicked] = useState<Entry | null>(null);
  const [focus, setFocus] = useState(0); // grows with every click, so the map goes there again
  // far out, ask for whole weeks, so that dragging does not fetch the track again and again
  const [mapFirst, mapLast] = detail ? [nearFirst, nearLast] : [farFirst, farLast];
  const map = useMap(mapFirst, mapLast, true, round);
  const current = picked ? list.find((e) => e.key === picked.key) ?? picked : null;
  const detailsBox = useRef<HTMLElement>(null);
  const mapBox = useRef<HTMLElement>(null);
  const listBox = useRef<HTMLUListElement>(null);
  const reveal = (el: HTMLElement | null) => requestAnimationFrame(() => el?.scrollIntoView({ behavior: "smooth", block: "nearest" }));
  const toggleSource = (k: Kind) => {
    const on = sources.includes(k);
    if (!on && sources.length >= MOST) return;
    setSources(ORDER.filter((x) => (x === k ? !on : sources.includes(x))));
    if (on && picked?.kind === k) setPicked(null);
  };
  const saveSources = () => {
    localStorage.setItem(SOURCES, JSON.stringify(sources));
    setFallback(sources);
  };
  const resetSources = () => {
    localStorage.removeItem(SOURCES);
    localStorage.removeItem(HIDDEN);
    setFallback(DEFAULT_SOURCES);
    setSources(DEFAULT_SOURCES);
    setHidden([]);
    if (picked && !DEFAULT_SOURCES.includes(picked.kind)) setPicked(null);
  };
  const same = (a: Kind[], b: Kind[]) => a.join() === b.join();
  const select = (e: Entry) => {
    setPicked(e);
    setFocus((n) => n + 1);
    setAsked((n) => n + 1);
  };
  // bring the details into sight if the click was made out of it, after they have been drawn: they change height
  const [asked, setAsked] = useState(0);
  useEffect(() => {
    if (!asked) return;
    const frame = requestAnimationFrame(() => {
      const el = detailsBox.current;
      if (!el) return;
      const at = el.getBoundingClientRect();
      if (at.top >= 36 && at.bottom <= window.innerHeight) return;
      if (narrow) el.scrollIntoView({ block: at.top < 36 ? "start" : "nearest" });
      else el.closest(".pn-content")?.scrollTo({ top: 0 }); // the first screen holds timeline, map and details
    });
    return () => cancelAnimationFrame(frame);
  }, [asked]);
  // a newly picked thing is read from its beginning
  useEffect(() => {
    detailsBox.current?.querySelector(".pn-tl-body")?.scrollTo({ top: 0 });
  }, [picked?.key]);
  // keep the picked line in sight in the list, without moving the page
  useEffect(() => {
    const ul = listBox.current;
    const row = ul?.querySelector<HTMLElement>(".pn-picked");
    if (!ul || !row) return;
    const top = row.getBoundingClientRect().top - ul.getBoundingClientRect().top;
    if (top < 24 || top > ul.clientHeight - 30) ul.scrollTop += top - ul.clientHeight / 3;
  }, [picked?.key]);
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !(e.target as HTMLElement).closest?.("input, textarea, select")) setPicked(null);
    };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, []);

  // replay: `cursor` is a moment, or null to see everything at once
  const [cursor, setCursor] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(15);
  const last = Math.max(view.from, Math.min(view.to - 1, Date.now())); // nothing can be replayed past now
  const edge = useRef(last);
  edge.current = last;
  const scrub = (t: number) => {
    setPlaying(false);
    setCursor(Math.min(t, Date.now()));
  };
  const play = () => {
    if (playing) return setPlaying(false);
    if (cursor === null || cursor < view.from || cursor >= last) setCursor(view.from);
    setPlaying(true);
  };
  useEffect(() => {
    if (!playing) return;
    const timer = setInterval(() => {
      setCursor((c) => {
        const next = (c ?? edge.current) + (speed * MIN) / 10;
        if (next >= edge.current) {
          setPlaying(false);
          return edge.current;
        }
        return next;
      });
    }, 100);
    return () => clearInterval(timer);
  }, [playing, speed]);
  const whole = () => {
    setPlaying(false);
    setCursor(null);
  };

  // where each thing belongs on the map: where it says, or where the phone was then
  const trail = useMemo(() => track(map.data), [map.data]);
  const spot = (e: Entry): Marker | null => {
    const at = e.pos ?? trail.at(e.start);
    return at ? { key: e.key, at, color: kindHex(e.kind), t: e.start } : null;
  };
  const markers = useMemo(() => onScreen.map(spot).filter((m): m is Marker => m !== null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [onScreen, trail, theme]);
  const marked = current ? spot(current) : null;
  // the pin: where the replay has got to, else where the picked thing happened, else the newest reading in view
  const when = (t: number) => (inView.length > 1 || isoDay(new Date(t)) !== isoDay(new Date()) ? `${dayName(t)}, ` : "") + clock(t);
  const here = cursor === null ? null : trail.at(cursor);
  const seen = trail.last(Math.min(view.to, Date.now()));
  const pin: Overlay["pin"] = cursor !== null ? (here ? { at: here, label: when(cursor) } : null)
    : current ? (marked ? { at: marked.at, label: when(current.start) } : null)
      : seen && seen.t >= view.from ? { at: seen.at, label: `Last seen ${when(seen.t)}` } : null;
  const overlay: Overlay = {
    cursor,
    here,
    pin,
    trail: cursor === null ? [] : trail.upTo(cursor),
    markers: cursor === null ? [] : markers.filter((m) => m.t <= cursor),
    selected: marked,
    focus,
    onPick: (key) => {
      const found = list.find((e) => e.key === key);
      if (found) {
        setPicked(found);
        setFocus((n) => n + 1);
      }
    },
  };
  const happening = cursor === null ? [] : onScreen.filter((e) => e.start <= cursor && Math.max(e.end, e.start + 5 * MIN) >= cursor).slice(-12);

  const reload = () => {
    days.reload();
    setRound((r) => r + 1);
  };

  // moving about
  const preset = presetOf(view);
  const go = (date: string) => {
    const p = PRESETS.find((x) => x.key === preset);
    setView(p ? p.view(noonOf(date)) : around(midnight(date) + (centre(view) - midnight(middle)), span(view)));
  };
  const step = (by: 1 | -1) => (PRESET_DAYS[preset] ? go(shiftDay(middle, by * PRESET_DAYS[preset])) : setView(pan(view, by * span(view) * 0.8)));
  const today = () => (preset === "1h" || preset === "6h" ? setView(around(Date.now(), span(view))) : go(isoDay(new Date())));
  const zoomTo = (key: string) => {
    const p = PRESETS.find((x) => x.key === key)!;
    const inside = (t: number | null | undefined): t is number => t !== null && t !== undefined && t >= view.from && t < view.to;
    const short = key === "1h" || key === "6h";
    // stay on what is being looked at
    const at = inside(current?.start) ? current!.start : inside(cursor) ? cursor : short && inside(Date.now()) ? Date.now() : centre(view);
    let next = p.view(at);
    // a longer view about now should not be half empty future: end it after tomorrow
    if (PRESET_DAYS[key] > 1 && at <= Date.now()) {
      const limit = midnight(isoDay(new Date()), 2);
      const over = Math.round((next.to - limit) / DAY);
      if (over > 0) next = p.view(noonOf(shiftDay(isoDay(new Date(centre(next))), -over)));
    }
    setView(next);
  };
  const zoomEntry = (e: Entry) => setView(around((e.start + e.end) / 2, Math.max(HOUR, (e.end - e.start) * 1.6)));

  const mid = days.get(middle);
  const day = mid?.day;
  const loading = detail ? visible.some((d) => !days.get(d)) : density.loading;
  const failed = visible.filter((d) => days.get(d)?.error);

  const rows: React.ReactNode[] = [];
  if (detail) {
    let on = "";
    const headed = inView.length > 1 || onScreen.some((e) => e.start < view.from);
    for (const e of onScreen) {
      // what began before the view is listed first, with its own date, so that its time does not read as one of today's
      const earlier = e.start < view.from;
      const group = earlier ? "Already under way" : dayName(e.start);
      if (headed && group !== on) rows.push(<li key={`h-${group}`} className="pn-tl-datehead">{(on = group)}</li>);
      rows.push(<Line key={e.key} entry={e} dated={earlier} selected={current?.key === e.key} onSelect={select} />);
    }
  }
  const part = (title: string, icon: IconName, extra: string | undefined, children: React.ReactNode, ref?: React.Ref<HTMLElement>, className?: string) => (
    <Panel title={title} icon={icon} extra={extra} innerRef={ref} className={className}>{children}</Panel>
  );
  const details = part("Details", "info-sign", current ? KINDS[current.kind].name : undefined,
    <Inspector entry={current} cursor={cursor} near={happening} placed={!!marked} onMap={() => { setFocus((n) => n + 1); reveal(mapBox.current); }}
      onZoom={zoomEntry} onNamed={reload} onSelect={select} onClear={() => setPicked(null)}
      overview={<Overview date={middle} day={day} error={mid?.error} />} />, detailsBox, "pn-tl-details");

  const listed = part("In view", "list", detail ? onScreen.length.toLocaleString() : undefined,
    !detail ? <p className={Classes.TEXT_MUTED}>Zoom to a week or less to list single things. <Button size="small" text="Week" onClick={() => zoomTo("week")} /></p>
      : rows.length ? <ul className="pn-tl-list" ref={listBox}>{rows}</ul>
        : loading ? <Spinner size={20} /> : <p className={Classes.TEXT_MUTED}>Nothing to list in this stretch.</p>, undefined, "pn-tl-inview");

  return (
    <>
      <div className="pn-tl-first">
        <div className="pn-tl-bars">
          <div className="pn-toolbar">
            <h1 className="pn-title pn-title-inline">Timeline</h1>
            <ButtonGroup>
              <Button size="small" icon="chevron-left" aria-label="Earlier" onClick={() => step(-1)} />
              <Button size="small" text="Today" onClick={today} />
              <Button size="small" icon="chevron-right" aria-label="Later" onClick={() => step(1)} />
            </ButtonGroup>
            <InputGroup type="date" size="small" value={middle} onValueChange={(d) => d && go(d)} aria-label="Day" />
            <span className="pn-tl-heading" title={heading(view)}>{heading(view)}</span>
            {failed.length > 0 && (
              <Tag minimal intent={Intent.WARNING} icon="warning-sign" interactive onClick={reload} title={`Could not load ${failed.join(", ")}: ${days.get(failed[0])?.error}`}>Not loaded · try again</Tag>
            )}
            {!detail && density.error && <Tag minimal intent={Intent.WARNING} icon="warning-sign" title={density.error}>Overview unavailable</Tag>}
            {!detail && !!density.data?.missing.length && <Tag minimal icon="warning-sign" title="Photos or Proton mail are not in this overview right now.">Partial</Tag>}
          </div>
          <div className="pn-toolbar pn-tl-controls">
            {narrow || fold ? (
              <HTMLSelect aria-label="Zoom" value={preset} onChange={(e) => zoomTo(e.currentTarget.value)}
                options={[...(preset ? [] : [{ value: "", label: "Custom zoom" }]), ...PRESETS.map((p) => ({ value: p.key, label: p.label }))]} />
            ) : (
              <ButtonGroup>
                {PRESETS.map((p) => <Button key={p.key} size="small" text={p.label} active={preset === p.key} onClick={() => zoomTo(p.key)} />)}
              </ButtonGroup>
            )}
            <ButtonGroup>
              <Button size="small" intent={Intent.PRIMARY} icon={playing ? "pause" : "play"} text={fold ? undefined : playing ? "Pause" : "Replay"} aria-label={playing ? "Pause" : "Replay"} onClick={play} />
              <HTMLSelect aria-label="Replay speed" value={speed} onChange={(e) => setSpeed(Number(e.currentTarget.value))} options={SPEEDS.map(([v, label]) => ({ value: v, label }))} />
              <Button size="small" icon="cross" aria-label="Stop replay" title="Show everything again" disabled={cursor === null} onClick={whole} />
            </ButtonGroup>
            <HTMLSelect className="pn-tl-mailbox" aria-label="Mailbox" value={chosen} disabled={boxes.length < 2} onChange={(e) => setBox(e.currentTarget.value)}
              options={[{ value: "", label: "All mail" }, ...(boxes.length > 1 ? boxes.map((b) => ({ value: b, label: b === "proton" ? "Proton only" : b })) : [])]} />
            <span className={`${Classes.TEXT_MUTED} ${Classes.TEXT_SMALL} pn-tl-hint`}>
              {detail ? "Drag to move · Shift + scroll or pinch to zoom" : "Brighter means more · click a block to open that day"}
            </span>
          </div>
        </div>
        <Lanes view={view} onView={setView} list={list} density={density.data} loading={loading} sources={sources} hidden={hidden} onHide={hide}
          picker={<Sources chosen={sources} onToggle={toggleSource} unsaved={!same(sources, fallback)} onSave={saveSources}
            changed={!same(sources, DEFAULT_SOURCES) || !same(fallback, DEFAULT_SOURCES) || hidden.length > 0} onReset={resetSources} loading={loading} />}
          selected={current?.key ?? null} onSelect={select} cursor={cursor} onScrub={scrub} />
        <div className="pn-tl-bottom">
          {part("Map", "map", undefined,
            <>
              <div className="pn-tl-map">
                <MapView data={map.data} thumbnails={day?.thumbnails ?? false} range={`${mapFirst}:${mapLast}`} follow={false} overlay={overlay} />
              </div>
              {map.error && <Callout compact intent={Intent.WARNING}>The map is unavailable: {map.error}</Callout>}
            </>, mapBox, "pn-tl-mapbox")}
          {details}
        </div>
      </div>
      <div className="pn-tl-below">
        {listed}
        <Summary date={middle} day={day} docs={docs.loading ? null : docs.data} error={mid?.error} />
      </div>
    </>
  );
}
