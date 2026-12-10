import { Classes, HTMLTable, Intent, NonIdealState, Spinner, Tag } from "@blueprintjs/core";
import { convert, degreeUnit, degrees, distance, fullDay, rain, spentOn, usd } from "../../format";
import type { IconName } from "@blueprintjs/icons";
import { Link } from "react-router-dom";
import { isoDay, type Day, type DocumentList, type Screen } from "../../api";
import { clock, length, plural } from "./entries";
import Panel from "./Panel";
import { bounds } from "./scale";

const num = (n: number | null) => (n === null ? "—" : n.toLocaleString(undefined, { maximumFractionDigits: 1 }));

/** The apps one kind of device was used for. */
function Apps({ part }: { part: Screen }) {
  return (
    <HTMLTable compact className="pn-table">
      <tbody>
        {part.apps.map((s) => (
          <tr key={`${s.app}|${s.device}`} title={s.device}><td className="pn-body">{s.app || "(unnamed)"}</td><td className="pn-mono pn-when">{length(s.seconds * 1000)}</td></tr>
        ))}
      </tbody>
    </HTMLTable>
  );
}

interface Tile {
  key: string;
  label: string;
  icon: IconName;
  value: string;
  body: () => React.ReactNode;
}

/** What belongs to a day as a whole: a figure for each, opening into its table. */
function tiles(day: Day, docs: DocumentList | null): Tile[] {
  const allDay = day.events.filter((e) => e.all_day);
  const out: Tile[] = [];
  const add = (show: boolean, t: Tile) => show && out.push(t);

  add(allDay.length > 0, { key: "allday", label: "All day", icon: "calendar", value: String(allDay.length), body: () => (
    <>
      {allDay.map((e, i) => <div key={i} className="pn-say"><span className="pn-meta">Event</span> {e.summary}</div>)}
    </>
  ) });
  const { desktop, mobile, unlocks } = day.screen;
  add(desktop.seconds > 0, { key: "desktop", label: "Desktop", icon: "desktop", value: length(desktop.seconds * 1000), body: () => <Apps part={desktop} /> });
  add(mobile.seconds > 0 || unlocks > 0, { key: "mobile", label: "Mobile", icon: "mobile-phone",
    value: [mobile.seconds ? length(mobile.seconds * 1000) : "", unlocks ? plural(unlocks, "unlock") : ""].filter(Boolean).join(" · "), body: () => <Apps part={mobile} /> });
  add(day.health.length > 0, { key: "health", label: "Health", icon: "pulse", value: plural(day.health.length, "measure"), body: () => (
    <HTMLTable compact className="pn-table">
      <tbody>
        {day.health.map((h) => {
          const to = (v: number | null) => convert(v, h.unit ?? "").value;
          const unit = convert(null, h.unit ?? "").unit;
          return (
            <tr key={`${h.type}|${h.unit}`} title={`${h.samples.toLocaleString()} readings`}>
              <td>{h.type.replace(/_/g, " ")}</td>
              <td className="pn-mono">{h.avg === null ? `${h.samples} readings` : h.samples > 1 ? `${num(to(h.min))}–${num(to(h.max))}, avg ${num(to(h.avg))}` : num(to(h.avg))} {h.avg !== null && unit}</td>
            </tr>
          );
        })}
      </tbody>
    </HTMLTable>
  ) });
  const spent = spentOn(day.date, day.transactions, day.bank_through);
  add(!!day.transactions?.length, { key: "money", label: "Spent", icon: "dollar", value: spent.waiting ? "not in yet" : usd(spent.total), body: () => (
    <HTMLTable compact className="pn-table">
      <tbody>
        {day.transactions!.map((t, i) => (
          <tr key={i} title={t.institution ?? undefined}>
            <td className="pn-body">{t.payee ?? t.description} {t.is_transfer && <span className="pn-meta">transfer</span>} {t.refunded && <span className="pn-meta">refunded</span>}</td>
            <td className="pn-mono pn-when" style={{ textAlign: "right" }}>{usd(Number(t.amount))}</td>
          </tr>
        ))}
      </tbody>
    </HTMLTable>
  ) });
  add(day.phone.notifications > 0, { key: "notifications", label: "Notifications", icon: "notifications", value: day.phone.notifications.toLocaleString(), body: () => (
    <>
      <HTMLTable compact className="pn-table">
        <tbody>
          {day.phone.apps.map((a) => (
            <tr key={a.app} title={`${a.total - a.only_here} already on the day as messages, mail or calls, or repeated`}><td className="pn-body">{a.app || "(unnamed)"}</td><td className="pn-mono pn-when">{a.total}</td></tr>
          ))}
        </tbody>
      </HTMLTable>
      {day.phone.list.length > 0 && <h6 className="bp6-heading pn-say">{day.phone.list.length} not recorded elsewhere</h6>}
      {day.phone.list.map((n, i) => <div key={i} className="pn-say pn-body"><span className="pn-mono">{clock(n.ts)}</span> {n.app}: {[n.title, n.body].filter(Boolean).join(" · ")}</div>)}
    </>
  ) });
  add(day.phone.media.length > 0, { key: "media", label: "Played on phone", icon: "music", value: String(day.phone.media.length), body: () => (
    <>{day.phone.media.map((n, i) => <div key={i} className="pn-say pn-body"><span className="pn-mono">{clock(n.ts)}</span> {[n.title, n.body].filter(Boolean).join(" · ")} <span className="pn-meta">{n.app}</span></div>)}</>
  ) });
  add(day.phone.states.length > 0, { key: "phone", label: "Phone changes", icon: "mobile-phone", value: String(day.phone.states.length), body: () => (
    <>{day.phone.states.map((n, i) => <div key={i} className="pn-say pn-body"><span className="pn-mono">{clock(n.ts)}</span> {n.kind}: {[n.title, n.body, n.app].filter(Boolean).join(" · ")}</div>)}</>
  ) });
  add(!!docs?.documents.length, { key: "documents", label: "Documents", icon: "document", value: String(docs?.total ?? 0), body: () => (
    <>{docs!.documents.map((d) => <div key={d.id} className="pn-say"><Link to={`/documents/${d.id}`}>{d.title}</Link></div>)}</>
  ) });
  return out;
}

