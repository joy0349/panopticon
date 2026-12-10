import { useLayoutEffect, useRef, useState } from "react";
import { day as date, usd } from "../format";

/* The charts of the Analytics page. Values arrive already in the units chosen in Settings. */

export interface Dated {
  date: string;
  value: number;
}

export const num = (v: number) => (Math.abs(v) >= 10000 ? `${+(v / 1000).toFixed(1)}K` : (+v.toFixed(Math.abs(v) >= 100 ? 0 : Math.abs(v) >= 1 ? 1 : 2)).toLocaleString());

/** A value with its unit, as a tooltip says it; money in full. */
const said = (v: number, unit: string) => (unit === "$" ? usd(v) : `${num(v)}${unit ? ` ${unit}` : ""}`);

function ticks(low: number, high: number, n = 3): number[] {
  const raw = (high - low || 1) / n;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw)!;
  const out = [Math.floor(low / step) * step];
  while (out[out.length - 1] < high - step * 1e-9) out.push(out[out.length - 1] + step);
  return out;
}

function quantile(sorted: number[], q: number) {
  const at = (sorted.length - 1) * q;
  const low = Math.floor(at);
  return sorted[low] + (sorted[Math.min(low + 1, sorted.length - 1)] - sorted[low]) * (at - low);
}

export const mean = (v: number[]) => v.reduce((a, b) => a + b, 0) / v.length;

const LEFT = 46;
const TOP = 8;
const BOTTOM = 20;
const RIGHT = 18;

interface Tip {
  x: number;
  head: string;
  sub: string;
}

