import { Intent, Tab, Tabs, Tag } from "@blueprintjs/core";
import { useSearchParams } from "react-router-dom";
import { type Overview, type Source } from "../api";
import { dateTime, plural } from "../format";
import { partsOf } from "../zone";
import { DATA_TABS, dataTab } from "../nav";
import { SourceGuideButton } from "../components/SourceGuide";
import { Block, DataTable, Failed, Loading, PageHeader, Stat, Stats } from "../components/ui";
import { useLoad } from "../useLoad";
import { AccessPanel } from "./AccessLog";
import { DevicesPanel } from "./Devices";
import { InboxPanel } from "./Inbox";
import { UploadPanel } from "./Upload";

/** The nightly import: whether it ran, each step, and how much each table holds. */
function PipelinePanel() {
  const { data, error, reload } = useLoad<Overview>("/api/overview");
  if (error) return <Failed error={error} title="Pipeline status unavailable" retry={reload} />;
  if (!data) return <Loading />;
  const p = data.pipeline;
  const steps = Object.entries(p.steps ?? {});
  const failing = steps.filter(([, code]) => code !== 0).length;
  return (
    <>
      <Stats className="pn-gap-below-lg">
        <Stat label="Nightly import" value={p.state === "ok" ? "Healthy" : p.state === "unknown" ? "Unknown" : "Failing"} tone={p.state === "ok" || p.state === "unknown" ? undefined : "danger"} />
        <Stat label="Last finished" value={p.finished ? dateTime(p.finished) : "never"} />
        {p.failed && p.failed !== "none" && <Stat label="Failed steps" value={p.failed} tone="danger" />}
        <Stat label="Steps" value={steps.length ? `${steps.length - failing} of ${steps.length} ok` : "—"} tone={failing ? "danger" : undefined} />
      </Stats>
      <div className="pn-split">
        <Block title="Steps of the last run">
          <DataTable>
            <thead><tr><th>Step</th><th>Result</th></tr></thead>
            <tbody>
              {steps.map(([step, code]) => (
                <tr key={step}>
                  <td className="pn-mono">{step}</td>
                  <td>{code === 0 ? <span className="pn-muted">ok</span> : <Tag minimal intent={Intent.DANGER}>exit {code}</Tag>}</td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        </Block>
        <Block title="Tables" meta={Object.keys(data.tables).length}>
          <DataTable>
            <thead><tr><th>Table</th><th className="pn-num">Rows</th></tr></thead>
            <tbody>
              {Object.entries(data.tables).map(([name, n]) => (
                <tr key={name}>
                  <td className="pn-mono">{name}</td>
                  <td className="pn-num">{n?.toLocaleString() ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        </Block>
      </div>
    </>
  );
}

/** "today" by the calendar in the chosen zone, not by 24 hours since: an update from 11 PM is "1 day ago" the next morning. */
function calendarAgo(last: string, hours: number | null): string {
  const bare = /^(\d{4})-(\d{2})-(\d{2})$/.exec(last); // a day, not an instant: the same in every zone
  const a = bare ? { y: +bare[1], m: +bare[2], d: +bare[3] } : partsOf(Date.parse(last));
  const b = partsOf(Date.now());
  const n = Number.isNaN(a.y) ? (hours ?? 0) : Math.round((Date.UTC(b.y, b.m - 1, b.d) - Date.UTC(a.y, a.m - 1, a.d)) / 86_400_000);
  return n <= 0 ? "today" : `${plural(n, "day")} ago`;
}

const GROUPS = ["Sent by your devices", "Fetched on a schedule", "Exports you upload"];

const STATE: Record<Source["state"], { text: string; intent?: Intent }> = {
  ok: { text: "Has data" },
  empty: { text: "No data yet", intent: Intent.WARNING },
  due: { text: "Export due", intent: Intent.WARNING },
  failing: { text: "Last run failed", intent: Intent.DANGER },
  unknown: { text: "Unknown" },
};

/** Every source in one list: whether it holds data, whether it arrives by itself, and when it last did. */
function SourcesTable() {
  const { data, error, reload } = useLoad<Source[]>("/api/sources");
  const { data: build } = useLoad<{ version: string }>("/api/version");
  if (error) return <Failed error={error} title="Sources unavailable" retry={reload} />;
  if (!data) return <Loading />;
  const withData = data.filter((s) => s.state === "ok" || s.state === "due").length;
  const attention = data.filter((s) => s.state === "failing" || s.state === "due" || s.state === "unknown").length;
  return (
    <>
      <Stats className="pn-gap-below-lg">
        <Stat label="Sources with data" value={`${withData} of ${data.length}`} />
        <Stat label="Automatic" value={`${data.filter((s) => s.automatic).length} of ${data.length}`} />
        <Stat label="Need attention" value={attention || "None"} tone={attention ? "danger" : undefined} />
        {build && <Stat label="Version" value={build.version} />}
      </Stats>
      {GROUPS.map((g) => (
        <Block key={g} title={g} meta={data.filter((s) => s.group === g).length}>
          <DataTable className="pn-sources">
            <colgroup><col className="pn-c-name" /><col className="pn-c-data" /><col className="pn-c-auto" /><col className="pn-c-how" /><col className="pn-c-when" /><col className="pn-c-n" /></colgroup>
            <thead>
              <tr><th>Source</th><th>Data</th><th>Automatic</th><th className="pn-h-how">How it arrives</th><th>Last update</th><th className="pn-num">Records</th></tr>
            </thead>
            <tbody>
              {data.filter((s) => s.group === g).map((s) => (
                <tr key={s.id}>
                  <td className="pn-s-name"><div className="pn-s-namebox"><span className="pn-ellipsis" title={s.name}>{s.name}</span><SourceGuideButton source={s} /></div></td>
                  <td className="pn-s-data">
                    {STATE[s.state].intent ? <Tag minimal intent={STATE[s.state].intent}>{STATE[s.state].text}</Tag> : <span className={s.state === "unknown" ? "pn-muted" : undefined}>{STATE[s.state].text}</span>}
                    {s.note && <span className="pn-s-note pn-meta" title={s.note}>{s.note}</span>}
                  </td>
                  <td className="pn-s-auto">{s.automatic ? "Yes" : "No"}</td>
                  <td className="pn-muted pn-s-how">{s.how}</td>
                  <td className="pn-s-when">
                    {s.last ? <>{dateTime(s.last)} <span className="pn-muted pn-s-ago">· {calendarAgo(s.last, s.ago_days)}</span></> : <span className="pn-muted">never</span>}
                  </td>
                  <td className="pn-num pn-s-n">{s.records?.toLocaleString() ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        </Block>
      ))}
    </>
  );
}

const PANELS: Record<string, () => React.JSX.Element> = {
  sources: () => <><div className="pn-gap-below-lg"><SourcesTable /></div><PipelinePanel /></>,
  import: () => <><UploadPanel /><InboxPanel /></>,
  access: () => <><DevicesPanel /><AccessPanel /></>,
};

/** Getting data in, and seeing what the system did with it. */
export default function DataPage() {
  const [params, setParams] = useSearchParams();
  const tab = dataTab(params.get("tab")).id;
  const Panel = PANELS[tab];
  return (
    <>
      <PageHeader title="Data" />
      <Tabs id="data" selectedTabId={tab} onChange={(t) => setParams({ tab: String(t) }, { replace: true })} className="pn-pagetabs">
        {DATA_TABS.map((t) => <Tab key={t.id} id={t.id} title={t.label} />)}
      </Tabs>
      <Panel />
    </>
  );
}
