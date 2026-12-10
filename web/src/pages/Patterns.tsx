import { Button, ButtonGroup, Callout, Intent, Tab, Tabs } from "@blueprintjs/core";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { type Compared, type InterestTerm, type Patterns } from "../api";
import TrendChart, { type ChartPoint } from "../components/TrendChart";
import { Block, DataTable, Empty, Failed, Loading, PageHeader } from "../components/ui";
import { day, monthYear } from "../format";
import { useLoad } from "../useLoad";

type Found = NonNullable<Patterns["patterns"]>;
type Rows = Found["day"]["daily"];

const date = (s: string) => day(s, { year: true });
const month = (s: string) => monthYear(s);

/** Hours on the wall clock; 25.5 is 1:30 AM the next day. */
function clock(v: number): string {
  const minutes = ((Math.round(v * 60) % 1440) + 1440) % 1440;
  const hour = Math.floor(minutes / 60);
  return `${hour % 12 || 12}:${String(minutes % 60).padStart(2, "0")} ${hour < 12 ? "AM" : "PM"}`;
}
const span = (minutes: number) => {
  const m = Math.round(Math.abs(minutes));
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`;
};
const hours = (v: number) => span(v * 60);
const share = (v: number) => `${Math.round(v)}%`;
const plain = (v: number) => `${+v.toFixed(1)}`;

interface Figure {
  key: string;
  title: string;
  show: (v: number) => string;
  axis?: (v: number) => string;
  /** how the change from the usual value reads */
  change: (diff: number) => string;
  charted?: boolean;
}

const moved = (diff: number) => (Math.abs(diff * 60) < 5 ? "about the same" : `${span(diff * 60)} ${diff > 0 ? "later" : "earlier"}`);
const longer = (diff: number) => (Math.abs(diff * 60) < 5 ? "about the same" : `${span(diff * 60)} ${diff > 0 ? "longer" : "shorter"}`);

const DAY: Figure[] = [
  { key: "first", title: "First action", show: clock, change: moved, charted: true },
  { key: "last", title: "Last action", show: clock, change: moved, charted: true },
  { key: "quiet", title: "Quiet stretch overnight", show: hours, axis: plain, change: longer, charted: true },
  {
    key: "past_midnight",
    title: "Days running past midnight",
    show: share,
    change: (d) => (Math.abs(d) < 3 ? "about the same" : `${Math.abs(Math.round(d))} points ${d > 0 ? "more" : "fewer"}`),
  },
];

const SLEEP: Figure[] = [
  { key: "bed", title: "Fell asleep", show: clock, change: moved, charted: true },
  { key: "wake", title: "Woke", show: clock, change: moved, charted: true },
  { key: "hours", title: "Asleep", show: hours, axis: plain, change: longer, charted: true },
  {
    key: "spread",
    title: "Night-to-night swing",
    show: (v) => `±${span(v)}`,
    axis: (v) => `${Math.round(v)}m`,
    change: (d) => (Math.abs(d) < 5 ? "about the same" : `${span(d)} ${d > 0 ? "less regular" : "more regular"}`),
    charted: true,
  },
];

function Figures({ figures, list }: { figures: Compared; list: Figure[] }) {
  return (
    <>
      <p className="pn-muted pn-intro">
        Typical day in the 30 days to {date(figures.through)} ({figures.days} with enough records), against the year before ({figures.before_days}).
      </p>
      <div className="pn-charts">
        {list.map((f) => {
          const now = figures.now[f.key];
          const usual = figures.usual[f.key];
          const has = now !== null && now !== undefined;
          return (
            <Block key={f.key} title={f.title}>
              <p className="pn-figure">
                <strong>{has ? f.show(now) : "—"}</strong>
                {has && usual !== null && usual !== undefined && (
                  <span className="pn-muted">
                    {f.change(now - usual)} · usually {f.show(usual)}
                  </span>
                )}
              </p>
            </Block>
          );
        })}
      </div>
    </>
  );
}

function Trends({ daily, monthly, list }: { daily: Rows; monthly: Rows; list: Figure[] }) {
  const [by, setBy] = useState<"month" | "day">("month");
  const [table, setTable] = useState(false);
  const rows = by === "month" ? monthly : daily;
  const charted = list.filter((f) => f.charted);
  const named = by === "month" ? month : date;
  const value = (r: Rows[number], key: string) => (r[key] as number | null | undefined) ?? null;
  return (
    <div className="pn-group">
      <div className="pn-toolbar pn-gap-below">
        <ButtonGroup>
          <Button size="small" active={by === "month"} onClick={() => setBy("month")}>By month</Button>
          <Button size="small" active={by === "day"} onClick={() => setBy("day")}>Last 90 days</Button>
        </ButtonGroup>
        <Button size="small" variant="minimal" icon={table ? "timeline-line-chart" : "th"} onClick={() => setTable(!table)}>
          {table ? "Show charts" : "Show table"}
        </Button>
        {by === "month" && <span className="pn-muted pn-meta">Each point is that month's typical day. Months with fewer than five days of records are left empty.</span>}
      </div>
      {table ? (
        <Block title={by === "month" ? "Month by month" : "Day by day"}>
          <DataTable>
            <thead>
              <tr>
                <th>{by === "month" ? "Month" : "Day"}</th>
                {charted.map((f) => <th key={f.key} className="pn-num">{f.title}</th>)}
                {by === "month" && <th className="pn-num">Days</th>}
              </tr>
            </thead>
            <tbody>
              {[...rows]
                .reverse()
                .filter((r) => charted.some((f) => value(r, f.key) !== null))
                .map((r) => (
                  <tr key={r.date}>
                    <td className="pn-when">{by === "day" ? <Link to={`/timeline?date=${r.date}`}>{date(r.date)}</Link> : month(r.date)}</td>
                    {charted.map((f) => {
                      const v = value(r, f.key);
                      return <td key={f.key} className="pn-num">{v === null ? "—" : f.show(v)}</td>;
                    })}
                    {by === "month" && <td className="pn-num">{r.days}</td>}
                  </tr>
                ))}
            </tbody>
          </DataTable>
        </Block>
      ) : (
        <div className="pn-charts">
          {charted.map((f) => {
            const points: ChartPoint[] = rows.map((r) => ({ date: r.date, value: value(r, f.key) }));
            return (
              <Block key={f.key} title={f.title}>
                {points.some((p) => p.value !== null) ? (
                  <TrendChart points={points} mark="line" label={f.title} format={f.axis ?? f.show} describe={(p) => [p.value === null ? "no data" : f.show(p.value), named(p.date)]} />
                ) : (
                  <p className="pn-muted">Not enough records in this range.</p>
                )}
              </Block>
            );
          })}
        </div>
      )}
    </div>
  );
}

function DayShape({ day: shape }: { day: Found["day"] }) {
  if (!shape.figures) return <Empty>Not enough activity yet.</Empty>;
  return (
    <>
      <Figures figures={shape.figures} list={DAY} />
      <Trends daily={shape.daily} monthly={shape.monthly} list={DAY} />
      <p className="pn-muted pn-meta pn-gap-above">
        From things you did yourself: messages, calls and mail you sent, AI prompts, searches, viewing, maps and Instagram reactions. A day runs from 4 AM to
        4 AM and needs at least five of these. Exports uploaded by hand only reach the day they were made.
      </p>
    </>
  );
}

function Sleep({ sleep }: { sleep: Found["sleep"] }) {
  const f = sleep.figures;
  if (!f) return <Empty>No sleep records yet.</Empty>;
  const { week, weekend_shift: shift } = f;
  return (
    <>
      <Figures figures={f} list={SLEEP} />
      <p className="pn-narrative">
        {shift !== null && (
          <>
            On weekend mornings the middle of your sleep falls {Math.abs(shift) < 10 ? "at about the same time as" : `${span(shift)} ${shift > 0 ? "later than" : "earlier than"}`} on
            weekdays (last 90 days).{" "}
          </>
        )}
        {week.usual_hours !== null && week.nights > 0 && (
          <>
            Over the latest {week.nights} recorded night{week.nights === 1 ? "" : "s"} you slept {Math.abs(week.short) < 0.25 ? "about as much as" : `${hours(week.short)} ${week.short > 0 ? "less than" : "more than"}`} your
            usual {hours(week.usual_hours)} a night would give.
          </>
        )}
      </p>
      <Trends daily={sleep.daily} monthly={sleep.monthly} list={SLEEP} />
      <p className="pn-muted pn-meta pn-gap-above">
        The longest sleep ending each day, three hours or more; naps are left out. Records from several devices over the same time count once. The swing is how far
        the middle of the night moves, over 14 nights in the charts.
      </p>
    </>
  );
}

// handed over with the page change, never in the address, which servers log
const asking = (term: string) => ({ question: `What have I searched for or watched about ${term}?` });

function Terms({ title, none, rows }: { title: string; none: string; rows: InterestTerm[] }) {
  return (
    <Block title={title}>
      {rows.length === 0 ? (
        <p className="pn-muted">{none}</p>
      ) : (
        <DataTable>
          <thead>
            <tr>
              <th>Term</th>
              <th className="pn-num" title="Share of active days in the latest 90">Now</th>
              <th className="pn-num" title="Share of active days in the year before">Before</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.term}>
                <td className="pn-body">
                  <Link to="/ask" state={asking(r.term)} title="Ask about this">{r.term}</Link>
                </td>
                <td className="pn-num" title={`${r.days} days`}>{r.now}%</td>
                <td className="pn-num pn-muted" title={`${r.before} days`}>{r.usual}%</td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}
    </Block>
  );
}

function Interests({ found }: { found: Found["interests"] }) {
  if (!found) return <Empty>No searches or watched videos yet.</Empty>;
  return (
    <>
      <p className="pn-muted pn-intro">
        Words in your Google searches and watched YouTube titles (videos without a channel, mostly adverts, left out), {date(found.from)} to {date(found.through)} ({found.active} days with records) against the year
        before ({found.before_active}). Percentages are the share of those days a term appears on.
      </p>
      {found.active < 20 && (
        <Callout intent={Intent.NONE} icon="info-sign" className="pn-gap-below">
          Only {found.active} days in this window have searches or videos, so treat the lists loosely. A newer Google export would fill it in.
        </Callout>
      )}
      <div className="pn-charts">
        <Terms title="New" none="Nothing new." rows={found.new} />
        <Terms title="Rising" none="Nothing has clearly risen." rows={found.rising} />
        <Terms title="Faded" none="Nothing has clearly faded." rows={found.faded} />
      </div>
      <div className="pn-group">
        <h2 className="pn-subhead">What marked each year</h2>
        <div className="pn-charts">
          {found.years.map((y) => (
            <Block key={y.year} title={String(y.year)} meta={`${y.active} days with records`}>
              <p className="pn-chips">
                {y.terms.map((t) => (
                  <Link key={t.term} className="pn-term" title={`${t.days} days · ask about this`} to="/ask" state={asking(t.term)}>
                    {t.term}
                  </Link>
                ))}
              </p>
            </Block>
          ))}
        </div>
      </div>
    </>
  );
}

export default function PatternsPage() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "day";
  const { data, error, reload } = useLoad<Patterns>("/api/patterns");

  if (error && !data) return <Failed error={error} title="Patterns unavailable" retry={reload} />;
  if (!data) return <Loading />;
  const found = data.patterns;
  return (
    <>
      <PageHeader title="Patterns" />
      {!found ? (
        <Empty>Not worked out yet. They appear after the next hourly analysis.</Empty>
      ) : (
        <Tabs id="patterns" renderActiveTabPanelOnly selectedTabId={tab} onChange={(t) => setParams({ tab: String(t) }, { replace: true })}>
          <Tab id="day" title="Shape of the day" panel={<DayShape day={found.day} />} />
          <Tab id="sleep" title="Sleep regularity" panel={<Sleep sleep={found.sleep} />} />
          <Tab id="interests" title="Interests" panel={<Interests found={found.interests} />} />
        </Tabs>
      )}
    </>
  );
}
