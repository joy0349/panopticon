import { Button, ControlGroup, InputGroup, Intent, Tag } from "@blueprintjs/core";
import { useState } from "react";
import { formatBytes, send, type ManifestRow } from "../api";
import { dateTime } from "../format";
import { Block, DataTable, Empty, Failed, Loading, failed } from "../components/ui";
import { useLoad } from "../useLoad";

const STATUS: Record<ManifestRow["status"], string> = {
  filed: "Filed",
  imported: "Imported",
  needs_parser: "Needs a parser",
  duplicate: "Duplicate",
  error: "Error",
};

/** Only what needs attention gets a colour. */
function Status({ s }: { s: ManifestRow["status"] }) {
  if (s === "error") return <Tag minimal intent={Intent.DANGER}>{STATUS[s]}</Tag>;
  if (s === "needs_parser") return <Tag minimal intent={Intent.WARNING}>{STATUS[s]}</Tag>;
  return <span className={s === "duplicate" ? "pn-muted" : undefined}>{STATUS[s]}</span>;
}

function AccountPrompt({ row, done }: { row: ManifestRow; done: () => void }) {
  const [value, setValue] = useState("");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (value.trim()) send("POST", `/api/inbox/${row.id}/account`, { account: value }).then(done).catch(failed("Could not set the account"));
      }}
    >
      <ControlGroup>
        <InputGroup size="small" value={value} onValueChange={setValue} placeholder="Which account?" aria-label="Account" />
        <Button size="small" type="submit" intent={Intent.PRIMARY} text="Set" />
      </ControlGroup>
    </form>
  );
}

/** Every file received, and what became of it. */
export function InboxPanel() {
  const { data: rows, error, reload } = useLoad<ManifestRow[]>("/api/inbox");
  if (error) return <Failed error={error} title="Inbox unavailable" retry={reload} />;
  if (!rows) return <Loading />;

  return (
    <Block title="Received files" meta={rows.length ? rows.length.toLocaleString() : undefined}
      extra={<Button variant="minimal" size="small" icon="refresh" aria-label="Refresh" title="Refresh" onClick={reload} />}>
      {rows.length === 0 ? (
        <Empty>Nothing received yet. Uploads appear here once filed.</Empty>
      ) : (
        <DataTable>
          <thead>
            <tr>
              <th>Received</th>
              <th>File</th>
              <th className="pn-num">Size</th>
              <th>Kind</th>
              <th>Status</th>
              <th>Account</th>
              <th>Result</th>
              <th>By</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td className="pn-when">{dateTime(r.received_at)}</td>
                <td className="pn-wrap">{r.original_name}</td>
                <td className="pn-num">{formatBytes(r.size_bytes)}</td>
                <td className="pn-muted pn-when">{r.kind}</td>
                <td className="pn-when"><Status s={r.status} /></td>
                <td>
                  {r.kind === "google-takeout" && r.status === "filed" && !r.account ? <AccountPrompt row={r} done={reload} /> : (r.account ?? <span className="pn-muted">—</span>)}
                </td>
                <td className="pn-wrap pn-muted">{r.detail}</td>
                <td>{r.uploaded_by ?? <span className="pn-muted">—</span>}</td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}
    </Block>
  );
}
