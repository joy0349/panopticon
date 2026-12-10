import { Button, ButtonGroup, Callout, Intent } from "@blueprintjs/core";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { isoDay, type HealthMeasure, type HealthView } from "../api";
import TrendChart, { type ChartPoint } from "../components/TrendChart";
import { Block, DataTable, Empty, Failed, Loading, PageHeader } from "../components/ui";
import { amount, clock, convert, dateTime, day as date, distance, minutes as hours, monthYear, plural, versus } from "../format";
import { useLoad } from "../useLoad";

const RANGES: [string, string][] = [
  ["30", "30 days"],
  ["90", "90 days"],
  ["365", "1 year"],
  ["all", "All time"],
];
const STAGES: [keyof HealthView["nights"][number]["stages"], string][] = [
  ["deep", "Deep"],
  ["light", "Light"],
  ["rem", "REM"],
  ["awake", "Awake"],
];

/** the measure with its figures moved to the distance, weight or temperature unit chosen in Settings */
function inChosenUnit(m: HealthMeasure): HealthMeasure {
  const { unit } = convert(null, m.unit);
  if (unit === m.unit) return m;
  const to = (v: number | null) => convert(v, m.unit).value;
  return { ...m, unit, average: to(m.average), before: to(m.before), points: m.points.map((p) => ({ ...p, value: to(p.value) })), latest: m.latest && { ...m.latest, value: to(m.latest.value)! } };
}

const bucketName = (s: string, size: string) => (size === "month" ? monthYear(s) : size === "week" ? `week of ${date(s)}` : date(s));

function Measure({ m: raw, size, table }: { m: HealthMeasure; size: string; table: boolean }) {
  const m = inChosenUnit(raw);
  const change = versus(m.average, m.before);
  const describe = (p: ChartPoint): [string, string] => [p.value === null ? "no data" : amount(p.value, m.unit), `${bucketName(p.date, size)}${size === "day" || p.value === null ? "" : " · daily average"}`];
  return (
    <Block title={m.title}>
      {m.average === null ? (
        <p className="pn-muted">No data in this range{m.last_seen ? `; last recorded ${date(m.last_seen)}` : ""}.</p>
      ) : (
        <>
          <p className="pn-figure">
            <strong>{amount(m.average, m.unit)}</strong>
            <span className="pn-muted">average</span>
            {change !== null && Math.abs(change.change) >= 0.01 && <span className="pn-meta">{change.text.replace("vs usual", "on the period before")}</span>}
          </p>
          {table ? (
            <div className="pn-scroll">
              <DataTable>
                <tbody>
                  {[...m.points]
                    .reverse()
                    .filter((p) => p.value !== null)
                    .map((p) => (
                      <tr key={p.date}>
                        <td>{bucketName(p.date, size)}</td>
                        <td className="pn-num">{amount(p.value!, m.unit)}</td>
                      </tr>
                    ))}
                </tbody>
              </DataTable>
            </div>
          ) : (
            <TrendChart points={m.points} mark={m.mark} label={m.title} describe={describe} />
          )}
          {m.latest && (
            <p className="pn-meta">
              Latest: {amount(m.latest.value, m.unit)} on <Link to={`/timeline?date=${m.latest.date}`}>{date(m.latest.date)}</Link>
              {size !== "day" && ` · points are daily averages per ${size}`}
            </p>
          )}
        </>
      )}
    </Block>
  );
}

