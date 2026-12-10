import { Button, ButtonGroup, Checkbox, Classes, HTMLSelect, InputGroup } from "@blueprintjs/core";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";
import type { Pair } from "../api";

type Point = { x: number; y: number };
type Person = Pair["a"] & { photos: number; links: number };
type Camera = { k: number; x: number; y: number };

const edgeKey = (p: Pair) => `${p.a.id}-${p.b.id}`;

// what was being looked at, kept while a person is open (and until the page is reloaded)
const kept = { least: 1, self: true, picked: null as string | null, kind: "photos" as string };

/** What a pair's strength is made of, in words. */
export function strength(p: Pair, kind: string): string {
  if (kind === "photos") return plural(p.photos, "photo");
  if (kind === "messages") return plural(p.photos, "mention");
  return [p.pics ? plural(p.pics, "photo") : "", p.msgs ? plural(p.msgs, "mention") : ""].filter(Boolean).join(", ");
}

/** Where everyone goes: connected people pull together, everyone pushes apart. No randomness,
 *  so the same pictures always draw the same map. */
function arrange(people: Person[], pairs: Pair[], pull: (p: Pair) => number = (p) => p.photos): Map<number, Point> {
  const order = [...people].sort((a, b) => b.photos - a.photos || a.id - b.id);
  const index = new Map(order.map((p, i) => [p.id, i]));
  // a sunflower spiral, the busiest in the middle
  const at = order.map((_, i) => ({ x: 40 * Math.sqrt(i + 0.5) * Math.cos(i * 2.39996), y: 40 * Math.sqrt(i + 0.5) * Math.sin(i * 2.39996) }));
  const top = Math.log1p(Math.max(1, ...pairs.map(pull)));
  const springs = pairs.map((p) => [index.get(p.a.id)!, index.get(p.b.id)!, 0.3 + (0.7 * Math.log1p(pull(p))) / top] as const);
  const ideal = 70;
  const reach = ideal * 4;
  const room = 38;
  const rounds = 400;
  for (let round = 0; round < rounds; round++) {
    const push = at.map(() => ({ x: 0, y: 0 }));
    for (let i = 0; i < at.length; i++) {
      for (let j = i + 1; j < at.length; j++) {
        const dx = at[i].x - at[j].x || 0.01;
        const dy = at[i].y - at[j].y || 0.01;
        const apart = dx * dx + dy * dy;
        // only neighbours push hard: separate groups are left for the inward pull to gather
        if (apart > reach * reach) continue;
        // and two dots never sit on one another
        const f = (ideal * ideal) / Math.max(apart, 25) + (apart < room * room ? room / Math.sqrt(apart) - 1 : 0) * 8;
        push[i].x += dx * f;
        push[i].y += dy * f;
        push[j].x -= dx * f;
        push[j].y -= dy * f;
      }
    }
    for (const [i, j, strength] of springs) {
      const dx = at[i].x - at[j].x;
      const dy = at[i].y - at[j].y;
      // a hub with many ties would otherwise drag everyone onto itself
      const f = (Math.hypot(dx, dy) / ideal) * strength * 0.5;
      const wi = f / Math.sqrt(order[i].links);
      const wj = f / Math.sqrt(order[j].links);
      push[i].x -= dx * wi;
      push[i].y -= dy * wi;
      push[j].x += dx * wj;
      push[j].y += dy * wj;
    }
    const heat = 30 * (1 - round / rounds) + 0.5;
    at.forEach((p, i) => {
      // a weak pull inward keeps separate groups from drifting away
      const x = push[i].x - p.x * 0.04;
      const y = push[i].y - p.y * 0.04;
      const length = Math.hypot(x, y) || 1;
      p.x += (x / length) * Math.min(length, heat);
      p.y += (y / length) * Math.min(length, heat);
    });
  }
  return new Map(order.map((p, i) => [p.id, at[i]]));
}

function peopleIn(pairs: Pair[]): Person[] {
  const found = new Map<number, Person>();
  for (const pair of pairs) {
    for (const end of [pair.a, pair.b]) {
      const p = found.get(end.id) ?? { ...end, photos: 0, links: 0 };
      p.photos += pair.photos;
      p.links += 1;
      found.set(end.id, p);
    }
  }
  return [...found.values()].sort((a, b) => b.photos - a.photos || a.id - b.id);
}

const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

