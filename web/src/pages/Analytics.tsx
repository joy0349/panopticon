import { Button, ButtonGroup, Callout, Checkbox, HTMLSelect, InputGroup, Popover, SegmentedControl, Switch, Tab, Tabs, Tag } from "@blueprintjs/core";
import { type CSSProperties, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { BoxPlot, Calendar, Diverging, Histogram, mean, num, Rolling, Scatter, Sparkline } from "../components/StatCharts";
import { Block, DataTable, Empty, Failed, Loading, PageHeader, Stat, Stats } from "../components/ui";
import { partsOf } from "../zone";
import { convert, day as date, plural, usd } from "../format";
import { useLoad } from "../useLoad";

interface Measure {
  key: string;
  label: string;
  unit: string;
  family: string;
  counted: boolean;
  first: string | null;
  last: string | null;
}

interface Versus {
  n: number;
  mean: number | null;
  diff: number | null;
  pct: number | null;
  p: number | null;
  delta: number | null;
}

interface Row extends Measure {
  n: number;
  span: number;
  mean?: number;
  median?: number;
  sd?: number;
  min?: number;
  max?: number;
  p10?: number;
  p25?: number;
  p75?: number;
  p90?: number;
  total?: number | null;
  skew?: number | null;
  slope: number | null;
  spark: (number | null)[];
  versus: Versus | null;
}

type Span = { from: string | null; to: string };
type Summary = Span & { compared: Span | null; measures: Row[] };
type SeriesView = Span & { compared: Span | null; series: (Measure & { values: [string, number][]; before: [string, number][] })[] };
interface Cell {
  a: string;
  b: string;
  r: number;
  n: number;
  p: number;
  q: number;
}
type Matrix = Span & { measures: Measure[]; cells: Cell[]; left_out: string[]; strongest: Cell[] };
type Pair = Span & { a: Measure; b: Measure; points: [string, number, number][]; r: number | null; p: number | null };
type Unusual = Span & {
  total: number;
  days: { day: string; key: string; label: string; unit: string; value: number; usual: number; score: number }[];
  several: { day: string; items: { label: string; high: boolean }[] }[];
};

const FEW = 14;
const RANGES: [string, string][] = [["30", "30 days"], ["90", "90 days"], ["365", "1 year"], ["1095", "3 years"], ["all", "All time"]];
const GROUPS: [string, string[]][] = [
  ["Movement", ["movement"]],
  ["Sleep and body", ["sleep", "energy", "heart", "oxygen", "temperature", "body"]],
  ["Messages, calls and mail", ["texts", "calls", "mail", "mail sent", "discord"]],
  ["Instagram", ["instagram", "reels", "instagram activity"]],
  ["GitHub", ["github"]],
  ["Hinge", ["hinge"]],
  ["Screen and media", ["screen", "browsing", "ai chats", "watching", "music", "photos"]],
  ["Money and tasks", ["spend", "tasks"]],
  ["Weather", ["weather"]],
];

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** A value of a measure in the unit chosen in Settings. */
const value = (v: number, unit: string) => convert(v, unit).value!;
/** A difference or a spread: scaled, never shifted (a standard deviation of 1 °C is 1.8 °F, not 33.8). */
const spread = (v: number, unit: string) => value(v, unit) - value(0, unit);
const unitOf = (unit: string) => convert(null, unit).unit;

/** Money is written in full, other values briefly. */
const written = (v: number, unit: string) => (unit === "$" ? usd(v) : num(v));
const show = (v: number | null | undefined, unit: string) => (v === null || v === undefined ? "—" : written(value(v, unit), unit));
const showSpread = (v: number | null | undefined, unit: string, signed = false) => (v === null || v === undefined ? "—" : `${signed && v > 0 ? "+" : ""}${written(spread(v, unit), unit)}`);
const percent = (v: number | null) => (v === null ? "—" : `${v > 0 ? "+" : ""}${Math.round(v * 100)}%`);
const strength = (p: number | null) => (p === null ? "too few days" : p < 0.01 ? "clear" : p < 0.05 ? "possible" : "no real change");
/** "7.1 h"; money already carries its sign. */
const withUnit = (text: string, unit: string) => (text === "—" || !unit || unit === "$" ? text : `${text} ${unit}`);
const title = (m: Measure) => `${cap(m.label)}${unitOf(m.unit) ? ` (${unitOf(m.unit)})` : ""}`;

function useChoices() {
  const [params, setParams] = useSearchParams();
  const set = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) v === null || v === "" ? next.delete(k) : next.set(k, v);
    setParams(next, { replace: true });
  };
  const range = RANGES.some(([r]) => r === params.get("range")) ? params.get("range")! : "365";
  const compare = ["prev", "year", "none"].includes(params.get("compare") ?? "") ? params.get("compare")! : "prev";
  const off = new Set((params.get("off") ?? "").split(",").filter(Boolean));
  return { params, set, range, compare, off, thin: params.get("thin") !== "hide", tab: params.get("tab") ?? "summary" };
}