function Nights({ nights }: { nights: HealthView["nights"] }) {
  const total = (n: HealthView["nights"][number]) => STAGES.reduce((sum, [k]) => sum + n.stages[k], 0);
  const longest = Math.max(1, ...nights.map(total));
  return (
    <Block title="Sleep stages" meta={`latest ${nights.length} nights, stage columns in minutes`} className="pn-wide">
      <p className="pn-legend">
        {STAGES.map(([key, label]) => (
          <span key={key}>
            <i className={`pn-stage-${key}`} /> {label}
          </span>
        ))}
      </p>
      <DataTable>
        <thead>
          <tr>
            <th>Woke</th>
            <th>Main sleep</th>
            <th className="pn-body">Stages</th>
            <th>Asleep</th>
            {STAGES.map(([key, label]) => (
              <th key={key} className="pn-num">{label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {nights.map((n) => (
            <tr key={n.date}>
              <td className="pn-when">
                <Link to={`/timeline?date=${n.date}`}>{date(n.date, { year: false })}</Link>
              </td>
              <td className="pn-when">
                {clock(n.start)} – {clock(n.end)}
                {n.naps > 0 && <span className="pn-meta"> · +{plural(n.naps, "more sleep", "more sleeps")}</span>}
              </td>
              <td className="pn-body">
                <div className="pn-stack" style={{ width: `${(total(n) / longest) * 100}%` }} role="img" aria-label={STAGES.map(([k, l]) => `${l} ${hours(n.stages[k])}`).join(", ")}>
                  {STAGES.filter(([k]) => n.stages[k] > 0).map(([key, label]) => (
                    <i key={key} className={`pn-stage-${key}`} style={{ flexGrow: n.stages[key] }} title={`${label}: ${hours(n.stages[key])}`} />
                  ))}
                </div>
              </td>
              <td className="pn-when">{total(n) ? hours(total(n) - n.stages.awake) : "no stages"}</td>
              {STAGES.map(([key]) => (
                <td key={key} className="pn-num">
                  {n.stages[key]}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </DataTable>
    </Block>
  );
}

function Body({ body, table }: { body: HealthView["body"]; table: boolean }) {
  // measurements are irregular: they are spaced evenly, each labelled with its own date
  const series: [string, string, ChartPoint[]][] = [
    ["Weight", convert(null, "kg").unit, body.map((b) => ({ date: b.date, value: convert(b.weight, "kg").value }))],
    ["Body fat", "%", body.filter((b) => b.fat !== null).map((b) => ({ date: b.date, value: b.fat }))],
  ];
  return (
    <>
      {series
        .filter(([, , points]) => points.length)
        .map(([title, unit, points]) => (
          <Block key={title} title={title}>
            <p className="pn-figure">
              <strong>{amount(points[points.length - 1].value!, unit)}</strong>
              <span className="pn-muted">
                latest of {plural(points.length, "measurement")}, drawn evenly spaced
              </span>
            </p>
            {table ? (
              <div className="pn-scroll">
                <DataTable>
                  <tbody>
                    {[...points].reverse().map((p, i) => (
                      <tr key={`${p.date}-${i}`}>
                        <td>{date(p.date)}</td>
                        <td className="pn-num">{amount(p.value!, unit)}</td>
                      </tr>
                    ))}
                  </tbody>
                </DataTable>
              </div>
            ) : (
              <TrendChart points={points} mark="line" label={title} describe={(p) => [amount(p.value!, unit), date(p.date)]} />
            )}
          </Block>
        ))}
    </>
  );
}

export default function HealthPage() {
  const [params, setParams] = useSearchParams();
  const range = params.get("range") ?? "90";
  const { data, error, loading, reload } = useLoad<HealthView>(`/api/health?range=${encodeURIComponent(range)}`);
  const [table, setTable] = useState(false);

  if (error && !data) return <Failed error={error} title="Health unavailable" retry={reload} />;
  if (!data) return <Loading />;

  const groups = [...new Set(data.measures.map((m) => m.group))];

  return (
    <>
      <PageHeader title="Health" meta="Whole days, up to yesterday.">
        <ButtonGroup>
          {RANGES.map(([value, label]) => (
            <Button key={value} active={range === value} onClick={() => setParams({ range: value }, { replace: true })}>
              {label}
            </Button>
          ))}
        </ButtonGroup>
        <Button icon={table ? "timeline-line-chart" : "th"} onClick={() => setTable(!table)}>
          {table ? "Show charts" : "Show tables"}
        </Button>
      </PageHeader>
      {data.stale && data.newest_sample && (
        <Callout intent={Intent.WARNING} title="Samsung Health samples are behind" className="pn-gap-below">
          The newest heart, sleep or exercise record is from {dateTime(data.newest_sample)}.
        </Callout>
      )}
      <div className={loading ? "pn-loading" : undefined}>
        {groups.map((group) => (
          <section key={group} className="pn-group">
            <h2 className="pn-subhead">{group}</h2>
            <div className="pn-charts">
              {data.measures
                .filter((m) => m.group === group)
                .map((m) => (
                  <Measure key={m.key} m={m} size={data.bucket} table={table} />
                ))}
              {group === "Heart and body" && <Body body={data.body} table={table} />}
              {group === "Sleep and recovery" && data.nights.length > 0 && <Nights nights={data.nights} />}
            </div>
          </section>
        ))}
        <Block title="Latest workouts">
          {data.workouts.length === 0 ? (
            <Empty>None in this range.</Empty>
          ) : (
            <DataTable>
              <thead>
                <tr>
                  <th>When</th>
                  <th className="pn-body">Kind</th>
                  <th className="pn-num">Time</th>
                  <th className="pn-num">Distance</th>
                  <th className="pn-num">Calories</th>
                  <th className="pn-num">Heart rate</th>
                  <th>Source</th>
                </tr>
              </thead>
              <tbody>
                {data.workouts.map((w) => (
                  <tr key={`${w.source}-${w.start}`}>
                    <td className="pn-when">
                      <Link to={`/timeline?date=${isoDay(new Date(w.start))}`}>{dateTime(w.start)}</Link>
                    </td>
                    <td className="pn-body">{w.kind}</td>
                    <td className="pn-num">{hours(w.minutes)}</td>
                    <td className="pn-num">{distance(w.km)}</td>
                    <td className="pn-num">{w.kcal !== null ? `${w.kcal} kcal` : "—"}</td>
                    <td className="pn-num">{w.bpm !== null ? `${w.bpm} bpm` : "—"}</td>
                    <td className="pn-when pn-muted">{w.source === "google-fit" ? "Google Fit" : "Samsung"}</td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          )}
        </Block>
      </div>
    </>
  );
}
