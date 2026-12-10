import { Button, Callout, HTMLSelect, InputGroup, Intent, SegmentedControl } from "@blueprintjs/core";
import { useState } from "react";
import { Link } from "react-router-dom";
import { send } from "../api";
import Paperwork from "../components/Paperwork";
import { Block, DataTable, Failed, Loading, PageHeader, failed } from "../components/ui";
import { monthYear, usd } from "../format";
import { useLoad } from "../useLoad";

interface Receipt {
  id: number;
  day: string;
  merchant: string;
  total: number;
  items: string[];
  subject: string | null;
}
interface Txn {
  txn_key: string;
  local_date: string;
  amount: number;
  payee: string | null;
  description: string | null;
  institution: string | null;
  key: string;
  category: string;
  category_source: string;
  suggested: string | null;
  receipt: Receipt | null;
  refunded: boolean;
}
interface Unknown {
  key: string;
  example: string;
  n: number;
  total: number;
  suggested: string | null;
}
interface Spending {
  available: boolean;
  categories: string[];
  months: string[];
  table: { category: string; months: number[]; total: number }[];
  unknown: Unknown[];
  transactions: Txn[];
  unmatched: Receipt[];
  receipts: { found: number; read: number; matched: number; last: { ran: string; ok: boolean } | null };
}

const SHOWN = 50;
const month = (m: string) => monthYear(m, true);

function Pick({ categories, value, onPick, label }: { categories: string[]; value: string; onPick: (c: string) => void; label: string }) {
  return (
    <HTMLSelect minimal aria-label={label} value={value} onChange={(e) => onPick(e.currentTarget.value)}>
      {!categories.includes(value) && <option value={value}>{value}</option>}
      {categories.map((c) => (
        <option key={c} value={c}>{c}</option>
      ))}
    </HTMLSelect>
  );
}

export default function SpendingPage() {
  const [months, setMonths] = useState("6");
  const [q, setQ] = useState("");
  const [all, setAll] = useState(false);
  const { data, error, reload } = useLoad<Spending>(`/api/spending?months=${months}`);

  const act = (path: string, body: unknown) => send("POST", path, body).then(reload).catch(failed("Could not save that"));
  const set = (payee: string, category: string) => act("/api/spending/category", { payee, category });
  const dismiss = (id: number) => act("/api/spending/receipt/dismiss", { id });

  if (!data) return error ? <Failed error={error} title="Spending unavailable" retry={reload} /> : <Loading />;

  const needle = q.toLowerCase();
  const found = data.transactions.filter((t) => !q || `${t.payee} ${t.description} ${t.category} ${t.receipt?.merchant ?? ""}`.toLowerCase().includes(needle));

  return (
    <>
      <PageHeader title="Spending">
        <SegmentedControl size="small" value={months} onValueChange={setMonths} options={[{ label: "3 months", value: "3" }, { label: "6 months", value: "6" }, { label: "2 years", value: "24" }]} />
      </PageHeader>
      {!data.available && (
        <Callout intent={Intent.WARNING} className="pn-gap-below">The analytics tables are being rebuilt; bank figures are missing for the moment.</Callout>
      )}

      <Block title="Money out by month" meta="from your bank feed">
        <p className="pn-muted pn-intro">Transfers between your own accounts are left out. If a card payment still shows, set it to “not spending”.</p>
        <DataTable>
          <thead>
            <tr>
              <th>Category</th>
              {data.months.map((m) => <th key={m} className="pn-num">{month(m)}</th>)}
              <th className="pn-num">Total</th>
            </tr>
          </thead>
          <tbody>
            {data.table.map((r) => (
              <tr key={r.category}>
                <td className="pn-when">{r.category}</td>
                {r.months.map((v, i) => <td key={data.months[i]} className="pn-num">{v ? usd(v) : <span className="pn-muted">—</span>}</td>)}
                <td className="pn-num pn-strong">{usd(r.total)}</td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      </Block>

      {data.unknown.length > 0 && (
        <Block title="Needs a category" meta={`${data.unknown.length} payees`}>
          <p className="pn-muted pn-intro">A proposal from the local model counts only once you accept it or choose another.</p>
          <DataTable>
            <tbody>
              {data.unknown.map((u) => (
                <tr key={u.key}>
                  <td className="pn-body">{u.example}</td>
                  <td className="pn-when pn-muted">{u.n}× · {usd(u.total)}</td>
                  <td className="pn-when">
                    <Pick categories={data.categories} value={u.suggested ?? "choose…"} onPick={(c) => set(u.key, c)} label={`Category for ${u.example}`} />
                    {u.suggested && <Button size="small" icon="tick" onClick={() => set(u.key, u.suggested!)}>Accept</Button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        </Block>
      )}

      <Block
        title="Payments"
        meta={`${found.length.toLocaleString()}${q ? " found" : ""}`}
        extra={<InputGroup leftIcon="search" value={q} onValueChange={setQ} placeholder="Payee, category or merchant" aria-label="Search payments" className="pn-search-input" />}
      >
        <DataTable>
          <tbody>
            {(all ? found : found.slice(0, SHOWN)).map((t) => (
              <tr key={t.txn_key}>
                <td className="pn-when"><Link to={`/timeline?date=${t.local_date}`}>{t.local_date}</Link></td>
                <td className="pn-body">
                  {t.payee || t.description}
                  {t.refunded && <span className="pn-muted pn-meta"> refunded, not counted</span>}
                  {t.receipt && (
                    <div className="pn-muted pn-meta">
                      receipt: {t.receipt.merchant}
                      {t.receipt.items.length > 0 && ` — ${t.receipt.items.join(", ")}`}
                      <Button size="small" variant="minimal" icon="cross" aria-label="This is not a receipt" title="Not a receipt" onClick={() => dismiss(t.receipt!.id)} />
                    </div>
                  )}
                </td>
                <td className="pn-num">{usd(t.amount)}</td>
                <td className="pn-when">
                  <Pick categories={data.categories} value={t.category} onPick={(c) => set(t.key, c)} label={`Category for ${t.payee || t.description}`} />
                  {t.category_source === "you" && (
                    <Button size="small" variant="minimal" icon="undo" aria-label="Undo your category" title="Undo your category" onClick={() => act("/api/spending/category", { payee: t.key, category: null })} />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
        {found.length > SHOWN && (
          <Button size="small" variant="minimal" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${found.length.toLocaleString()}`}</Button>
        )}
      </Block>

      <Paperwork />

      <Block title="Receipts without a bank payment" meta={`${data.receipts.found.toLocaleString()} found`}>
        <p className="pn-muted pn-intro">
          {data.receipts.found.toLocaleString()} receipts found in {data.receipts.read.toLocaleString()} Gmail and Proton emails read so far; each hour the local model reads more, first the mail that states the amount of a payment still without a receipt
          {data.receipts.last && !data.receipts.last.ok && " (the last run did not finish)"}. {data.receipts.matched} match a payment above. A total is kept only when the email states it.
        </p>
        <DataTable>
          <tbody>
            {data.unmatched.map((r) => (
              <tr key={r.id}>
                <td className="pn-when"><Link to={`/timeline?date=${r.day}`}>{r.day}</Link></td>
                <td className="pn-body">
                  {r.merchant}
                  <div className="pn-muted pn-meta">{r.items.join(", ") || r.subject}</div>
                </td>
                <td className="pn-num">{usd(r.total)}</td>
                <td><Button size="small" variant="minimal" icon="cross" aria-label="This is not a receipt" title="Not a receipt" onClick={() => dismiss(r.id)} /></td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      </Block>
    </>
  );
}