type Choices = ReturnType<typeof useChoices>;

function MeasurePicker({ all, choices }: { all: Measure[]; choices: Choices }) {
  const { off, set } = choices;
  const toggle = (keys: string[], on: boolean) => {
    const next = new Set(off);
    keys.forEach((k) => (on ? next.delete(k) : next.add(k)));
    set({ off: [...next].join(",") });
  };
  return (
    <Popover placement="bottom-end" content={
      <div className="pn-picker">
        {GROUPS.map(([name, families]) => {
          const mine = all.filter((m) => families.includes(m.family));
          if (!mine.length) return null;
          const on = mine.filter((m) => !off.has(m.key)).length;
          return (
            <div key={name}>
              <Checkbox className="pn-picker-group" checked={on === mine.length} indeterminate={on > 0 && on < mine.length} onChange={() => toggle(mine.map((m) => m.key), on < mine.length)} label={name} />
              {mine.map((m) => <Checkbox key={m.key} checked={!off.has(m.key)} onChange={(e) => toggle([m.key], e.currentTarget.checked)} label={cap(m.label)} />)}
            </div>
          );
        })}
      </div>
    }>
      <Button icon="filter-list" endIcon="caret-down" text={off.size ? `Measures (${all.filter((m) => !off.has(m.key)).length} of ${all.length})` : "Measures"} />
    </Popover>
  );
}

