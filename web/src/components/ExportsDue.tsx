import { Intent, Tag } from "@blueprintjs/core";
import { Link } from "react-router-dom";
import { type ExportDue } from "../api";
import { day, plural } from "../format";
import { useLoad } from "../useLoad";
import { Block, DataTable } from "./ui";

/** The exports only a person can ask for, and how stale each one is. */
export default function ExportsDue({ brief = false }: { brief?: boolean }) {
  const { data: rows } = useLoad<ExportDue[]>("/api/exports");
  if (!rows?.length) return null;
  if (brief) {
    const waiting = rows.filter((r) => !r.last || r.overdue);
    if (!waiting.length) return null;
    return (
      <Block title="Exports to request" extra={<Link to="/data?tab=import">Upload</Link>}>
        <ul className="pn-list pn-list-tight">
          {waiting.map((r) => (
            <li key={r.label}>
              <span className="pn-list-main">{r.label}</span>
              <span className="pn-meta">{r.last ? `${plural(r.days ?? 0, "day")} ago` : "never"}</span>
            </li>
          ))}
        </ul>
      </Block>
    );
  }
  return (
    <Block title="Manual exports">
      <DataTable>
        <thead>
          <tr>
            <th>Export</th>
            <th>Last uploaded</th>
            <th>Suggested</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.label}>
              <td>{r.label}</td>
              <td className="pn-when">{r.last ? <>{day(r.last)} <span className="pn-muted">· {plural(r.days ?? 0, "day")} ago</span></> : <span className="pn-muted">never</span>}</td>
              <td className="pn-when pn-muted">every {r.every_months} months</td>
              <td className="pn-num">{r.last && r.overdue ? <Tag minimal intent={Intent.WARNING}>Due</Tag> : !r.last ? <span className="pn-muted">not yet</span> : null}</td>
            </tr>
          ))}
        </tbody>
      </DataTable>
    </Block>
  );
}