/** A plot of a given height that follows its container's width and shows what is under the pointer. */
function Plot({ height, label, children }: { height: number; label: string; children: (width: number, say: (tip: Tip | null) => void) => React.ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [tip, setTip] = useState<Tip | null>(null);
  useLayoutEffect(() => {
    const el = box.current!;
    const watch = new ResizeObserver(() => setWidth(el.clientWidth));
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  return (
    <div className="pn-chart" style={{ height }} ref={box} onPointerLeave={() => setTip(null)}>
      {width > 0 && (
        <svg width={width} height={height} role="img" aria-label={label}>
          {children(width, setTip)}
        </svg>
      )}
      {tip && (
        <div className="pn-tip" aria-live="polite" style={tip.x > width / 2 ? { right: width - tip.x + 10 } : { left: tip.x + 10 }}>
          <strong>{tip.head}</strong>
          <span>{tip.sub}</span>
        </div>
      )}
    </div>
  );
}

function Axis({ marks, y, width }: { marks: number[]; y: (v: number) => number; width: number }) {
  return (
    <>
      {marks.map((m) => (
        <g key={m}>
          <line className="pn-grid" x1={LEFT} x2={width - RIGHT} y1={y(m)} y2={y(m)} />
          <text x={LEFT - 6} y={y(m) + 4} textAnchor="end">{num(m)}</text>
        </g>
      ))}
    </>
  );
}

/** A row's small line; gaps stay gaps, a lone value is a dot. */
export function Sparkline({ values }: { values: (number | null)[] }) {
  const got = values.filter((v): v is number => v !== null);
  if (got.length < 2) return null;
  const low = Math.min(...got);
  const span = Math.max(...got) - low || 1;
  let path = "";
  values.forEach((v, i) => {
    if (v === null) return;
    const at = `${((i / Math.max(values.length - 1, 1)) * 118 + 1).toFixed(1)},${(19 - ((v - low) / span) * 18).toFixed(1)}`;
    path += i === 0 || values[i - 1] === null ? `M${at}h0.1` : `L${at}`;
  });
  return (
    <svg className="pn-spark" width={120} height={20} aria-hidden="true">
      <path d={path} />
    </svg>
  );
}

/** How often each value occurred, as a share of days, with the comparison period outlined over it. */
export function Histogram({ now, before, unit }: { now: number[]; before: number[]; unit: string }) {
  const all = now.concat(before);
  const low = Math.min(...all);
  let high = Math.max(...all);
  // a few large payments would squeeze every other day into one bar: money ends near the 90th percentile, the rest share a last bar
  let over = false;
  if (unit === "$") {
    const marks = ticks(low, quantile([...all].sort((p, q) => p - q), 0.9), 4);
    const end = marks[marks.length - 1];
    if (end > low && end < high) [high, over] = [end, true];
  }
  const bins = Math.min(30, Math.max(8, Math.ceil(Math.sqrt(now.length))));
  const step = (high - low || 1) / bins;
  const slots = over ? bins + 1 : bins;
  const share = (values: number[]) => {
    const out: number[] = new Array(slots).fill(0);
    for (const v of values) out[over && v > high ? bins : Math.min(bins - 1, Math.floor((v - low) / step))] += 1 / values.length;
    return out;
  };
  const a = share(now);
  const b = before.length ? share(before) : null;
  const marks = ticks(0, Math.max(...a, ...(b ?? [0])) * 100);
  const top = marks[marks.length - 1] / 100;
  const middle = quantile([...now].sort((p, q) => p - q), 0.5);
  const average = mean(now);
  const H = 170;
  return (
    <>
      <Plot height={H} label="Histogram of daily values, percent of days">
        {(width, say) => {
          const inner = width - LEFT - RIGHT;
          const slot = inner / slots;
          const x = (v: number) => LEFT + (over && v > high ? bins + 0.5 : (v - low) / step) * slot;
          const y = (v: number) => TOP + (H - TOP - BOTTOM) * (1 - v / top);
          return (
            <>
              <Axis marks={marks} y={(m) => y(m / 100)} width={width} />
              {a.map((s, i) => (
                <g key={i} onPointerMove={() => say({ x: LEFT + slot * (i + 0.5), head: i === bins ? `over ${said(high, unit)}` : `${said(low + i * step, unit)} to ${said(low + (i + 1) * step, unit)}`, sub: `${Math.round(s * 100)}% of days${b ? ` · compared ${Math.round(b[i] * 100)}%` : ""}` })}>
                  <rect x={LEFT + slot * i} y={TOP} width={slot} height={H - TOP - BOTTOM} fill="transparent" />
                  {s > 0 && <rect className="pn-bar" x={LEFT + slot * i + 1} y={y(s)} width={Math.max(slot - 2, 1)} height={y(0) - y(s)} />}
                </g>
              ))}
              {b && <path className="pn-before" d={b.map((s, i) => `${i ? "L" : "M"}${LEFT + slot * i},${y(s)}H${LEFT + slot * (i + 1)}`).join("")} />}
              <line className="pn-mean" x1={x(average)} x2={x(average)} y1={TOP} y2={H - BOTTOM} />
              <line className="pn-median" x1={x(middle)} x2={x(middle)} y1={TOP} y2={H - BOTTOM} />
              {[0, 0.5, 1].map((f) => (
                <text key={f} x={LEFT + slot * bins * f} y={H - 5} textAnchor={f === 0 ? "start" : f === 1 && !over ? "end" : "middle"}>{unit === "$" ? "$" : ""}{num(low + step * bins * f)}</text>
              ))}
              {over && <text x={LEFT + inner} y={H - 5} textAnchor="end">more</text>}
            </>
          );
        }}
      </Plot>
      <p className="pn-key">
        <span><i className="pn-key-now" /> this period, share of days</span>
        {b && <span><i className="pn-key-before" /> compared period</span>}
        <span><i className="pn-key-mean" /> mean {said(average, unit === "$" ? unit : "")}</span>
        <span><i className="pn-key-median" /> median {said(middle, unit === "$" ? unit : "")}</span>
      </p>
    </>
  );
}

/** Median, middle half and 10th to 90th percentile per group. */
export function BoxPlot({ groups, unit, label }: { groups: { name: string; values: number[] }[]; unit: string; label: string }) {
  const boxes = groups.map((g) => {
    const s = [...g.values].sort((a, b) => a - b);
    return { name: g.name, n: s.length, q: s.length ? [0.1, 0.25, 0.5, 0.75, 0.9].map((q) => quantile(s, q)) : null };
  });
  const got = boxes.flatMap((b) => (b.q ? [b.q[0], b.q[4]] : []));
  if (!got.length) return null;
  const marks = ticks(Math.min(...got), Math.max(...got));
  const [low, high] = [marks[0], marks[marks.length - 1]];
  const H = 170;
  return (
    <Plot height={H} label={label}>
      {(width, say) => {
        const slot = (width - LEFT - RIGHT) / boxes.length;
        const y = (v: number) => TOP + (H - TOP - BOTTOM) * (1 - (v - low) / (high - low || 1));
        const w = Math.min(24, slot * 0.6);
        return (
          <>
            <Axis marks={marks} y={y} width={width} />
            {boxes.map((b, i) => {
              const cx = LEFT + slot * (i + 0.5);
              return (
                <g key={b.name} onPointerMove={() => b.q && say({ x: cx, head: `${b.name}: median ${said(b.q[2], unit)}`, sub: `middle half ${num(b.q[1])} to ${num(b.q[3])} · 10–90% ${num(b.q[0])} to ${num(b.q[4])} · ${b.n} days` })}>
                  <rect x={LEFT + slot * i} y={TOP} width={slot} height={H - TOP - BOTTOM} fill="transparent" />
                  {b.q && (
                    <>
                      <line className="pn-whisker" x1={cx} x2={cx} y1={y(b.q[4])} y2={y(b.q[0])} />
                      <rect className="pn-box" x={cx - w / 2} y={y(b.q[3])} width={w} height={Math.max(y(b.q[1]) - y(b.q[3]), 1)} rx={2} />
                      <line className="pn-boxmid" x1={cx - w / 2} x2={cx + w / 2} y1={y(b.q[2])} y2={y(b.q[2])} />
                    </>
                  )}
                  <text x={cx} y={H - 5} textAnchor="middle">{b.name}</text>
                </g>
              );
            })}
          </>
        );
      }}
    </Plot>
  );
}

const MS = 86_400_000;
const at = (d: string) => Date.parse(`${d}T00:00:00Z`) / MS;

/** The daily values, their 7- and 28-day means, and one standard deviation either side of the longer one. */
export function Rolling({ days, unit }: { days: Dated[]; unit: string }) {
  const first = at(days[0].date);
  const length = at(days[days.length - 1].date) - first + 1;
  const full: (number | null)[] = new Array(length).fill(null);
  for (const d of days) full[at(d.date) - first] = d.value;
  const roll = (size: number) =>
    full.map((_, i) => {
      const got = full.slice(Math.max(0, i - size + 1), i + 1).filter((v): v is number => v !== null);
      if (got.length < size / 2) return null;
      const m = mean(got);
      return { mean: m, sd: Math.sqrt(got.reduce((s, v) => s + (v - m) ** 2, 0) / Math.max(got.length - 1, 1)) };
    });
  const week = roll(7);
  const month = roll(28);
  const values = days.map((d) => d.value);
  const marks = ticks(Math.min(...values), Math.max(...values));
  const [low, high] = [marks[0], marks[marks.length - 1]];
  const H = 190;
  const iso = (i: number) => new Date((first + i) * MS).toISOString().slice(0, 10);
  return (
    <>
      <Plot height={H} label="Daily values with rolling means">
        {(width, say) => {
          const inner = width - LEFT - RIGHT;
          const x = (i: number) => LEFT + (inner * i) / Math.max(length - 1, 1);
          const y = (v: number) => TOP + (H - TOP - BOTTOM) * (1 - (Math.min(high, Math.max(low, v)) - low) / (high - low || 1));
          const line = (r: ReturnType<typeof roll>) => r.map((p, i) => (p ? `${i && r[i - 1] ? "L" : "M"}${x(i).toFixed(1)},${y(p.mean).toFixed(1)}` : "")).join("");
          const runs: number[][] = [];
          month.forEach((p, i) => {
            if (!p) return;
            if (!i || !month[i - 1]) runs.push([]);
            runs[runs.length - 1].push(i);
          });
          return (
            <>
              <Axis marks={marks} y={y} width={width} />
              {runs.map((run) => (
                <path key={run[0]} className="pn-band" d={`M${run.map((i) => `${x(i)},${y(month[i]!.mean + month[i]!.sd)}`).join("L")}L${[...run].reverse().map((i) => `${x(i)},${y(month[i]!.mean - month[i]!.sd)}`).join("L")}Z`} />
              ))}
              {length <= 400 && full.map((v, i) => v !== null && <circle key={i} className="pn-day" cx={x(i)} cy={y(v)} r={1.5} />)}
              <path className="pn-week" d={line(week)} />
              <path className="pn-line" d={line(month)} />
              <rect x={LEFT} y={TOP} width={inner} height={H - TOP - BOTTOM} fill="transparent"
                onPointerMove={(e) => {
                  const box = e.currentTarget.getBoundingClientRect();
                  const i = Math.min(length - 1, Math.max(0, Math.round(((e.clientX - box.left) / box.width) * (length - 1))));
                  say({ x: x(i), head: full[i] === null ? "no data" : said(full[i]!, unit), sub: `${date(iso(i))}${month[i] ? ` · 28-day mean ${num(month[i]!.mean)}` : ""}` });
                }} />
              <text x={LEFT} y={H - 5}>{date(iso(0), { year: true })}</text>
              <text x={width - RIGHT} y={H - 5} textAnchor="end">{date(iso(length - 1), { year: true })}</text>
            </>
          );
        }}
      </Plot>
      <p className="pn-key">
        {length <= 400 && <span><i className="pn-key-day" /> day</span>}
        <span><i className="pn-key-week" /> 7-day mean</span>
        <span><i className="pn-key-now" /> 28-day mean, shaded ±1 standard deviation</span>
      </p>
    </>
  );
}

/** One square per day, darker for more, a block of weeks per year (newest first). */
export function Calendar({ days, unit }: { days: Dated[]; unit: string }) {
  const [shown, setShown] = useState(3);
  const sorted = days.map((d) => d.value).sort((a, b) => a - b);
  const cuts = [0.2, 0.4, 0.6, 0.8].map((q) => quantile(sorted, q));
  const level = (v: number) => cuts.filter((c) => v > c).length;
  const years = new Map<string, Dated[]>();
  for (const d of days) {
    const y = d.date.slice(0, 4);
    if (!years.has(y)) years.set(y, []);
    years.get(y)!.push(d);
  }
  const order = [...years.keys()].sort().reverse();
  return (
    <>
      {order.slice(0, shown).map((year) => {
        const start = at(`${year}-01-01`);
        const lead = (new Date(start * MS).getUTCDay() + 6) % 7; // weeks begin on Monday
        return (
          <div key={year} className="pn-calendar">
            <span className="pn-meta">{year}</span>
              <svg viewBox={`0 0 ${54 * 12} ${7 * 12}`} role="img" aria-label={`Daily values in ${year}`}>
                {years.get(year)!.map((d) => {
                  const i = at(d.date) - start + lead;
                  return (
                    <rect key={d.date} className={`pn-cal pn-cal-${level(d.value)}`} x={Math.floor(i / 7) * 12} y={(i % 7) * 12} width={10} height={10} rx={2}>
                      <title>{`${date(d.date, { weekday: true })}: ${said(d.value, unit)}`}</title>
                    </rect>
                  );
                })}
              </svg>
          </div>
        );
      })}
      <p className="pn-key">
        <span>lower {[0, 1, 2, 3, 4].map((l) => <i key={l} className={`pn-cal-key pn-cal-${l}`} />)} higher (fifths of the days in the span)</span>
        {order.length > shown && <button type="button" className="pn-textbutton" onClick={() => setShown(order.length)}>Show all {order.length} years</button>}
      </p>
    </>
  );
}

/** One point per day: a across, b up, with a least-squares line. */
export function Scatter({ points, aLabel, bLabel }: { points: [string, number, number][]; aLabel: string; bLabel: string }) {
  const xs = points.map((p) => p[1]);
  const ys = points.map((p) => p[2]);
  const [x0, x1] = [Math.min(...xs), Math.max(...xs)];
  const xm = ticks(x0, x1, 4);
  const ym = ticks(Math.min(...ys), Math.max(...ys), 4);
  const mx = mean(xs);
  const my = mean(ys);
  const sxx = xs.reduce((s, v) => s + (v - mx) ** 2, 0);
  const k = sxx ? xs.reduce((s, v, i) => s + (v - mx) * (ys[i] - my), 0) / sxx : 0;
  const H = 280;
  return (
    <>
      <Plot height={H} label={`${bLabel} against ${aLabel}`}>
        {(width, say) => {
          const x = (v: number) => LEFT + ((width - LEFT - RIGHT) * (v - xm[0])) / (xm[xm.length - 1] - xm[0] || 1);
          const y = (v: number) => TOP + (H - TOP - BOTTOM) * (1 - (v - ym[0]) / (ym[ym.length - 1] - ym[0] || 1));
          return (
            <>
              <Axis marks={ym} y={y} width={width} />
              {xm.map((m) => <text key={m} x={x(m)} y={H - 5} textAnchor="middle">{num(m)}</text>)}
              {points.map((p) => (
                <circle key={p[0]} className="pn-point" cx={x(p[1])} cy={y(p[2])} r={3}
                  onPointerMove={() => say({ x: x(p[1]), head: `${num(p[1])} and ${num(p[2])}`, sub: date(p[0]) })} />
              ))}
              <line className="pn-fit" x1={x(x0)} y1={y(my + k * (x0 - mx))} x2={x(x1)} y2={y(my + k * (x1 - mx))} />
            </>
          );
        }}
      </Plot>
      <p className="pn-meta">Across: {aLabel}. Up: {bLabel}.</p>
    </>
  );
}

/** A signed effect between -1 and 1, drawn from the middle. */
export function Diverging({ value }: { value: number }) {
  const w = Math.min(1, Math.abs(value)) * 50;
  return (
    <span className="pn-diverge" aria-hidden="true">
      <i className={value >= 0 ? "pn-up" : "pn-down"} style={{ width: `${w}%`, left: `${value >= 0 ? 50 : 50 - w}%` }} />
    </span>
  );
}