/** The people in photos as a network: a dot for each person, a line for each pair seen together. */
export default function PeopleNetwork({ pairs, total, pictures, kind = "photos" }: { pairs: Pair[]; total: number; pictures: (pair: Pair) => ReactNode; kind?: "photos" | "messages" | "both" | "overlay" }) {
  // a different kind of connection has other numbers: start from every connection again
  const [least, setLeast] = useState(kept.kind === kind ? kept.least : 1);
  const [self, setSelf] = useState(kept.self);
  // "p12" a person, "e12-40" a pair
  const [picked, setPicked] = useState(kept.picked);
  const [over, setOver] = useState<{ key: string; x: number; y: number } | null>(null);
  const [q, setQ] = useState("");
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [camera, setCamera] = useState<Camera | null>(null); // null: fit everyone
  const [moved, setMoved] = useState(new Map<number, Point>());
  const svg = useRef<SVGSVGElement>(null);
  useEffect(() => {
    Object.assign(kept, { least, self, picked, kind });
  }, [least, self, picked, kind]);
  const together = kind === "photos" ? "in pictures with" : kind === "messages" ? "named alongside" : "connected to";
  const overlay = kind === "overlay";

  const hasSelf = pairs.some((p) => p.a.is_self || p.b.is_self);
  const shown = useMemo(() => pairs.filter((p) => p.photos >= least && (self || !(p.a.is_self || p.b.is_self))), [pairs, least, self]);
  const people = useMemo(() => peopleIn(shown), [shown]);
  // overlay: the photos make the shape of the map and the messages are drawn over it
  const placed = useMemo(() => arrange(people, shown, kind === "overlay" ? (p) => p.pics ?? 0 : undefined), [people, shown, kind]);
  const mostMsgs = Math.log1p(Math.max(1, ...shown.map((p) => p.msgs ?? 0)));
  useEffect(() => {
    setCamera(null);
    setMoved(new Map());
  }, [placed]);

  useLayoutEffect(() => {
    const el = svg.current!;
    const watch = new ResizeObserver(() => setSize({ w: el.clientWidth, h: el.clientHeight }));
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  const fitted = useMemo<Camera>(() => {
    const all = [...placed.values()];
    if (!all.length || !size.w) return { k: 1, x: size.w / 2, y: size.h / 2 };
    const xs = all.map((p) => p.x);
    const ys = all.map((p) => p.y);
    const [x1, x2, y1, y2] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const k = Math.min(2.5, Math.max(size.w - 140, 50) / Math.max(x2 - x1, 1), Math.max(size.h - 70, 50) / Math.max(y2 - y1, 1));
    return { k, x: size.w / 2 - (k * (x1 + x2)) / 2, y: size.h / 2 - (k * (y1 + y2)) / 2 };
  }, [placed, size]);
  const cam = camera ?? fitted;
  const world = (id: number) => moved.get(id) ?? placed.get(id)!;
  const screen = (id: number) => {
    const p = world(id);
    return { x: p.x * cam.k + cam.x, y: p.y * cam.k + cam.y };
  };

  const zoom = (factor: number, x = size.w / 2, y = size.h / 2) =>
    setCamera((have) => {
      const c = have ?? fitted;
      const k = Math.min(8, Math.max(0.1, c.k * factor));
      return { k, x: x - ((x - c.x) * k) / c.k, y: y - ((y - c.y) * k) / c.k };
    });
  const wheel = useRef<(e: WheelEvent) => void>(() => undefined);
  wheel.current = (e) => {
    if (e.ctrlKey) return; // left to the browser, as on the timeline
    e.preventDefault();
    const box = svg.current!.getBoundingClientRect();
    zoom(Math.exp(-(e.deltaY || e.deltaX) * 0.0015), e.clientX - box.left, e.clientY - box.top);
  };
  useEffect(() => {
    const el = svg.current!;
    const listen = (e: WheelEvent) => wheel.current(e);
    el.addEventListener("wheel", listen, { passive: false });
    return () => el.removeEventListener("wheel", listen);
  }, []);

  // one pointer drags a person or the whole map; two pinch
  const fingers = useRef(new Map<number, Point>());
  const press = useRef<{ key: string | null; from: Point; dragged: boolean } | null>(null);
  const local = (e: ReactPointerEvent) => {
    const box = svg.current!.getBoundingClientRect();
    return { x: e.clientX - box.left, y: e.clientY - box.top };
  };
  const keyAt = (target: EventTarget) => (target as Element).closest("[data-key]")?.getAttribute("data-key") ?? null;
  const down = (e: ReactPointerEvent) => {
    if (e.button !== 0) return;
    svg.current!.setPointerCapture(e.pointerId);
    fingers.current.set(e.pointerId, local(e));
    press.current = fingers.current.size === 1 ? { key: keyAt(e.target), from: local(e), dragged: false } : null;
    setOver(null);
  };
  const move = (e: ReactPointerEvent) => {
    const now = local(e);
    const was = fingers.current.get(e.pointerId);
    if (!was) {
      const key = keyAt(e.target);
      setOver(key ? { key, ...now } : null);
      return;
    }
    if (fingers.current.size === 2) {
      const other = [...fingers.current].find(([id]) => id !== e.pointerId)![1];
      const before = Math.hypot(was.x - other.x, was.y - other.y) || 1;
      zoom(Math.hypot(now.x - other.x, now.y - other.y) / before, (now.x + other.x) / 2, (now.y + other.y) / 2);
      fingers.current.set(e.pointerId, now);
      return;
    }
    const held = press.current;
    if (held && !held.dragged && Math.hypot(now.x - held.from.x, now.y - held.from.y) < 5) return;
    if (held) held.dragged = true;
    const dx = now.x - was.x;
    const dy = now.y - was.y;
    fingers.current.set(e.pointerId, now);
    if (held?.key?.startsWith("p")) {
      const id = Number(held.key.slice(1));
      setMoved((have) => {
        const p = have.get(id) ?? placed.get(id)!;
        return new Map(have).set(id, { x: p.x + dx / cam.k, y: p.y + dy / cam.k });
      });
      setCamera((have) => have ?? fitted);
    } else {
      setCamera((have) => {
        const c = have ?? fitted;
        return { ...c, x: c.x + dx, y: c.y + dy };
      });
    }
  };
  const up = (e: ReactPointerEvent) => {
    if (!fingers.current.delete(e.pointerId)) return;
    if (e.type === "pointerup" && press.current && !press.current.dragged) setPicked(press.current.key);
    press.current = null;
  };

  const byId = new Map(people.map((p) => [p.id, p]));
  const byEdge = new Map(shown.map((p) => [edgeKey(p), p]));
  const exists = (key: string | null | undefined) => (!key ? null : (key[0] === "p" ? byId.has(Number(key.slice(1))) : byEdge.has(key.slice(1))) ? key : null);
  const chosen = exists(picked);
  const focus = exists(over?.key) ?? chosen;
  const person = chosen?.[0] === "p" ? byId.get(Number(chosen.slice(1)))! : null;
  const pair = chosen?.[0] === "e" ? byEdge.get(chosen.slice(1))! : null;

  // who and which lines stay lit
  const lit = new Set<number>();
  const litEdges = new Set<string>();
  if (focus?.[0] === "p") {
    const id = Number(focus.slice(1));
    lit.add(id);
    for (const p of shown) {
      if (p.a.id === id || p.b.id === id) {
        lit.add(p.a.id).add(p.b.id);
        litEdges.add(edgeKey(p));
      }
    }
  } else if (focus) {
    const p = byEdge.get(focus.slice(1))!;
    lit.add(p.a.id).add(p.b.id);
    litEdges.add(edgeKey(p));
  }
  const wanted = q.trim().toLowerCase();
  const matches = wanted ? people.filter((p) => p.name.toLowerCase().includes(wanted)) : [];
  for (const m of focus ? [] : matches) lit.add(m.id);
  const dimming = focus !== null || matches.length > 0;

  const most = Math.max(1, ...people.map((p) => p.photos));
  // smaller dots when the whole map has to be squeezed into a small window
  const squeeze = Math.min(1, Math.max(0.5, cam.k));
  const radius = (p: Person) => (4 + 12 * Math.sqrt(p.photos / most)) * squeeze;
  const strongest = Math.log1p(Math.max(1, ...shown.map((p) => p.photos)));

  // names, the most telling first; one that would cover another is left out until there is room
  const taken: [number, number, number, number][] = [];
  const names: { p: Person; x: number; y: number }[] = [];
  const first = (p: Person) => (focus === `p${p.id}` ? 3 : lit.has(p.id) ? 2 : p.is_self ? 1 : 0);
  if (size.w) {
    for (const p of [...people].sort((a, b) => first(b) - first(a))) {
      if (dimming && !lit.has(p.id)) continue;
      const at = screen(p.id);
      const half = (p.name.length * 6.4) / 2 + 3;
      const y = at.y + radius(p) + 12;
      const box: [number, number, number, number] = [at.x - half, y - 11, at.x + half, y + 3];
      if (at.x < 0 || at.x > size.w || at.y < 0 || at.y > size.h) continue;
      if (first(p) < 3 && taken.some((t) => box[0] < t[2] && box[2] > t[0] && box[1] < t[3] && box[3] > t[1])) continue;
      taken.push(box);
      names.push({ p, x: at.x, y });
    }
  }

  const show = (id: number) => {
    setPicked(`p${id}`);
    const p = world(id);
    const k = Math.max(cam.k, 1.2);
    setCamera({ k, x: size.w / 2 - p.x * k, y: size.h / 2 - p.y * k });
  };

  const tip = (() => {
    const key = exists(over?.key);
    if (!key) return null;
    if (key[0] === "p") {
      const p = byId.get(Number(key.slice(1)))!;
      return [p.name, `${together} ${p.links === 1 ? "1 person" : `${p.links} people`}`];
    }
    const p = byEdge.get(key.slice(1))!;
    return [`${p.a.name} and ${p.b.name}`, kind === "photos" ? `${strength(p, kind)} together` : strength(p, kind)];
  })();

  const theirs = person ? shown.filter((p) => p.a.id === person.id || p.b.id === person.id) : [];

  return (
    <>
      <div className="pn-row pn-net-bar">
        <InputGroup
          leftIcon="search"
          value={q}
          onValueChange={setQ}
          placeholder="find a person, then Enter"
          aria-label="Find a person on the map"
          onKeyDown={(e) => e.key === "Enter" && matches[0] && show(matches[0].id)}
          className="pn-net-find"
        />
        <HTMLSelect value={least} onChange={(e) => setLeast(Number(e.target.value))} aria-label={kind === "photos" ? "Fewest photos together" : kind === "messages" ? "Fewest mentions" : "Fewest photos and mentions"}>
          {[1, 2, 3, 5, 10, 25].map((n) => (
            <option key={n} value={n}>
              {n === 1 ? "Every connection" : kind === "photos" ? `At least ${n} photos together` : kind === "messages" ? `At least ${n} mentions` : `At least ${n} photos and mentions`}
            </option>
          ))}
        </HTMLSelect>
        {hasSelf && <Checkbox checked={self} onChange={() => setSelf(!self)} label="Include me" className="pn-net-check" />}
        <ButtonGroup>
          <Button icon="zoom-in" aria-label="Zoom in" title="Zoom in" onClick={() => zoom(1.4)} />
          <Button icon="zoom-out" aria-label="Zoom out" title="Zoom out" onClick={() => zoom(1 / 1.4)} />
          <Button
            icon="zoom-to-fit"
            aria-label="Reset the map"
            title="Reset the map"
            onClick={() => {
              setCamera(null);
              setMoved(new Map());
            }}
          />
        </ButtonGroup>
        {overlay && (
          <span className="pn-net-legend" aria-label="Legend">
            <svg width="26" height="8" aria-hidden="true"><line x1="0" y1="4" x2="26" y2="4" className="pn-net-edge" strokeWidth="2.5" strokeOpacity="0.6" /></svg> photos
            <svg width="26" height="8" aria-hidden="true"><line x1="0" y1="4" x2="26" y2="4" className="pn-net-edge pn-msg" strokeWidth="2.5" /></svg> messages
          </span>
        )}
        <span className={Classes.TEXT_MUTED}>
          {people.length} people, {plural(shown.length, "connection")}
          {total > pairs.length ? ` (from the ${pairs.length} strongest of ${total.toLocaleString()})` : ""}
        </span>
      </div>
      <div className="pn-net">
        <div className="pn-net-canvas">
          <svg
            ref={svg}
            role="group"
            aria-label="Network of people connected by photos, names in messages, or both. The list view has the same figures as a table."
            className={over ? "pn-net-over" : undefined}
            onPointerDown={down}
            onPointerMove={move}
            onPointerUp={up}
            onPointerCancel={up}
            onPointerLeave={() => setOver(null)}
          >
            {size.w > 0 &&
              shown.map((p) => {
                const a = screen(p.a.id);
                const b = screen(p.b.id);
                const key = edgeKey(p);
                const strength = Math.log1p(p.photos) / strongest;
                const on = litEdges.has(key);
                return (
                  <g key={key} data-key={`e${key}`}>
                    <line className="pn-net-hit" x1={a.x} y1={a.y} x2={b.x} y2={b.y} />
                    {(!overlay || (p.pics ?? 0) > 0) && (
                      <line
                        className={`pn-net-edge${on ? " pn-on" : ""}`}
                        x1={a.x}
                        y1={a.y}
                        x2={b.x}
                        y2={b.y}
                        strokeWidth={overlay ? 0.75 + 4.25 * (Math.log1p(p.pics ?? 0) / strongest) ** 2 : 0.75 + 4.25 * strength * strength}
                        strokeOpacity={on ? 0.95 : dimming ? 0.08 : 0.2 + 0.4 * (overlay ? Math.log1p(p.pics ?? 0) / strongest : strength)}
                      />
                    )}
                    {overlay && (p.msgs ?? 0) > 0 && (
                      <line
                        className="pn-net-edge pn-msg"
                        x1={a.x}
                        y1={a.y}
                        x2={b.x}
                        y2={b.y}
                        strokeWidth={0.75 + 3.25 * (Math.log1p(p.msgs ?? 0) / mostMsgs) ** 2}
                        strokeOpacity={on ? 0.95 : dimming ? 0.1 : 0.55 + 0.35 * (Math.log1p(p.msgs ?? 0) / mostMsgs)}
                      />
                    )}
                  </g>
                );
              })}
            {size.w > 0 &&
              people.map((p) => {
                const at = screen(p.id);
                return (
                  <g
                    key={p.id}
                    data-key={`p${p.id}`}
                    className={`pn-net-node${p.is_self ? " pn-self" : ""}${chosen === `p${p.id}` ? " pn-picked" : ""}`}
                    opacity={dimming && !lit.has(p.id) ? 0.2 : 1}
                    tabIndex={0}
                    role="button"
                    aria-label={`${p.name}, ${together} ${p.links}`}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        setPicked(`p${p.id}`);
                      }
                    }}
                  >
                    <circle cx={at.x} cy={at.y} r={Math.max(12, radius(p))} fill="transparent" />
                    <circle className="pn-net-dot" cx={at.x} cy={at.y} r={radius(p)} />
                  </g>
                );
              })}
            {names.map(({ p, x, y }) => (
              <text key={p.id} x={x} y={y} textAnchor="middle" className={lit.has(p.id) ? "pn-on" : undefined}>
                {p.name}
              </text>
            ))}
          </svg>
          {tip && over && (
            <div className="pn-tip" style={over.x > size.w / 2 ? { right: size.w - over.x + 12, top: over.y + 12 } : { left: over.x + 12, top: over.y + 12 }}>
              <strong>{tip[0]}</strong>
              <span>{tip[1]}</span>
            </div>
          )}
          {!shown.length && <p className={`pn-net-none ${Classes.TEXT_MUTED}`}>No connection passes this filter.</p>}
        </div>
        <aside className="pn-net-side">
          {person ? (
            <>
              <div className="pn-net-head">
                <strong>
                  <Link to={`/people/${person.id}`}>{person.name}</Link>
                </strong>
                <Button size="small" variant="minimal" icon="cross" aria-label="Clear selection" onClick={() => setPicked(null)} />
              </div>
              <p className={Classes.TEXT_MUTED}>{together[0].toUpperCase() + together.slice(1)} {person.links === 1 ? "1 person" : `${person.links} people`}</p>
              {theirs.map((p) => {
                const other = p.a.id === person.id ? p.b : p.a;
                return (
                  <button key={edgeKey(p)} className="pn-net-line" onClick={() => setPicked(`e${edgeKey(p)}`)} title="Show this pair">
                    <span>{other.name}</span>
                    <span className="pn-mono">{strength(p, kind)}</span>
                  </button>
                );
              })}
            </>
          ) : pair ? (
            <>
              <div className="pn-net-head">
                <span>
                  <Link to={`/people/${pair.a.id}`}>{pair.a.name}</Link> and <Link to={`/people/${pair.b.id}`}>{pair.b.name}</Link>
                </span>
                <Button size="small" variant="minimal" icon="cross" aria-label="Clear selection" onClick={() => setPicked(null)} />
              </div>
              <p className={Classes.TEXT_MUTED}>
                {strength(pair, kind)}{kind === "photos" ? " together" : ""}, {pair.first === pair.last ? pair.last : `${pair.first} to ${pair.last}`}
                {pair.shared ? ". Counted for each of several people with a shared name." : ""}
              </p>
              {pictures(pair)}
            </>
          ) : (
            <p className={Classes.TEXT_MUTED}>
              Select a person or a line. Drag to move, scroll or pinch to zoom. A bigger dot has more connections; a thicker line is a pair linked more often{kind === "messages" ? " (a name in one person's messages links the two; your own dot links to everyone named)" : kind === "both" ? " (photos and mentions added together)" : overlay ? " (grey: photos; dashed orange: messages; a pair with both shows both)" : ""}.
              {hasSelf && self ? " Your own dot is orange." : ""}
            </p>
          )}
        </aside>
      </div>
    </>
  );
}
