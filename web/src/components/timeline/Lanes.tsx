import { Icon } from "@blueprintjs/core";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { clock, dayName, KINDS, lasts, length, plural, type Entry, type Kind } from "./entries";
import { around, binned, detailed, HOUR, MIN, midnight, pan, PRESETS, SHORTEST, span, ticks, zoom, type View } from "./scale";
import type { Density } from "./useDays";
import { isoDay } from "../../api";

/** The timeline itself: one lane for each kind of thing, over a stretch of time that can be dragged and zoomed. */

const CELL = 11; // px: moments closer than this share a mark
const EDGE = 40; // px: a drag this close to an end, or beyond it, keeps the timeline running
const NOUN: Partial<Record<Kind, string>> = { message: "message", email: "email", photo: "photo", web: "web item", chat: "AI chat", task: "task" };

interface Tip {
  x: number;
  y: number;
  when: string;
  title: string;
  sub?: string;
}

interface Props {
  view: View;
  onView: (v: View) => void;
  list: Entry[]; // what is loaded for the days on screen
  density: Density | null; // used instead of the list when zoomed far out
  loading: boolean;
  sources: Kind[]; // the lanes, in order
  picker: React.ReactNode; // chooses them; sits above the names
  hidden: Kind[];
  onHide: (k: Kind) => void;
  selected: string | null;
  onSelect: (e: Entry) => void;
  cursor: number | null;
  onScrub: (t: number) => void;
}

const when = (e: Entry, v: View) => {
  const at = span(v) > 24 * HOUR || new Date(e.start).toDateString() !== new Date(v.from).toDateString() ? `${dayName(e.start)}, ` : "";
  return `${at}${clock(e.start)}${e.end - e.start >= MIN ? ` – ${clock(e.end)}` : ""}`;
};

/** the row of each bar, for lanes where overlapping bars sit one above the other */
function stack(list: Entry[], rows: number): Map<string, number> {
  const free = Array<number>(rows).fill(-Infinity);
  const out = new Map<string, number>();
  for (const e of list) {
    let n = free.findIndex((end) => end <= e.start);
    if (n < 0) n = free.indexOf(Math.min(...free));
    free[n] = Math.max(free[n], e.end);
    out.set(e.key, n);
  }
  return out;
}

