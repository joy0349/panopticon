import { Intent, Tag } from "@blueprintjs/core";
import { zone } from "../zone";
import { Link } from "react-router-dom";
import { isoDay, type Day, type Overview, type Task, type TaskList } from "../api";
import ExportsDue from "../components/ExportsDue";
import { Insights } from "../components/Insights";
import { Block, Empty, PageHeader, Stat, Stats } from "../components/ui";
import { clock, day as dayText, minutes, plural, usd, spentOn } from "../format";
import { useLoad } from "../useLoad";

const today = isoDay(new Date());

/** Whether the nightly import is fine, in one line; red and a way to the details only when it is not. */
function Status() {
  const { data } = useLoad<Overview>("/api/overview");
  if (!data) return null;
  const p = data.pipeline;
  if (p.state === "ok") return <span>Nightly import healthy{p.finished ? `, finished ${dayText(p.finished)} ${clock(p.finished)}` : ""}</span>;
  if (p.state === "unknown") return <span>Nightly import status unknown</span>;
  return <Link to="/data?tab=sources" className="pn-tone-danger">Nightly import is failing{p.failed ? ` since ${dayText(p.failed)}` : ""}. See the steps.</Link>;
}

const dueTime = (t: Task) => (t.due_at && !t.all_day ? clock(t.due_at) : "");

/** What today looks like so far. Only today: other days live in the timeline. */
function Today() {
  const { data: d } = useLoad<Day>(`/api/day?date=${today}&tz=${encodeURIComponent(zone())}`);
  const { data: tasks } = useLoad<TaskList>("/api/tasks");
  if (!d) return null;

  const night = d.sleep.length ? d.sleep.reduce((a, b) => (Date.parse(b.end_ts) > Date.parse(a.end_ts) ? b : a)) : null;
  const slept = night ? (Date.parse(night.end_ts) - Date.parse(night.start_ts)) / 60_000 : null;
  const spent = spentOn(today, d.transactions, d.bank_through);
  const places = d.visits.filter((v) => v.label);
  const talked = new Set([...d.messages.map((m) => m.contact ?? m.address), ...d.calls.map((c) => c.contact ?? c.address)]);
  const events = [...d.events].sort((a, b) => Number(b.all_day) - Number(a.all_day) || Date.parse(a.start_ts) - Date.parse(b.start_ts));
  const due = tasks ? [...tasks.open.overdue, ...tasks.open.today] : [];

  return (
    <Block title="Today" meta={dayText(new Date(), { weekday: true })} extra={<Link to={`/timeline?date=${today}`}>Open the timeline</Link>}>
      <Stats className="pn-gap-below">
        <Stat label="Slept" value={slept ? minutes(slept) : "—"} note={night ? `until ${clock(night.end_ts)}` : "no sleep recorded"} to="/health" />
        <Stat label="Places" value={d.visits.length || "—"} note={places.length ? places.slice(0, 2).map((v) => v.label!.replace(/ \(guess\)$/, "")).join(", ") : undefined} to="/map" />
        <Stat label="Messages and calls" value={d.messages.length + d.calls.length || "—"} note={talked.size ? plural(talked.size, "person", "people") : undefined} to="/people" />
        {d.transactions && <Stat label="Spent" value={spent.waiting ? "—" : usd(spent.total)} note={spent.waiting ? "bank data not in yet" : plural(spent.n, "purchase")} to="/spending" />}
      </Stats>

      {(events.length > 0 || due.length > 0) && (
        <div className="pn-split pn-split-flush">
          <div>
            <h3 className="pn-subhead">Calendar</h3>
            {events.length === 0 ? <Empty>Nothing scheduled.</Empty> : (
              <ul className="pn-list pn-list-tight">
                {events.map((e) => (
                  <li key={`${e.start_ts}|${e.summary}`}>
                    <span className="pn-time pn-meta">{e.all_day ? "All day" : clock(e.start_ts)}</span>
                    <span className="pn-list-main">{e.summary ?? "Untitled"}{e.location && <span className="pn-muted"> · {e.location}</span>}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div>
            <h3 className="pn-subhead">Tasks due</h3>
            {due.length === 0 ? <Empty>Nothing due.</Empty> : (
              <ul className="pn-list pn-list-tight">
                {due.slice(0, 8).map((t) => (
                  <li key={t.id}>
                    <span className="pn-time pn-meta">{dueTime(t)}</span>
                    <span className="pn-list-main">{t.title}</span>
                    {tasks!.open.overdue.includes(t) && <Tag minimal intent={Intent.DANGER}>Overdue</Tag>}
                  </li>
                ))}
              </ul>
            )}
            {due.length > 8 && <Link to="/tasks" className="pn-meta">{due.length - 8} more in Tasks</Link>}
          </div>
        </div>
      )}
    </Block>
  );
}

export function OverviewPage() {
  return (
    <>
      <PageHeader title="Overview" meta={<Status />} />
      <div className="pn-columns">
        <div>
          <Today />
          <Insights />
        </div>
        <aside>
          <ExportsDue brief />
        </aside>
      </div>
    </>
  );
}