/** The day at a glance, for the details box while nothing is picked. */
export function Overview({ date, day, error }: { date: string; day: Day | undefined; error?: string }) {
  const title = fullDay(date);
  if (!day) return error ? <p className={Classes.TEXT_MUTED}>Day unavailable: {error}</p> : <Spinner size={20} />;
  const { desktop, mobile, unlocks } = day.screen;
  const spent = spentOn(date, day.transactions, day.bank_through);
  const several = new Set(day.metrics.map((x) => x.account)).size > 1;
  const figures: [string, string, string?][] = [];
  figures.push(["Travelled", distance(day.location.metres / 1000), day.location.first ? `${clock(day.location.first)} – ${clock(day.location.last!)}` : undefined]);
  if (day.weather) figures.push(["Weather", `${degrees(day.weather.high_f ?? 0)} / ${degrees(day.weather.low_f ?? 0)} ${degreeUnit()}`, (day.weather.rain_in ?? 0) >= 0.01 ? `${rain(day.weather.rain_in!)} rain` : undefined]);
  if (desktop.seconds) figures.push(["Desktop", length(desktop.seconds * 1000), desktop.apps.slice(0, 3).map((a) => a.app).filter(Boolean).join(", ")]);
  if (mobile.seconds || unlocks) figures.push(["Mobile", mobile.seconds ? length(mobile.seconds * 1000) : plural(unlocks, "unlock"),
    [mobile.seconds && unlocks ? plural(unlocks, "unlock") : "", mobile.apps.slice(0, 3).map((a) => a.app).filter(Boolean).join(", ")].filter(Boolean).join(" · ")]);
  figures.push(["Messages", String(day.messages.length), day.calls.length ? plural(day.calls.length, "call") : undefined]);
  if (day.emails) figures.push(["Email", String(day.emails.length)]);
  if (day.photos) figures.push(["Photos", String(day.photos.length)]);
  if (day.phone.notifications) figures.push(["Notifications", day.phone.notifications.toLocaleString()]);
  // a day the bank feed has not reached says so; an old day without any bank record says nothing
  const awaited = !!day.bank_through && date > day.bank_through && date <= isoDay(new Date());
  if (day.transactions && spent.waiting && awaited) figures.push(["Spent", "—", "bank data not in yet"]);
  else if (day.transactions?.length && !spent.waiting) figures.push(["Spent", usd(spent.total), plural(spent.n, "purchase")]);
  for (const m of day.metrics) figures.push([m.metric, num(m.value), several ? m.account.split("@")[0] : undefined]);
  const stays = new Map<string, number>();
  const [from, to] = bounds(date);
  for (const v of day.visits) {
    const ms = Math.min(to, Date.parse(v.end_ts)) - Math.max(from, Date.parse(v.start_ts));
    if (ms > 0) stays.set(v.label ?? "An unnamed place", (stays.get(v.label ?? "An unnamed place") ?? 0) + ms);
  }
  const allDay = day.events.filter((e) => e.all_day);
  return (
    <div>
      <h2 className="pn-block-title pn-tl-dayhead">{title}</h2>
      <div className="pn-tl-figures">
        {figures.map(([label, value, note], i) => (
          <div key={i} title={note}>
            <div className={`${Classes.TEXT_SMALL} ${Classes.TEXT_MUTED}`}>{label}</div>
            <div className="pn-mono pn-tl-figure">{value}</div>
            {note && <div className={`${Classes.TEXT_SMALL} ${Classes.TEXT_MUTED} pn-tl-note`}>{note}</div>}
          </div>
        ))}
      </div>
      {stays.size > 0 && <p><strong>Places:</strong> {[...stays].sort((a, b) => b[1] - a[1]).map(([name, ms]) => `${name} (${length(ms)})`).join(" · ")}</p>}
      {allDay.length > 0 && <p><strong>All day:</strong> {allDay.map((e) => e.summary).join(" · ")}</p>}
      <p className={`${Classes.TEXT_SMALL} ${Classes.TEXT_MUTED}`}>Click anything on the timeline to read it here.</p>
    </div>
  );
}

/** All of them at once, each in its own box. */
export default function Summary({ date, day, docs, error }: { date: string; day: Day | undefined; docs: DocumentList | null; error?: string }) {
  const title = fullDay(date);
  if (!day) return error ? <NonIdealState icon="error" title="Day unavailable" description={error} /> : <NonIdealState icon={<Spinner />} />;
  const all = tiles(day, docs);
  return (
    <div>
      <h2 className="pn-block-title pn-tl-dayhead">{title}</h2>
      {all.length === 0 && <p className={Classes.TEXT_MUTED}>No figures for this day.</p>}
      <div className="pn-tl-cards">
        {all.map((t) => <Panel key={t.key} title={t.label} icon={t.icon} extra={t.value}>{t.body()}</Panel>)}
      </div>
      {[day.photos, day.emails, day.transactions].some((x) => x === null) && (
        <p className={Classes.TEXT_MUTED}>Photos, Proton mail or bank data are not available right now.</p>
      )}
    </div>
  );
}