export default function Lanes({ view, onView, list, density, loading, sources, picker, hidden, onHide, selected, onSelect, cursor, onScrub }: Props) {
  const root = useRef<HTMLDivElement>(null);
  const axis = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(800);
  const [tip, setTip] = useState<Tip | null>(null);
  const [band, setBand] = useState<[number, number] | null>(null); // the two moments of a range being chosen

  // gestures need the newest view, also between two renders
  const latest = useRef(view);
  latest.current = view;
  const move = (v: View) => {
    latest.current = v;
    setTip(null);
    onView(v);
  };

  useLayoutEffect(() => {
    const el = axis.current!;
    const seen = new ResizeObserver(() => setWidth(Math.max(1, el.clientWidth)));
    seen.observe(el);
    setWidth(Math.max(1, el.clientWidth));
    return () => seen.disconnect();
  }, []);

  const x = (t: number) => ((t - view.from) / span(view)) * width;
  const left = () => axis.current!.getBoundingClientRect().left;
  const timeAt = (clientX: number, v = latest.current) => v.from + ((clientX - left()) / width) * span(v);

  // a native listener: React's own cannot stop the browser from zooming the whole page
  useEffect(() => {
    const el = root.current!;
    const wheel = (e: WheelEvent) => {
      const v = latest.current;
      if (e.ctrlKey || e.metaKey) return; // left to the browser: it zooms the page
      const lines = e.deltaMode === 1 ? 33 : 1;
      if (e.shiftKey) {
        // with Shift held some browsers report the wheel as sideways
        const turn = (e.deltaY || e.deltaX) * lines;
        e.preventDefault();
        move(zoom(v, Math.exp(Math.max(-100, Math.min(100, turn)) * 0.003), timeAt(e.clientX)));
      } else if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        e.preventDefault();
        move(pan(v, ((e.deltaX * lines) / axis.current!.clientWidth) * span(v)));
      }
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  });

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || (e.target as HTMLElement).closest?.("input, textarea, select, [role=tab], [role=slider], .maplibregl-map, .bp6-overlay, .pn-tl-sources")) return;
      const v = latest.current;
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") move(pan(v, (e.key === "ArrowLeft" ? -1 : 1) * span(v) * (e.shiftKey ? 1 : 0.2)));
      else if (e.key === "+" || e.key === "=") move(zoom(v, 0.5));
      else if (e.key === "-") move(zoom(v, 2));
      else return;
      e.preventDefault();
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  });

  // drag the lanes to move, drag the axis to replay, shift-drag the axis to zoom to a range, two fingers to pinch.
  // A drag held at or past either end keeps the timeline running, faster the further out it is.
  const fingers = useRef(new Map<number, number>());
  const drag = useRef<{ x: number; at: number; anchor: number; view: View; axis: boolean; range: boolean; moved: boolean } | null>(null);
  const pinch = useRef<{ gap: number; mid: number; view: View } | null>(null);
  const dragged = useRef(false); // the click that ends a drag is not a click
  const running = useRef(0);

  /** puts things where the pointer now is */
  const follow = () => {
    const d = drag.current!;
    const box = axis.current!.getBoundingClientRect();
    const inside = Math.max(box.left, Math.min(box.right, d.at));
    if (d.range) setBand([d.anchor, timeAt(inside)]);
    else if (d.axis) onScrub(timeAt(inside));
    else move(pan(d.view, (-(d.at - d.x) / width) * span(d.view)));
  };

  const run = useRef<(seconds: number) => void>(() => undefined);
  run.current = (seconds) => {
    const d = drag.current;
    if (!d?.moved) return;
    const box = axis.current!.getBoundingClientRect();
    const right = d.at - (box.right - EDGE);
    const left = box.left + EDGE - d.at;
    // only toward the side being dragged to, so that a drag begun near an end does not run off the other way
    const side = right > 0 && d.at > d.x ? 1 : left > 0 && d.at < d.x ? -1 : 0;
    if (!side) return;
    const past = Math.min(200, side > 0 ? right : left);
    const speed = Math.min(4, 0.35 * (past / EDGE) ** 1.5); // widths of the view each second
    // dragging the lanes pulls time along behind the pointer; dragging a cursor or a range pushes ahead of it
    const toward = d.axis ? side : -side;
    if (d.axis && !d.range && toward > 0 && latest.current.to > Date.now()) return; // nothing to replay out there
    const by = toward * speed * seconds * span(latest.current);
    d.view = pan(d.view, by);
    if (d.axis) move(pan(latest.current, by));
    follow();
  };
  const start = () => {
    let before = performance.now();
    const frame = (now: number) => {
      run.current(Math.min(0.25, Math.max(0, now - before) / 1000)); // by the clock, also when frames are slow
      before = now;
      running.current = requestAnimationFrame(frame);
    };
    cancelAnimationFrame(running.current);
    running.current = requestAnimationFrame(frame);
  };
  useEffect(() => () => cancelAnimationFrame(running.current), []);

  const down = (e: React.PointerEvent) => {
    const target = e.target as HTMLElement;
    if (e.button !== 0 || !e.currentTarget.contains(target) || target.closest(".pn-tl-name")) return;
    dragged.current = false;
    fingers.current.set(e.pointerId, e.clientX);
    if (fingers.current.size === 2) {
      const [a, b] = [...fingers.current.values()];
      pinch.current = { gap: Math.max(20, Math.abs(a - b)), mid: (a + b) / 2, view: latest.current };
      drag.current = null;
      cancelAnimationFrame(running.current);
      dragged.current = true;
      return;
    }
    const onAxis = !!target.closest(".pn-tl-axis");
    drag.current = { x: e.clientX, at: e.clientX, anchor: timeAt(e.clientX), view: latest.current, axis: onAxis, range: onAxis && e.shiftKey, moved: false };
    if (onAxis) {
      e.currentTarget.setPointerCapture(e.pointerId);
      if (!e.shiftKey) onScrub(timeAt(e.clientX));
    }
  };
  const moving = (e: React.PointerEvent) => {
    if (!fingers.current.has(e.pointerId)) return;
    fingers.current.set(e.pointerId, e.clientX);
    if (pinch.current && fingers.current.size === 2) {
      const p = pinch.current;
      const [a, b] = [...fingers.current.values()];
      move(zoom(p.view, p.gap / Math.max(20, Math.abs(a - b)), timeAt(p.mid, p.view)));
      return;
    }
    const d = drag.current;
    if (!d) return;
    d.at = e.clientX;
    if (!d.moved && Math.abs(d.at - d.x) < 5) return;
    if (!d.moved) {
      d.moved = dragged.current = true;
      // captured only once it is a drag, so that a plain click still reaches the mark under it
      e.currentTarget.setPointerCapture(e.pointerId);
      start();
    }
    follow();
  };
  const up = (e: React.PointerEvent) => {
    fingers.current.delete(e.pointerId);
    if (fingers.current.size < 2) pinch.current = null;
    const d = drag.current;
    drag.current = null;
    cancelAnimationFrame(running.current);
    if (d?.range && band) {
      const [a, b] = [...band].sort((p, q) => p - q);
      if ((b - a) / span(latest.current) > 6 / width) move(around((a + b) / 2, b - a));
    }
    setBand(null);
  };
  const click = (go: () => void) => (e: React.MouseEvent) => {
    if (e.detail === 0 || !dragged.current) go(); // detail 0: from the keyboard
  };
  const hover = (t: Omit<Tip, "x" | "y">) => ({
    onPointerEnter: (e: React.PointerEvent) => e.pointerType === "mouse" && !drag.current && setTip({ ...t, x: e.clientX, y: e.clientY }),
    onPointerLeave: () => setTip(null),
  });

  const detail = detailed(view);
  const byKind = useMemo(() => {
    const out = new Map<Kind, Entry[]>();
    for (const e of list) {
      const found = out.get(e.kind);
      if (found) found.push(e);
      else out.set(e.kind, [e]);
    }
    return out;
  }, [list]);
  const marks = ticks(view, width);
  const now = Date.now();

  const bars = (k: Kind, here: Entry[]) => {
    const long = here.filter((e) => lasts(e) && e.end > view.from && e.start < view.to);
    const rows = k === "place" || k === "calendar" ? 2 : 1;
    const row = stack(long, rows);
    const two = rows === 2 && [...row.values()].some((n) => n > 0);
    return long.map((e) => {
      const a = Math.max(0, x(e.start));
      const w = Math.max(3, Math.min(width, x(e.end)) - a - 1);
      return (
        <button key={e.key} type="button" className={`pn-tl-bar${selected === e.key ? " pn-picked" : ""}${cursor !== null && e.start > cursor ? " pn-future" : ""}`}
          style={{ left: a, width: w, ["--kind" as string]: KINDS[k].color, ...(two ? { top: row.get(e.key) ? "51%" : 2, height: "45%", bottom: "auto" } : null) }}
          aria-label={`${when(e, view)}, ${e.title}`} onClick={click(() => onSelect(e))} {...hover({ when: when(e, view), title: e.title, sub: e.sub })}>
          {w > 44 && <span>{e.title}</span>}
        </button>
      );
    });
  };

  const dots = (k: Kind, here: Entry[]) => {
    const short = here.filter((e) => !lasts(e));
    const threads = short.filter((e) => e.at.length > 1 && e.end > view.from && e.start < view.to && x(e.end) - x(e.start) > 14);
    const items = short.flatMap((e) => (e.at.length ? e.at : [e.start]).map((t) => ({ t, e })));
    return (
      <>
        {threads.map((e) => (
          <i key={`${e.key}~`} className={`pn-tl-thread${selected === e.key ? " pn-picked" : ""}`} style={{ left: x(e.start), width: x(e.end) - x(e.start), background: KINDS[k].color }}
            onClick={click(() => onSelect(e))} {...hover({ when: when(e, view), title: e.title, sub: e.sub })} />
        ))}
        {binned(items, (i) => i.t, view, width, CELL).map((bin) => {
          const found = [...new Set(bin.items.map((i) => i.e))];
          const one = found.length === 1 ? found[0] : null;
          const size = Math.min(13, 8 + Math.log2(bin.items.length) * 1.4);
          const t = bin.items[0].t;
          const closer = !one && span(view) > SHORTEST * 1.01;
          const t2 = bin.items[bin.items.length - 1].t;
          const tell = one ? { when: when(one, view), title: one.title, sub: one.sub }
            : { when: `${span(view) > 24 * HOUR ? `${dayName(t)}, ` : ""}${clock(t)} – ${clock(t2)}`, title: `${bin.items.length} here`, sub: `${found.slice(0, 4).map((e) => e.title).join(" · ")}${closer ? " · click to zoom in" : ""}` };
          return (
            <button key={bin.x} type="button" className={`pn-tl-dot${found.some((e) => e.key === selected) ? " pn-picked" : ""}${cursor !== null && t > cursor ? " pn-future" : ""}`}
              style={{ left: bin.x - size / 2, width: size, height: size, background: KINDS[k].color }} aria-label={`${tell.when}, ${tell.title}`}
              onClick={click(() => (closer ? move(around((t + t2) / 2, Math.max(span(view) / 6, (t2 - t) * 2))) : onSelect(found[0])))} {...hover(tell)} />
          );
        })}
      </>
    );
  };

  const heat = (k: Kind, d: Density) => {
    const step = d.step_hours * HOUR;
    const lasting = d.lasting.includes(k);
    // blocks of a whole number of hours, wide enough to see and to click, counted from each midnight
    const size = [1, 3, 6, 12, 24].map((h) => h * HOUR).find((s) => s >= step && (s / span(view)) * width >= 8) ?? 24 * HOUR;
    const sums = new Map<number, number>();
    for (const [iso, v] of d.kinds[k] ?? []) {
      const t = Date.parse(iso);
      if (t + step <= view.from || t >= view.to) continue;
      const base = midnight(isoDay(new Date(t)));
      const cell = base + Math.floor((t - base) / size) * size;
      sums.set(cell, (sums.get(cell) ?? 0) + v);
    }
    const most = Math.max(1, ...sums.values());
    return (
      <svg width={width} height="100%">
        {[...sums.entries()].map(([t, v]) => {
          const share = lasting ? Math.min(1, v / (size / MIN)) : Math.sqrt(v / most);
          const tell = { when: `${dayName(t)}, ${clock(t)}`, title: lasting ? `${KINDS[k].name}: ${length(v * MIN)}` : plural(v, NOUN[k] ?? "item"), sub: "click for that day" };
          return <rect key={t} x={x(t)} y="10%" width={Math.max(2, (size / span(view)) * width - 2)} height="80%" rx={1} style={{ fill: KINDS[k].color }} fillOpacity={0.18 + 0.82 * share}
            onClick={click(() => move(PRESETS.find((p) => p.key === "day")!.view(midnight(isoDay(new Date(t)), 0) + 12 * HOUR)))} {...hover(tell)} />;
        })}
      </svg>
    );
  };

  return (
    <div className="pn-tl" ref={root} onPointerDown={down} onPointerMove={moving} onPointerUp={up} onPointerCancel={up}
      onDoubleClick={(e) => e.currentTarget.contains(e.target as Node) && !(e.target as HTMLElement).closest("button, .pn-tl-name") && move(zoom(latest.current, 0.4, timeAt(e.clientX)))}>
      <div className="pn-tl-name pn-tl-corner">{picker}</div>
      <div className="pn-tl-track pn-tl-axis" ref={axis} title="Drag to replay · Shift-drag to zoom to a range · Shift + scroll to zoom">
        {marks.map((k) => <span key={k.t} className={k.strong ? "pn-strong" : undefined} style={{ left: x(k.t) }}>{k.label}</span>)}
        {cursor !== null && cursor >= view.from && cursor < view.to && <b className="pn-tl-handle" style={{ left: Math.min(width - 32, Math.max(32, x(cursor))) }}>{clock(cursor)}</b>}
        {band && <i className="pn-tl-band" style={{ left: x(Math.min(...band)), width: Math.abs(x(band[1]) - x(band[0])) }} />}
      </div>
      {sources.map((k) => {
        const off = hidden.includes(k);
        const here = byKind.get(k) ?? [];
        return (
          <div key={k} style={{ display: "contents" }}>
            <button type="button" className={`pn-tl-name${off ? " pn-off" : ""}`} aria-pressed={!off} title={`${off ? "Show" : "Hide"} ${KINDS[k].name}`} onClick={() => onHide(k)}>
              <Icon icon={KINDS[k].icon} size={12} style={{ color: KINDS[k].color }} />
              <span>{KINDS[k].name}</span>
            </button>
            <div className={`pn-tl-track pn-tl-lane${off ? " pn-off" : ""}`}>
              {!off && (detail ? <>{bars(k, here)}{dots(k, here)}</> : density && heat(k, density))}
            </div>
          </div>
        );
      })}
      <div className="pn-tl-over" aria-hidden>
        {marks.map((k) => <i key={k.t} className={k.strong ? "pn-tl-grid pn-strong" : "pn-tl-grid"} style={{ left: x(k.t) }} />)}
        {now > view.from && now < view.to && <i className="pn-tl-now" style={{ left: x(now) }} />}
        {cursor !== null && cursor >= view.from && cursor < view.to && <i className="pn-tl-cursor" style={{ left: x(cursor) }} />}
      </div>
      {tip && (
        <div className="pn-tl-tip" style={{ left: Math.min(tip.x + 12, window.innerWidth - 300), top: tip.y + 14 }}>
          <div className="pn-mono">{tip.when}</div>
          <strong>{tip.title}</strong>
          {tip.sub && <div>{tip.sub}</div>}
        </div>
      )}
    </div>
  );
}
