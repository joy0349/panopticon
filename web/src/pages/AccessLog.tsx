import { Button, InputGroup, Intent, Tag } from "@blueprintjs/core";
import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { dateTime, day } from "../format";
import { Block, DataTable, Failed, Loading } from "../components/ui";

interface Entry {
  id: number;
  ts: string;
  who: string;
  method: string;
  path: string;
  status: number;
  remote: string;
}

const action = (r: Entry) => (r.path.includes("download") || r.path.includes("export?") ? "Download" : r.method === "GET" ? "View" : "Change");

/** What was viewed or changed through the portal. */
export function AccessPanel() {
  const [rows, setRows] = useState<Entry[] | null>(null);
  const [total, setTotal] = useState<{ n: number; since: string | null }>({ n: 0, since: null });
  const [q, setQ] = useState("");
  const [error, setError] = useState<unknown>(null);

  const load = useCallback((before?: number) => {
    api<{ rows: Entry[]; n: number; since: string | null }>(`/api/access${before ? `?before=${before}` : ""}`)
      .then((d) => {
        setRows((old) => (before && old ? [...old, ...d.rows] : d.rows));
        setTotal({ n: d.n, since: d.since });
      })
      .catch(setError);
  }, []);
  useEffect(() => load(), [load]);

  if (error) return <Failed error={error} title="Access log unavailable" retry={() => load()} />;
  if (!rows) return <Loading />;
  const shown = rows.filter((r) => !q || `${r.who} ${r.method} ${decodeURIComponent(r.path)}`.toLowerCase().includes(q.toLowerCase()));

  return (
    <>
      <p className="pn-muted pn-intro">
        The portal can add entries but not change or remove them. Paperless, Immich and other apps keep their own logs.
      </p>
      <div className="pn-filterbar-row pn-gap-below">
        <InputGroup leftIcon="search" value={q} onValueChange={setQ} placeholder="Filter what is loaded" className="pn-search-input" />
      </div>
      <Block title="Entries" meta={`${total.n.toLocaleString()}${total.since ? ` since ${day(total.since)}` : ""}`}>
        <DataTable className="pn-log">
          <thead>
            <tr>
              <th>When</th>
              <th>Who</th>
              <th>Action</th>
              <th className="pn-body">Request</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => (
              <tr key={r.id}>
                <td className="pn-when">{dateTime(r.ts)}</td>
                <td className="pn-when" title={r.remote}>{r.who}</td>
                <td className="pn-when">
                  <span className={action(r) === "View" ? "pn-muted" : undefined}>{action(r)}</span>
                  {r.status >= 400 && <> <Tag minimal intent={Intent.WARNING}>{r.status}</Tag></>}
                </td>
                <td className="pn-body pn-mono pn-meta">{r.path}</td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      </Block>
      {rows.length < total.n && <Button className="pn-gap-above" variant="outlined" text="Load older" onClick={() => load(rows[rows.length - 1].id)} />}
    </>
  );
}
