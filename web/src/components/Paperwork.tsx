import { Classes } from "@blueprintjs/core";
import { Link } from "react-router-dom";
import { day, usd } from "../format";
import { useLoad } from "../useLoad";
import { Block, DataTable } from "./ui";

export interface DocFields {
  kind: string;
  issuer?: string;
  date?: string;
  due?: string;
  period_start?: string;
  period_end?: string;
  total?: number;
  gross?: number;
  net?: number;
  tax?: number;
}
type Item = DocFields & { doc: number; title: string };
interface Papers {
  pay: Item[];
  years: { year: string; stubs: number; gross: number; net: number; tax: number }[];
  due: Item[];
  read: number;
}

const NAMES: [keyof DocFields, string][] = [
  ["kind", "Kind"], ["issuer", "From"], ["date", "Date"], ["due", "Due"], ["period_start", "Period from"], ["period_end", "Period to"],
  ["total", "Total"], ["gross", "Gross pay"], ["net", "Net pay"], ["tax", "Taxes withheld"],
];
const MONEY = new Set(["total", "gross", "net", "tax"]);
const DATES = new Set(["date", "due", "period_start", "period_end"]);

/** On one document: what was read out of it. */
export function FieldsPanel({ id }: { id: string }) {
  const { data } = useLoad<{ fields: DocFields | null }>(`/api/documents/${id}/fields`);
  const fields = data?.fields;
  if (!fields) return null;
  return (
    <Block title="Read from the document" meta="by the local model; check what matters against the page">
      <DataTable>
        <tbody>
          {NAMES.filter(([k]) => fields[k]).map(([k, name]) => (
            <tr key={k}>
              <td className={Classes.TEXT_MUTED}>{name}</td>
              <td>{MONEY.has(k) ? usd(fields[k] as number) : DATES.has(k) ? day(fields[k] as string) : fields[k]}</td>
            </tr>
          ))}
        </tbody>
      </DataTable>
    </Block>
  );
}

/** Pay stubs and due dates found in documents. */
export default function Paperwork() {
  const { data } = useLoad<Papers>("/api/paperwork");
  if (!data) return null;
  return (
    <Block title="Pay and due dates" meta="from your documents">
      <p className="pn-muted pn-intro">
        {data.pay.length === 0 && data.due.length === 0
          ? `No pay stubs or due dates found in the ${data.read} documents read so far. Add them on the Documents page.`
          : `From ${data.read} documents read by the local model.`}
      </p>
      {data.years.length > 0 && (
        <DataTable>
          <thead>
            <tr><th>Year</th><th className="pn-num">Pay stubs</th><th className="pn-num">Gross</th><th className="pn-num">Taxes</th><th className="pn-num">Net</th></tr>
          </thead>
          <tbody>
            {data.years.map((y) => (
              <tr key={y.year}><td>{y.year}</td><td className="pn-num">{y.stubs}</td><td className="pn-num">{usd(y.gross)}</td><td className="pn-num">{usd(y.tax)}</td><td className="pn-num">{usd(y.net)}</td></tr>
            ))}
          </tbody>
        </DataTable>
      )}
      {[["Pay stubs", data.pay, "date"] as const, ["Due", data.due, "due"] as const].map(
        ([title, rows, key]) =>
          rows.length > 0 && (
            <DataTable key={title}>
              <thead>
                <tr><th>{title}</th><th>From</th><th className="pn-num">{key === "due" ? "Amount" : "Net"}</th></tr>
              </thead>
              <tbody>
                {rows.slice(0, 40).map((r) => (
                  <tr key={r.doc}>
                    <td className="pn-when">{day(r[key])}</td>
                    <td className="pn-body"><Link to={`/documents/${r.doc}`}>{r.issuer ?? r.title}</Link></td>
                    <td className="pn-num">{usd(key === "due" ? r.total : r.net)}</td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          ),
      )}
    </Block>
  );
}
