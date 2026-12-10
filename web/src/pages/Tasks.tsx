import { Callout, InputGroup, Intent, Tag } from "@blueprintjs/core";
import { useState } from "react";
import { Link } from "react-router-dom";
import { isoDay, type Task, type TaskList } from "../api";
import { Block, DataTable, Empty, Failed, Loading, PageHeader } from "../components/ui";
import { dateTime, day } from "../format";
import { useLoad } from "../useLoad";

const GROUPS: [keyof TaskList["open"], string][] = [
  ["overdue", "Overdue"],
  ["today", "Today"],
  ["upcoming", "Next 14 days"],
  ["later", "Later"],
  ["undated", "No date"],
];
const SHOWN = 100;

/** Task notes are often long checklists: two lines until clicked. */
function Note({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <button type="button" aria-expanded={open} title={open ? "Show less" : "Show all"} className={`pn-note${open ? " pn-open" : ""} pn-meta`} onClick={() => setOpen(!open)}>
      {open ? text : text.slice(0, 300)}
    </button>
  );
}

export function TaskRows({ tasks, date }: { tasks: Task[]; date: (t: Task) => string | null }) {
  return (
    <DataTable>
      <tbody>
        {tasks.map((t) => {
          const on = date(t);
          return (
            <tr key={t.id}>
              <td className="pn-body">
                {t.priority >= 5 && <><Tag minimal intent={Intent.DANGER}>High</Tag>{" "}</>}
                {t.title || <span className="pn-muted">(untitled)</span>}
                {t.repeats && <span className="pn-meta"> · repeats</span>}
                {t.content && <Note text={t.content} />}
              </td>
              <td className="pn-muted pn-wrap">{[t.project, ...t.tags.map((x) => `#${x}`)].filter(Boolean).join(" ")}</td>
              <td className="pn-num">{on && <Link to={`/timeline?date=${on}`}>{day(on)}</Link>}</td>
            </tr>
          );
        })}
      </tbody>
    </DataTable>
  );
}

export default function TasksPage() {
  const { data, error, reload } = useLoad<TaskList>("/api/tasks");
  const [q, setQ] = useState("");

  if (error && !data) return <Failed error={error} title="Tasks unavailable" retry={reload} />;
  if (!data) return <Loading />;

  const wanted = (t: Task) => !q || `${t.title} ${t.content ?? ""} ${t.project ?? ""} ${t.tags.join(" ")}`.toLowerCase().includes(q.toLowerCase());
  const sync = data.sync;
  const empty = !data.completed.length && GROUPS.every(([k]) => !data.open[k].length);

  return (
    <>
      <PageHeader title="Tasks" meta={sync?.good ? `Read from TickTick ${dateTime(sync.good)}. Changes are made in TickTick.` : undefined}>
        {!empty && <InputGroup leftIcon="search" value={q} onValueChange={setQ} placeholder="Filter" aria-label="Filter tasks" className="pn-search-input" />}
      </PageHeader>
      {(!sync || !sync.ok) && (
        <Callout intent={Intent.WARNING} title="TickTick is not syncing" className="pn-gap-below">
          {sync?.detail ?? "No sync has run yet."}
        </Callout>
      )}
      {empty && <Empty>No tasks.</Empty>}
      {GROUPS.map(([key, label]) => {
        const rows = data.open[key].filter(wanted);
        if (!rows.length) return null;
        return (
          <Block key={key} title={label} meta={`${rows.length.toLocaleString()}${rows.length > SHOWN ? ` · first ${SHOWN} shown` : ""}`}>
            <TaskRows tasks={rows.slice(0, SHOWN)} date={(t) => t.due_day ?? null} />
          </Block>
        );
      })}
      {data.completed.length > 0 && (
        <Block title="Recently completed" meta={`${data.completed_total.toLocaleString()} in all`}>
          <TaskRows tasks={data.completed.filter(wanted)} date={(t) => (t.completed_at ? isoDay(new Date(t.completed_at)) : null)} />
        </Block>
      )}
    </>
  );
}