function download(name: string, rows: (string | number | null | undefined)[][]) {
  const text = rows.map((r) => r.map((c) => (typeof c === "string" && /[",\n]/.test(c) ? `"${c.replaceAll('"', '""')}"` : (c ?? ""))).join(",")).join("\n");
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

function SummaryTab({ data, rows, choices }: { data: Summary; rows: Row[]; choices: Choices }) {
  const csv = () =>
    download(`analytics-${data.from ?? "start"}-${data.to}.csv`, [
      ["measure", "unit", "kind", "days", "days in span", "mean", "median", "std dev", "min", "p10", "p25", "p75", "p90", "max", "total", "trend per 30 days", "compared mean", "difference", "p"],
      ...rows.map((r) => {
        const v = (x?: number | null) => (r.n < FEW || x === null || x === undefined ? null : +value(x, r.unit).toFixed(3));
        const s = (x?: number | null) => (r.n < FEW || x === null || x === undefined ? null : +spread(x, r.unit).toFixed(3));
        return [r.label, unitOf(r.unit), r.counted ? "counted" : "measured", r.n, r.span, v(r.mean), v(r.median), s(r.sd), v(r.min), v(r.p10), v(r.p25), v(r.p75), v(r.p90), v(r.max), s(r.total), s(r.slope), v(r.versus?.mean), s(r.versus?.diff), r.versus?.p ?? null];
      }),
    ]);
  const compared = data.compared;
  return (
    <>
      <p className="pn-meta">
        <strong>Counted</strong> measures are 0 on a day without records; <strong>measured</strong> ones leave that day out.
        {compared && ` Change is the daily mean against ${date(compared.from, { year: true })} to ${date(compared.to, { year: true })}.`}
        {" "}<Button variant="minimal" size="small" icon="download" text="CSV" onClick={csv} />
      </p>
      <DataTable interactive className="pn-statstable">
        <thead>
          <tr>
            <th>Measure</th><th>Over time</th><th className="pn-num" title="Days with a value / days in the span">Days</th>
            {["Mean", "Median", "Std dev", "Min", "P10", "P25", "P75", "P90", "Max", "Total"].map((h) => <th key={h} className="pn-num">{h}</th>)}
            <th className="pn-num" title="Straight-line change per 30 days, from 30 days of data">Trend / 30 d</th>
            {compared && <th className="pn-num">Change</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key} className={r.n < FEW ? "pn-thin" : undefined}>
              <td className="pn-measure">
                <Button variant="minimal" size="small" text={title(r)} onClick={() => choices.set({ tab: "distributions", a: r.key, b: null })} />
                <span className="pn-meta">{r.counted ? "counted" : "measured"}{data.from && r.first && r.first > data.from ? ` · since ${date(r.first, { year: true })}` : ""}</span>
              </td>
              <td><Sparkline values={r.spark} /></td>
              <td className="pn-num">{r.n.toLocaleString()} <span className="pn-meta">/ {r.span.toLocaleString()}</span></td>
              {r.n < FEW ? (
                <td colSpan={compared ? 12 : 11} className="pn-meta">{plural(r.n, "day")}, too few to summarise</td>
              ) : (
                <>
                  <td className="pn-num">{show(r.mean, r.unit)}</td>
                  <td className="pn-num">{show(r.median, r.unit)}</td>
                  <td className="pn-num">{showSpread(r.sd, r.unit)}</td>
                  {[r.min, r.p10, r.p25, r.p75, r.p90, r.max].map((v, i) => <td key={i} className="pn-num">{show(v, r.unit)}</td>)}
                  <td className="pn-num">{showSpread(r.total, r.unit)}</td>
                  <td className="pn-num">{showSpread(r.slope, r.unit, true)}</td>
                  {compared && (
                    <td className="pn-num">
                      {!r.versus || r.versus.diff === null ? (
                        <span className="pn-meta" title={`${plural(r.versus?.n ?? 0, "day")} to compare with`}>—</span>
                      ) : (
                        <span title={`${showSpread(r.versus.diff, r.unit, true)} a day (${show(r.versus.mean, r.unit)} before)`}>
                          {percent(r.versus.pct)} <span className="pn-meta">{strength(r.versus.p)}</span>
                        </span>
                      )}
                    </td>
                  )}
                </>
              )}
            </tr>
          ))}
        </tbody>
      </DataTable>
    </>
  );
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const weekday = (d: string) => (new Date(`${d}T00:00:00Z`).getUTCDay() + 6) % 7;
const shape = (skew: number) => (skew > 1 ? "long tail of high days" : skew > 0.5 ? "leans high" : skew < -1 ? "long tail of low days" : skew < -0.5 ? "leans low" : "fairly even");

function Distribution({ s, row }: { s: SeriesView["series"][number]; row?: Row }) {
  const conv = (list: [string, number][]) => list.map(([d, v]) => ({ date: d, value: value(v, s.unit) }));
  const days = conv(s.values);
  const before = conv(s.before);
  const unit = unitOf(s.unit);
  if (days.length < FEW) return <Block title={title(s)}><Empty>{plural(days.length, "day")} in this span, too few to chart.</Empty></Block>;
  const by = (names: string[], index: (d: string) => number) => names.map((name, i) => ({ name, values: days.filter((d) => index(d.date) === i).map((d) => d.value) }));
  return (
    <div>
      <Block title={title(s)} meta={`${days.length.toLocaleString()} days`}>
        <Stats>
          <Stat label="Mean" value={withUnit(written(mean(days.map((d) => d.value)), unit), unit)} />
          {row && <Stat label="Median" value={withUnit(show(row.median, s.unit), unit)} />}
          {row && <Stat label="Std dev" value={withUnit(showSpread(row.sd, s.unit), unit)} />}
          {row?.skew != null && <Stat label="Shape" value={shape(row.skew)} note={`skew ${row.skew.toFixed(2)}`} />}
        </Stats>
        <Histogram now={days.map((d) => d.value)} before={before.length >= FEW ? before.map((d) => d.value) : []} unit={unit} />
      </Block>
      <Block title="Over time"><Rolling days={days} unit={unit} /></Block>
      <Block title="By weekday"><BoxPlot groups={by(WEEKDAYS, weekday)} unit={unit} label="By weekday" /></Block>
      <Block title="By month of year" meta="all years of the span together"><BoxPlot groups={by(MONTHS, (d) => +d.slice(5, 7) - 1)} unit={unit} label="By month" /></Block>
      <Block title="Calendar"><Calendar days={days} unit={unit} /></Block>
    </div>
  );
}

function DistributionsTab({ rows, choices }: { rows: Row[]; choices: Choices }) {
  const { params, set, range, compare } = choices;
  const enough = rows.filter((r) => r.n >= FEW);
  const a = rows.some((r) => r.key === params.get("a")) ? params.get("a")! : (enough.find((r) => r.key === "steps") ?? enough[0])?.key;
  const b = rows.some((r) => r.key === params.get("b")) && params.get("b") !== a ? params.get("b")! : "";
  const { data, error, reload } = useLoad<SeriesView>(a ? `/api/stats/series?metrics=${a}${b ? `,${b}` : ""}&range=${range}&compare=${compare}` : null);
  if (!a) return <Empty>No measure has enough days in this span.</Empty>;
  const options = rows.map((r) => ({ value: r.key, label: `${cap(r.label)}${r.n < FEW ? " (too few days)" : ""}` }));
  return (
    <>
      <div className="pn-filters">
        <HTMLSelect aria-label="Measure" value={a} options={options} onChange={(e) => set({ a: e.currentTarget.value })} />
        <HTMLSelect aria-label="Second measure" value={b} options={[{ value: "", label: "No second measure" }, ...options.filter((o) => o.value !== a)]} onChange={(e) => set({ b: e.currentTarget.value })} />
      </div>
      {error && !data ? <Failed error={error} retry={reload} inline /> : !data ? <Loading /> : (
        <div className={data.series.length > 1 ? "pn-charts" : undefined}>
          {data.series.map((s) => <Distribution key={s.key} s={s} row={rows.find((r) => r.key === s.key)} />)}
        </div>
      )}
    </>
  );
}

/** The side of a matrix square, in pixels, at which `n` measures fit the width of the page. Never
 * under 16 px, where the numbers and names stop being readable: the matrix scrolls instead. */
function useCell(n: number): [(el: HTMLDivElement | null) => void, number] {
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const [cell, setCell] = useState(22);
  useEffect(() => {
    if (!box || !n) return undefined;
    const labels = 150; // the names beside the squares
    const watch = new ResizeObserver(() => setCell(Math.max(16, Math.min(22, Math.floor((box.clientWidth - labels) / n) - 2))));
    watch.observe(box);
    return () => watch.disconnect();
  }, [box, n]);
  return [setBox, cell];
}

function CorrelationsTab({ choices }: { choices: Choices }) {
  const { params, set, range, off } = choices;
  const mode = params.get("mode") === "raw" ? "raw" : "detrended";
  const lag = ["1", "2"].includes(params.get("lag") ?? "") ? params.get("lag")! : "0";
  const a = params.get("a");
  const b = params.get("b");
  const { data, error, reload, loading } = useLoad<Matrix>(`/api/stats/correlations?range=${range}&mode=${mode}&lag=${lag}`);
  const picked = a && b && a !== b ? `/api/stats/pair?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}&range=${range}&mode=${mode}&lag=${lag}` : null;
  const pair = useLoad<Pair>(picked);
  const full = params.get("size") === "full";
  const [fitBox, fitted] = useCell(data ? data.measures.filter((m) => !off.has(m.key)).length : 0);
  const cell = full ? 22 : fitted;

  const controls = (
    <div className="pn-filters">
      <SegmentedControl size="small" value={mode} onValueChange={(v) => set({ mode: v === "raw" ? "raw" : null })} options={[{ value: "detrended", label: "Detrended" }, { value: "raw", label: "Raw" }]} />
      <SegmentedControl size="small" value={lag} onValueChange={(v) => set({ lag: v === "0" ? null : v })} options={[{ value: "0", label: "Same day" }, { value: "1", label: "Next day" }, { value: "2", label: "Two days later" }]} />
      <SegmentedControl size="small" value={full ? "full" : "fit"} onValueChange={(v) => set({ size: v === "full" ? "full" : null })} options={[{ value: "fit", label: "Fit width" }, { value: "full", label: "Full size" }]} />
      <span className="pn-meta">
        {mode === "detrended" ? "Each day against its own weeks and weekday, so shared growth and the weekly rhythm drop out." : "Values as recorded: shared growth and the weekly rhythm are included."}
        {lag !== "0" && ` Rows are the earlier day, columns ${lag === "1" ? "the next day" : "two days later"}.`}
      </span>
    </div>
  );
  if (error && !data) return <>{controls}<Failed error={error} retry={reload} inline /></>;
  if (!data) return <>{controls}<Loading label="Comparing every pair…" /></>;

  const shown = data.measures.filter((m) => !off.has(m.key));
  const cells = new Map<string, Cell>();
  for (const c of data.cells) {
    cells.set(`${c.a} ${c.b}`, c);
    if (lag === "0") cells.set(`${c.b} ${c.a}`, c);
  }
  const name = new Map(data.measures.map((m) => [m.key, cap(m.label)]));
  const strongest = data.strongest.filter((c) => !off.has(c.a) && !off.has(c.b));
  return (
    <div className={loading ? "pn-loading" : undefined}>
      {controls}
      {shown.length < 2 ? <Empty>No two measures share 60 days in this span. Choose a longer one.</Empty> : (
        <>
          <div className="pn-matrixbox" ref={fitBox}>
            <table className={`pn-matrix${full ? "" : " pn-fit"}`} style={{ "--pn-cell": `${cell}px` } as CSSProperties}>
              <thead>
                <tr><td />{shown.map((m) => <th key={m.key} scope="col" title={cap(m.label)}><span>{cap(m.label)}</span></th>)}</tr>
              </thead>
              <tbody>
                {shown.map((row) => (
                  <tr key={row.key}>
                    <th scope="row" title={cap(row.label)}><span>{cap(row.label)}</span></th>
                    {shown.map((col) => {
                      const c = cells.get(`${row.key} ${col.key}`);
                      if (!c) return <td key={col.key} className={row.key === col.key ? "pn-self" : undefined} />;
                      const sure = c.q <= 0.01;
                      const on = (a === row.key && b === col.key) || (lag === "0" && a === col.key && b === row.key);
                      const words = `${name.get(row.key)} and ${name.get(col.key)}: r ${c.r.toFixed(2)} over ${c.n} days, ${sure ? "holds up across all pairs" : "could be chance"}`;
                      return (
                        <td key={col.key} className={on ? "pn-on" : undefined}>
                          <button type="button" title={words} aria-label={words} onClick={() => set({ a: row.key, b: col.key })}
                            style={{ background: `color-mix(in srgb, var(${c.r >= 0 ? "--pn-pos" : "--pn-neg"}) ${Math.round(Math.min(1, Math.abs(c.r) / 0.7) * 90)}%, var(--pn-surface-2))` }}>
                            {sure && Math.abs(c.r) >= 0.2 ? c.r.toFixed(1).replace("0.", ".") : ""}
                          </button>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="pn-key">
            <span><i className="pn-key-pos" /> move together</span>
            <span><i className="pn-key-neg" /> move opposite ways</span>
            <span>A number marks a pair that holds up after allowing for the number of pairs tested. No square: fewer than 60 shared days.</span>
          </p>
        </>
      )}
      {picked && (
        <Block title={`${name.get(a!) ?? a} and ${name.get(b!) ?? b}`} extra={<Button variant="minimal" size="small" icon="cross" aria-label="Close" onClick={() => set({ a: null, b: null })} />}>
          {pair.error && !pair.data ? <Failed error={pair.error} retry={pair.reload} inline /> : !pair.data ? <Loading /> : pair.data.r === null ? <Empty>{plural(pair.data.points.length, "shared day")}, fewer than 60.</Empty> : (
            <>
              <p className="pn-figure">
                <strong>r {pair.data.r >= 0 ? "+" : ""}{pair.data.r.toFixed(2)}</strong>
                <span className="pn-muted">rank correlation over {pair.data.points.length.toLocaleString()} days · p {pair.data.p! < 0.001 ? "< 0.001" : pair.data.p!.toFixed(3)} for this pair alone · an association, not a cause</span>
              </p>
              <Scatter
                points={pair.data.points.map(([d, x, y]) => [d, (mode === "raw" ? value : spread)(x, pair.data!.a.unit), (mode === "raw" ? value : spread)(y, pair.data!.b.unit)])}
                aLabel={`${title(pair.data.a)}${mode === "raw" ? "" : ", above or below usual"}`}
                bLabel={`${title(pair.data.b)}${mode === "raw" ? "" : ", above or below usual"}${lag === "0" ? "" : lag === "1" ? ", next day" : ", two days later"}`} />
            </>
          )}
        </Block>
      )}
      <Block title="Strongest links" meta="different kinds of measure only">
        {!strongest.length ? <Empty>No link of 0.2 or more holds up in this span.</Empty> : (
          <DataTable interactive>
            <thead><tr><th>{lag === "0" ? "Pair" : "Earlier day, later day"}</th><th className="pn-num">r</th><th className="pn-num">Days</th></tr></thead>
            <tbody>
              {strongest.map((c) => (
                <tr key={`${c.a} ${c.b}`}>
                  <td><Button variant="minimal" size="small" text={`${name.get(c.a)} · ${name.get(c.b)}`} onClick={() => set({ a: c.a, b: c.b })} /></td>
                  <td className="pn-num">{c.r >= 0 ? "+" : ""}{c.r.toFixed(2)}</td>
                  <td className="pn-num">{c.n.toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        )}
      </Block>
      {data.left_out.length > 0 && <p className="pn-meta">Fewer than 60 days in this span, so not compared: {data.left_out.join(", ")}.</p>}
    </div>
  );
}

/* Calendar days are UTC dates here so that arithmetic is exact; "today" is read in the chosen time zone. */
const iso = (d: Date) => d.toISOString().slice(0, 10);
const addDays = (d: Date, n: number) => new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() + n));
const utc = (y: number, m: number, d: number) => new Date(Date.UTC(y, m, d));

const yesterday = () => {
  const t = partsOf(Date.now());
  return addDays(utc(t.y, t.m - 1, t.d), -1);
};

/** [first, last] of period A, then of B. Whole days up to yesterday. */
function presets(): [string, string, string[]][] {
  const y = yesterday();
  const span = (...d: Date[]) => d.map(iso);
  const monthStart = utc(y.getUTCFullYear(), y.getUTCMonth(), 1);
  return [
    ["90d", "Last 90 days vs the 90 before", span(addDays(y, -89), y, addDays(y, -179), addDays(y, -90))],
    ["month", "This month vs last month", span(monthStart, y, utc(y.getUTCFullYear(), y.getUTCMonth() - 1, 1), addDays(monthStart, -1))],
    ["year", "This year vs the same days last year", span(utc(y.getUTCFullYear(), 0, 1), y, utc(y.getUTCFullYear() - 1, 0, 1), utc(y.getUTCFullYear() - 1, y.getUTCMonth(), y.getUTCDate()))],
  ];
}

function CompareTab({ choices }: { choices: Choices }) {
  const { params, set, off, thin } = choices;
  const defaults = presets()[0][2];
  const dates = ["a1", "a2", "b1", "b2"].map((k, i) => params.get(k) ?? defaults[i]);
  const valid = dates.every((d) => /^20\d{2}-\d{2}-\d{2}$/.test(d)) && dates[0] <= dates[1] && dates[2] <= dates[3];
  const [a1, a2, b1, b2] = dates;
  const { data, error, reload, loading } = useLoad<Summary>(valid ? `/api/stats/summary?compare=custom&first=${a1}&last=${a2}&b_first=${b1}&b_last=${b2}` : null);
  const pick = ([a, b, c, d]: string[]) => set({ a1: a, a2: b, b1: c, b2: d });
  const field = (label: string, index: number) => (
    <InputGroup type="date" aria-label={label} value={dates[index]} min="2000-01-01" max={iso(yesterday())}
      onChange={(e) => pick(dates.map((d, i) => (i === index ? e.currentTarget.value || d : d)))} />
  );
  const rows = (data?.measures ?? []).filter((r) => !off.has(r.key) && (thin || r.versus?.diff != null));
  const size = (r: Row) => (r.versus?.delta == null ? -1 : Math.abs(r.versus.delta)); // too few days go last
  const ranked = [...rows].sort((p, q) => size(q) - size(p));
  return (
    <>
      <div className="pn-filters">
        {presets().map(([id, label, d]) => <Button key={id} size="small" active={d.join() === dates.join()} text={label} onClick={() => pick(d)} />)}
      </div>
      <div className="pn-filters pn-periods">
        <strong>A</strong>{field("Period A from", 0)}<span>to</span>{field("Period A to", 1)}
        <strong>B</strong>{field("Period B from", 2)}<span>to</span>{field("Period B to", 3)}
      </div>
      {!valid ? <Empty>Each period needs a start on or before its end.</Empty> : error ? <Failed error={error} retry={reload} inline /> : !data ? <Loading /> : (
        <div className={loading ? "pn-loading" : undefined}>
          <p className="pn-meta">Daily means. The effect runs from −1 (A lower on every day) to +1 (higher on every day); biggest first. Neighbouring days are not independent, so read "clear" as a guide.</p>
          <DataTable>
            <thead>
              <tr><th>Measure</th><th className="pn-num">A</th><th className="pn-num">B</th><th className="pn-num">A − B</th><th className="pn-num">%</th><th>Effect</th><th className="pn-num" /><th>Evidence</th></tr>
            </thead>
            <tbody>
              {ranked.map((r) => {
                const v = r.versus!;
                const ok = v.diff !== null;
                return (
                  <tr key={r.key} className={ok ? undefined : "pn-thin"}>
                    <td>{title(r)}</td>
                    <td className="pn-num" title={plural(r.n, "day")}>{show(r.mean, r.unit)}</td>
                    <td className="pn-num" title={plural(v.n, "day")}>{show(v.mean, r.unit)}</td>
                    <td className="pn-num">{showSpread(v.diff, r.unit, true)}</td>
                    <td className="pn-num">{percent(v.pct)}</td>
                    <td>{ok && <Diverging value={v.delta!} />}</td>
                    <td className="pn-num">{ok ? `${v.delta! > 0 ? "+" : ""}${v.delta!.toFixed(2)}` : ""}</td>
                    <td className="pn-meta">{ok ? strength(v.p) : `${r.n} and ${v.n} days, too few`}</td>
                  </tr>
                );
              })}
            </tbody>
          </DataTable>
        </div>
      )}
    </>
  );
}

function UnusualTab({ choices }: { choices: Choices }) {
  const { range, off } = choices;
  const { data, error, reload } = useLoad<Unusual>(`/api/stats/unusual?range=${range}`);
  if (error && !data) return <Failed error={error} retry={reload} inline />;
  if (!data) return <Loading label="Checking every day…" />;
  const rows = data.days.filter((d) => !off.has(d.key));
  return (
    <>
      {data.several.length > 0 && (
        <Block title="Days that stood out several ways" meta="three or more kinds of measure at once">
          <DataTable>
            <tbody>
              {data.several.map((s) => (
                <tr key={s.day}>
                  <td><Link to={`/timeline?date=${s.day}`}>{date(s.day, { year: true, weekday: true })}</Link></td>
                  <td>{s.items.map((i) => <Tag key={i.label} minimal className="pn-tag">{i.high ? "↑" : "↓"} {i.label}</Tag>)}</td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        </Block>
      )}
      <Block title="Unusual days" meta={data.total > data.days.length ? `newest ${data.days.length} of ${data.total.toLocaleString()} readings` : plural(data.total, "reading")}>
        {!rows.length ? <Empty>Nothing stood out in this span.</Empty> : (
          <DataTable>
            <thead><tr><th>Day</th><th>Measure</th><th className="pn-num">Value</th><th className="pn-num">Usual</th><th className="pn-num" title="Distance from usual in typical spreads">Score</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={`${r.day} ${r.key}`}>
                  <td><Link to={`/timeline?date=${r.day}`}>{date(r.day, { year: true, weekday: true })}</Link></td>
                  <td>{r.value > r.usual ? "↑" : "↓"} {cap(r.label)}</td>
                  <td className="pn-num">{withUnit(show(r.value, r.unit), unitOf(r.unit))}</td>
                  <td className="pn-num pn-muted">{show(r.usual, r.unit)}</td>
                  <td className="pn-num">{r.score.toFixed(1)}</td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        )}
        <p className="pn-meta">Usual is the median of the 90 days before. The same rule as the insights on the Overview; weather is left out.</p>
      </Block>
    </>
  );
}

export default function AnalyticsPage() {
  const choices = useChoices();
  const { set, range, compare, off, thin, tab } = choices;
  const { data, error, reload, loading } = useLoad<Summary>(`/api/stats/summary?range=${range}&compare=${compare}`);

  if (error && !data) return <Failed error={error} title="Analytics unavailable" retry={reload} />;
  if (!data) return <Loading />;
  const rows = data.measures.filter((r) => !off.has(r.key) && (thin || r.n >= FEW));
  const own = tab === "compare";
  return (
    <>
      <PageHeader title="Analytics" meta={own ? "Two periods of your choosing." : `Whole days${data.from ? ` from ${date(data.from, { year: true })}` : ""} to ${date(data.to, { year: true })}.`}>
        {!own && (
          <ButtonGroup>
            {RANGES.map(([v, label]) => <Button key={v} active={range === v} text={label} onClick={() => set({ range: v })} />)}
          </ButtonGroup>
        )}
        {(tab === "summary" || tab === "distributions") && (
          <HTMLSelect aria-label="Compare with" value={compare} onChange={(e) => set({ compare: e.currentTarget.value })}
            options={[{ value: "prev", label: "vs previous period" }, { value: "year", label: "vs a year earlier" }, { value: "none", label: "no comparison" }]} />
        )}
        <MeasurePicker all={data.measures} choices={choices} />
        <Switch className="pn-thinswitch" checked={!thin} label="Hide thin" onChange={(e) => set({ thin: e.currentTarget.checked ? "hide" : null })} />
      </PageHeader>
      {data.measures.length === 0 && <Callout>No daily measures yet. They appear after the hourly analysis.</Callout>}
      <Tabs id="analytics" renderActiveTabPanelOnly selectedTabId={tab} onChange={(t) => set({ tab: String(t), a: null, b: null })}>
        <Tab id="summary" title="Summary" panel={<div className={loading ? "pn-loading" : undefined}><SummaryTab data={data} rows={rows} choices={choices} /></div>} />
        <Tab id="distributions" title="Distributions" panel={<DistributionsTab rows={rows} choices={choices} />} />
        <Tab id="correlations" title="Correlations" panel={<CorrelationsTab choices={choices} />} />
        <Tab id="compare" title="Compare periods" panel={<CompareTab choices={choices} />} />
        <Tab id="unusual" title="Unusual days" panel={<UnusualTab choices={choices} />} />
      </Tabs>
    </>
  );
}
