import { monthYear, shortDay } from "../format";
import { useLayoutEffect, useRef, useState } from "react";

export interface ChartPoint {
  date: string;
  value: number | null;
}

const H = 150;
const LEFT = 46;
const RIGHT = 8;
const TOP = 8;
const BOTTOM = 20;

/** Clean tick values covering [low, high]. */
function ticks(low: number, high: number): number[] {
  const raw = (high - low || 1) / 3;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw)!;
  const out = [Math.floor(low / step) * step];
  while (out[out.length - 1] < high - step * 1e-9) out.push(out[out.length - 1] + step);
  return out;
}

const compact = (v: number) => (Math.abs(v) >= 10000 ? `${+(v / 1000).toFixed(1)}K` : (+v.toFixed(2)).toLocaleString());

/** One series over time. Bars start at zero; a line is fitted to its own range and breaks at gaps. */
export default function TrendChart({ points, mark, label, describe, format = compact }: { points: ChartPoint[]; mark: "bar" | "line"; label: string; describe: (p: ChartPoint) => [string, string]; format?: (v: number) => string }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [at, setAt] = useState<number | null>(null);

  useLayoutEffect(() => {
    const el = box.current!;
    const watch = new ResizeObserver(() => setWidth(el.clientWidth));
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  const values = points.map((p) => p.value).filter((v): v is number => v !== null);
  let low = mark === "bar" ? 0 : Math.min(...values);
  let high = Math.max(...values);
  if (low === high) [low, high] = [low - 1, high + 1];
  const marks = ticks(low, high);
  [low, high] = [marks[0], marks[marks.length - 1]];

  const inner = Math.max(width - LEFT - RIGHT, 1);
  const slot = inner / Math.max(points.length, 1);
  const x = (i: number) => LEFT + slot * (i + 0.5);
  const y = (v: number) => TOP + (H - TOP - BOTTOM) * (1 - (v - low) / (high - low));
  const bar = Math.min(24, Math.max(1, slot - (slot > 4 ? 2 : 0.5)));

  // runs of consecutive values: a line never bridges a gap
  const runs: [number, number][][] = [];
  points.forEach((p, i) => {
    if (p.value === null) return;
    if (i === 0 || points[i - 1].value === null) runs.push([]);
    runs[runs.length - 1].push([x(i), y(p.value)]);
  });

  const column = (i: number, v: number) => {
    const top = y(v);
    const base = y(low);
    const r = Math.min(4, bar / 2, base - top);
    const l = x(i) - bar / 2;
    return `M${l},${base}V${top + r}q0,${-r} ${r},${-r}h${bar - 2 * r}q${r},0 ${r},${r}V${base}Z`;
  };

  const find = (clientX: number) => {
    const i = Math.floor((clientX - box.current!.getBoundingClientRect().left - LEFT) / slot);
    setAt(Math.min(points.length - 1, Math.max(0, i)));
  };
  const picked = at === null ? null : points[at];
  const [head, sub] = picked ? describe(picked) : ["", ""];
  const years = points.length > 1 && points[0].date.slice(0, 4) !== points[points.length - 1].date.slice(0, 4);
  const day = (s: string) => years ? monthYear(s, true) : shortDay(s);
  const labels = points.length > 1 ? [0, Math.floor((points.length - 1) / 2), points.length - 1] : [0];

  return (
    <div className="pn-chart" ref={box}>
      {width > 0 && (
        <svg
          width={width}
          height={H}
          role="img"
          aria-label={`${label}. Arrow keys read the values.`}
          tabIndex={0}
          onPointerMove={(e) => find(e.clientX)}
          onPointerLeave={() => setAt(null)}
          onBlur={() => setAt(null)}
          onKeyDown={(e) => {
            const step = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0;
            if (!step) return;
            e.preventDefault();
            setAt((i) => Math.min(points.length - 1, Math.max(0, (i ?? points.length) + step)));
          }}
        >
          {marks.map((m) => (
            <g key={m}>
              <line className="pn-grid" x1={LEFT} x2={width - RIGHT} y1={y(m)} y2={y(m)} />
              <text x={LEFT - 6} y={y(m) + 4} textAnchor="end">
                {format(m)}
              </text>
            </g>
          ))}
          {labels.map((i, n) => (
            <text key={i} x={x(i)} y={H - 5} textAnchor={labels.length === 1 || n === 1 ? "middle" : n === 0 ? "start" : "end"}>
              {day(points[i].date)}
            </text>
          ))}
          {at !== null && <line className="pn-cross" x1={x(at)} x2={x(at)} y1={TOP} y2={H - BOTTOM} />}
          {mark === "bar"
            ? points.map((p, i) => p.value !== null && p.value > low && <path key={p.date} className={`pn-bar${i === at ? " pn-on" : ""}`} d={column(i, p.value)} />)
            : runs.map((run) =>
                run.length > 1 ? <polyline key={run[0][0]} className="pn-line" points={run.map((q) => q.join(",")).join(" ")} /> : <circle key={run[0][0]} className="pn-dot" cx={run[0][0]} cy={run[0][1]} r={2.5} />,
              )}
          {mark === "line" && picked && picked.value !== null && <circle className="pn-dot pn-ring" cx={x(at!)} cy={y(picked.value)} r={4} />}
        </svg>
      )}
      {picked && (
        <div className="pn-tip" aria-live="polite" style={x(at!) > width / 2 ? { right: width - x(at!) + 10 } : { left: x(at!) + 10 }}>
          <strong>{head}</strong>
          <span>{sub}</span>
        </div>
      )}
    </div>
  );
}
