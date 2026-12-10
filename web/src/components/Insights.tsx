import { Button, Icon, InputGroup, Intent, type IconName } from "@blueprintjs/core";
import { useState } from "react";
import { Link } from "react-router-dom";
import { isoDay, send, type Insight, type Insights as Data, type Place, type Recent, type WeekItem } from "../api";
import { amount as measure, convert, dateTime, localize, day, distance, monthYear, versus, weekdayNum } from "../format";
import { useLoad } from "../useLoad";
import { Block, DataTable, Empty, Failed, Loading, failed, notify } from "./ui";

/** "link:a:b:up" as the cell of the correlation matrix it came from (the feed looks at three years). */
const matrixCell = (key: string) => {
  const [, a, b] = key.split(":");
  return `/analytics?tab=correlations&range=1095&a=${a}&b=${b}`;
};

// the kind is shown by its icon; only a stale source, which wants action, is coloured
const KINDS: Record<Insight["kind"], { icon: IconName; intent: Intent }> = {
  stale: { icon: "warning-sign", intent: Intent.WARNING },
  unusual: { icon: "trending-up", intent: Intent.NONE },
  link: { icon: "link", intent: Intent.NONE },
  thisday: { icon: "history", intent: Intent.NONE },
};
const FIRST = 8;

/** A figure in the distance, weight or temperature unit chosen in Settings. */
const moved = (v: number | null, unit: string) => convert(v, unit).value;
const amount = (v: number, unit: string) => {
  const c = convert(v, unit);
  return unit === "$" ? `$${measure(c.value!)}` : measure(c.value!, c.unit);
};

/** How a figure compares with usual, in words. Quiet unless it is far off. */
function Change({ item, unit }: { item: Pick<WeekItem, "value" | "usual">; unit: string }) {
  // compared in the chosen unit: a percentage of a shifted scale (°C to °F) is not the same percentage
  const v = versus(moved(item.value, unit), moved(item.usual, unit));
  if (!v) return <span className="pn-muted">—</span>;
  if (Math.abs(v.change) < 0.05) return <span className="pn-muted">about the same</span>;
  return <span className={Math.abs(v.change) >= 0.5 ? "pn-strong" : "pn-muted"}>{v.text}</span>;
}

/** The last week day by day, newest first, today as far as the hourly run has seen it. */
function LastDays({ recent }: { recent: Recent }) {
  const order = recent.days.map((_, i) => i).reverse();
  const today = recent.days.length - 1;
  const cell = (v: number | null, unit: string) => (v === null ? "—" : measure(moved(v, unit)!));
  return (
    <Block title="Last 7 days" meta="— means nothing has arrived for that day">
      <DataTable className="pn-recent">
        <thead>
          <tr>
            <th>Measure</th>
            {order.map((i) => (
              <th key={recent.days[i]} className="pn-num">
                <Link to={`/timeline?date=${recent.days[i]}`}>
                  {i === today ? "Today" : weekdayNum(recent.days[i])}
                </Link>
              </th>
            ))}
            <th className="pn-num" title="The 7 whole days before today against the four weeks before them">Against usual</th>
          </tr>
        </thead>
        <tbody>
          {recent.rows.map((r) => (
            <tr key={r.metric}>
              <td>{r.label}{r.unit && <span className="pn-muted"> ({convert(null, r.unit).unit})</span>}</td>
              {order.map((i) => <td key={recent.days[i]} className={`pn-num${r.values[i] ? "" : " pn-muted"}`}>{cell(r.values[i], r.unit)}</td>)}
              <td className="pn-num">{r.value === null ? <span className="pn-muted">—</span> : <Change item={{ value: r.value, usual: r.usual }} unit={r.unit} />}</td>
            </tr>
          ))}
        </tbody>
      </DataTable>
    </Block>
  );
}

function PlaceRow({ place, onSaved }: { place: Place; onSaved: () => void }) {
  const [name, setName] = useState<string | null>(null); // null: not being edited
  const save = () =>
    send("POST", "/api/places/name", { place: place.place, name: name ?? "" })
      .then(() => {
        setName(null);
        onSaved();
      })
      .catch(failed("Could not save the name"));
  return (
    <tr>
      <td>
        {name === null ? (
          <>
            {place.label ?? <span className="pn-muted pn-mono">{place.lat.toFixed(4)}, {place.lon.toFixed(4)}</span>}
            <Button variant="minimal" size="small" icon="edit" aria-label="Name this place" onClick={() => setName(place.label ?? "")} />
          </>
        ) : (
          <InputGroup
            size="small"
            autoFocus
            value={name}
            onValueChange={setName}
            placeholder="Name (empty to remove)"
            onKeyDown={(e) => {
              if (e.key === "Enter") save();
              if (e.key === "Escape") setName(null);
            }}
            rightElement={<Button variant="minimal" size="small" icon="tick" aria-label="Save name" onClick={save} />}
          />
        )}
      </td>
      <td className="pn-num">{place.visits.toLocaleString()}</td>
      <td className="pn-num">{place.hours.toLocaleString()} h</td>
      <td className="pn-num">
        <Link to={`/timeline?date=${isoDay(new Date(place.last))}`}>{day(place.last)}</Link>
      </td>
    </tr>
  );
}

function Summary({ title, items, narrative, full, that, usual }: { title: string; items: WeekItem[]; narrative: string | null; full: number; that: string; usual: string }) {
  return (
    <Block title={title}>
      {narrative && (
        <div className="pn-narrative">
          <p>{localize(narrative)}</p>
          <span className="pn-meta">Written by the local model from the figures below; the figures are what counts.</span>
        </div>
      )}
      <DataTable>
        <thead>
          <tr>
            <th>Measure</th>
            <th className="pn-num">{that}</th>
            <th className="pn-num">{usual}</th>
            <th className="pn-num">Change</th>
          </tr>
        </thead>
        <tbody>
          {items.map((i) => (
            <tr key={i.metric}>
              <td>
                {i.label}
                {!i.total && <span className="pn-muted"> (daily average)</span>}
                {i.days < full && <span className="pn-muted"> · {i.days} days</span>}
              </td>
              <td className="pn-num">{amount(i.value, i.unit)}</td>
              <td className="pn-num pn-muted">{i.usual === null ? "—" : amount(i.usual, i.unit)}</td>
              <td className="pn-num"><Change item={i} unit={i.unit} /></td>
            </tr>
          ))}
        </tbody>
      </DataTable>
    </Block>
  );
}

function Trips({ trips }: { trips: Data["trips"] }) {
  const [all, setAll] = useState(false);
  return (
    <Block title="Trips" meta="from your location track" extra={trips.length > 8 ? <Button variant="minimal" size="small" text={all ? "Show fewer" : `Show all ${trips.length}`} onClick={() => setAll(!all)} /> : undefined}>
      <DataTable>
        <thead>
          <tr>
            <th>When</th>
            <th>Where</th>
            <th className="pn-num">Farthest from usual</th>
            <th className="pn-num">Days with location</th>
          </tr>
        </thead>
        <tbody>
          {(all ? trips : trips.slice(0, 8)).map((t) => (
            <tr key={t.start_day}>
              <td className="pn-when">
                <Link to={`/timeline?date=${t.start_day}`}>{day(t.start_day)}</Link>
                {t.end_day !== t.start_day && ` – ${day(t.end_day)}`}
                {t.ongoing && <span className="pn-muted"> · now</span>}
              </td>
              <td>{t.places ?? <span className="pn-muted pn-mono">{t.lat.toFixed(2)}, {t.lon.toFixed(2)}</span>}</td>
              <td className="pn-num">{distance(t.km)}</td>
              <td className="pn-num">{t.seen}</td>
            </tr>
          ))}
        </tbody>
      </DataTable>
    </Block>
  );
}

export function Insights() {
  const { data, error, reload, setData } = useLoad<Data>("/api/insights");
  const [all, setAll] = useState(false);

  const dismiss = (key: string) =>
    send("POST", "/api/insights/dismiss", { key })
      .then(() => setData((d) => d && { ...d, insights: d.insights.filter((i) => i.key !== key) }))
      .catch(failed("Could not dismiss"));

  if (!data) return error ? <Failed inline error={error} title="Insights unavailable" retry={reload} /> : <Loading />;
  const shown = all ? data.insights : data.insights.slice(0, FIRST);

  return (
    <>
      {data.recent && data.recent.rows.length > 0 && <LastDays recent={data.recent} />}

      <Block title="Insights" meta={data.ran ? `worked out ${dateTime(data.ran)}` : undefined}
        extra={data.insights.length > FIRST ? <Button variant="minimal" size="small" text={all ? "Show fewer" : `Show all ${data.insights.length}`} onClick={() => setAll(!all)} /> : undefined}>
        {data.problems.map((p) => (
          <p key={p} className="pn-problem"><Icon icon="warning-sign" intent={Intent.WARNING} size={14} /> {p}</p>
        ))}
        {!data.insights.length && <Empty>{data.ran ? "Nothing to point out right now." : "The first analysis has not run yet."}</Empty>}
        <ul className="pn-list">
          {shown.map((i) => (
            <li key={i.key}>
              <Icon icon={KINDS[i.kind].icon} intent={KINDS[i.kind].intent} className="pn-list-icon" />
              <div className="pn-list-main">
                <div className="pn-list-title">{localize(i.title)}</div>
                <div className="pn-muted">{localize(i.body)}</div>
                {i.kind === "link" && <Link to={matrixCell(i.key)} className="pn-meta">Open in Analytics</Link>}
                {i.day && i.kind !== "stale" && <Link to={`/timeline?date=${i.day}`} className="pn-meta">Open {day(i.day)}</Link>}
              </div>
              <div className="pn-list-actions">
                <Button variant="minimal" size="small" icon="cross" aria-label="Dismiss" onClick={() => dismiss(i.key)} />
              </div>
            </li>
          ))}
        </ul>
      </Block>

      {data.week && data.week.items.length > 0 && (
        <Summary title={`Week of ${day(data.week.week)}`} items={data.week.items} narrative={data.week.narrative} full={7} that="That week" usual="Usual (4 weeks before)" />
      )}
      {data.month && data.month.items.length > 0 && (
        <Summary
          title={monthYear(data.month.month)}
          items={data.month.items}
          narrative={data.month.narrative}
          full={28}
          that="That month"
          usual="Usual (3 months before)"
        />
      )}

      {data.trips.length > 0 && <Trips trips={data.trips} />}

      {data.places.length > 0 && (
        <Block title="Places" meta="from your location track">
          <DataTable>
            <thead>
              <tr>
                <th>Place</th>
                <th className="pn-num">Visits</th>
                <th className="pn-num">Time there</th>
                <th className="pn-num">Last there</th>
              </tr>
            </thead>
            <tbody>
              {data.places.map((p) => (
                <PlaceRow key={p.place} place={p} onSaved={() => { reload(); notify("Name saved", Intent.SUCCESS); }} />
              ))}
            </tbody>
          </DataTable>
        </Block>
      )}
    </>
  );
}
