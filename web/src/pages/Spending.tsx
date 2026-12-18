import { Button, Callout, Intent, SegmentedControl } from "@blueprintjs/core";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { send } from "../api";
import CategoryPick from "../components/CategoryPick";
import Paperwork from "../components/Paperwork";
import { Block, DataTable, Empty, Failed, Loading, PageHeader, Stat, Stats, failed } from "../components/ui";
import { count, day, monthYear, plural, usd, versus } from "../format";
import { useLoad } from "../useLoad";

interface Unknown {
  key: string;
  example: string;
  n: number;
  total: number;
  suggested: string | null;
}
interface Payee {
  key: string;
  name: string;
  n: number;
  total: number;
  average: number;
  category: string;
}
interface Recurring {
  key: string;
  name: string;
  n: number;
  amount: number;
  last: string;
  next: string;
  category: string;
  total: number;
}
interface Overview {
  available: boolean;
  categories: string[];
  months: string[];
  table: { category: string; months: number[]; total: number }[];
  since: string;
  through: string | null;
  today: string;
  summary: { month: string; day: string; so_far: number; so_far_n: number; before: number | null; usual: number | null; usual_months: number };
  payees: Payee[];
  recurring: Recurring[];
  habits: {
    weekday: { day: string; total: number; n: number; days: number; average: number | null }[];
    sizes: { label: string; n: number; total: number }[];
    purchases: number;
    total: number;
  };
  unknown: Unknown[];
  receipts: { found: number; read: number; last: { ran: string; ok: boolean } | null };
}

const month = (m: string) => monthYear(m, true);

/** The same filters the Transactions page reads from its address. */
const link = (params: Record<string, string>) => `/transactions?${new URLSearchParams({ kind: "spending", ...params })}`;

/** One row of a horizontal bar chart: a label, a bar sized against the largest, and the figure. */
function Bars({ rows }: { rows: { label: React.ReactNode; value: number; text: string; to?: string; note?: string }[] }) {
  const top = Math.max(1, ...rows.map((r) => r.value));
  return (
    <div className="pn-hbars">
      {rows.map((r, i) => {
        const bar = (
          <span className="pn-hbar-track" aria-hidden>
            <span className="pn-hbar-fill" style={{ width: `${Math.max(r.value > 0 ? 1 : 0, (r.value / top) * 100)}%` }} />
          </span>
        );
        return (
          <div className="pn-hbar" key={i}>
            <span className="pn-hbar-label">{r.to ? <Link to={r.to}>{r.label}</Link> : r.label}</span>
            {bar}
            <span className="pn-hbar-value">{r.text}{r.note && <span className="pn-muted pn-meta"> {r.note}</span>}</span>
          </div>
        );
      })}
    </div>
  );
}

export default function SpendingPage() {
  const [months, setMonths] = useState("6");
  const [by, setBy] = useState("total");
  const go = useNavigate();
  const { data, error, reload } = useLoad<Overview>(`/api/spending?months=${months}`);

  const set = (payee: string, category: string) =>
    send("POST", "/api/spending/category", { payee, category }).then(reload).catch(failed("Could not save that"));

  if (!data) return error ? <Failed error={error} title="Spending unavailable" retry={reload} /> : <Loading />;

  const s = data.summary;
  const against = s.before !== null ? versus(s.so_far, s.before) : null;
  const monthly = data.recurring.reduce((n, r) => n + r.amount, 0);
  const totals = data.months.map((m, i) => ({ m, total: data.table.reduce((n, r) => n + r.months[i], 0) }));
  const payees = [...data.payees].sort((a, b) => (by === "count" ? b.n - a.n || b.total - a.total : b.total - a.total)).slice(0, 12);
  const wait = data.through && data.through < data.today;

  return (
    <>
      <PageHeader title="Spending" meta={wait ? `bank data through ${day(data.through)}` : undefined}>
        <SegmentedControl size="small" value={months} onValueChange={setMonths} options={[{ label: "3 months", value: "3" }, { label: "6 months", value: "6" }, { label: "2 years", value: "24" }]} />
        <Button size="small" icon="th-list" text="All transactions" onClick={() => go("/transactions")} />
      </PageHeader>
      {!data.available && (
        <Callout intent={Intent.WARNING} className="pn-gap-below">The analytics tables are being rebuilt; bank figures are missing for the moment.</Callout>
      )}

      <Stats className="pn-gap-below pn-spend-stats">
        <Stat label={`Spent in ${monthYear(s.month)}`} value={usd(s.so_far)} note={`${plural(s.so_far_n, "purchase")} through ${day(s.day)}`}
          to={link({ month: s.month })} />
        <Stat label="Same point last month" value={s.before === null ? "—" : usd(s.before)}
          note={against ? against.text.replace(" vs usual", "") : "not enough history"} tone={against ? (against.change > 0.1 ? "danger" : against.change < -0.1 ? "success" : undefined) : undefined} />
        <Stat label="A usual month" value={s.usual === null ? "—" : usd(s.usual)} note={s.usual === null ? "no whole month yet" : `average of ${plural(s.usual_months, "whole month")}`} />
        <Stat label="Recurring charges" value={data.recurring.length ? `${usd(monthly)} a month` : "—"} note={data.recurring.length ? plural(data.recurring.length, "charge") : "none found yet"} />
      </Stats>

      <Block title="Money out by month" meta="from your bank feed">
        <p className="pn-muted pn-intro pn-fold-hide">Transfers between your own accounts are left out. If a card payment still shows, set it to “not spending”.</p>
        <Bars rows={totals.map(({ m, total }) => ({ label: month(m), value: total, text: usd(total), to: link({ month: m }) }))} />
        <DataTable className="pn-cats">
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
                <td className="pn-when"><Link to={link({ category: r.category, since: data.since })}>{r.category}</Link></td>
                {r.months.map((v, i) => (
                  <td key={data.months[i]} className="pn-num">
                    {v ? <Link to={link({ category: r.category, month: data.months[i] })}>{usd(v)}</Link> : <span className="pn-muted">—</span>}
                  </td>
                ))}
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
                  <td className="pn-body"><Link to={link({ payee: u.key })}>{u.example}</Link></td>
                  <td className="pn-when pn-muted">{u.n}× · {usd(u.total)}</td>
                  <td className="pn-when">
                    <CategoryPick categories={data.categories} value={u.suggested ?? "choose…"} onPick={(c) => set(u.key, c)} label={`Category for ${u.example}`} />
                    {u.suggested && <Button size="small" icon="tick" onClick={() => set(u.key, u.suggested!)}>Accept</Button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        </Block>
      )}

      <div className="pn-split">
        <Block title="Where it goes" meta="by payee" extra={
          <SegmentedControl size="small" value={by} onValueChange={setBy} options={[{ label: "Total", value: "total" }, { label: "Visits", value: "count" }]} />}>
          {payees.length === 0 ? <Empty>No purchases in this span.</Empty> : (
            <DataTable>
              <tbody>
                {payees.map((p) => (
                  <tr key={p.key}>
                    <td className="pn-body"><Link to={link({ payee: p.key, since: data.since })}>{p.name}</Link><div className="pn-muted pn-meta">{p.category}</div></td>
                    <td className="pn-num pn-muted">{count(p.n)}×</td>
                    <td className="pn-num pn-muted pn-col-avg">{usd(p.average)} each</td>
                    <td className="pn-num pn-strong">{usd(p.total)}</td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          )}
        </Block>

        <Block title="Recurring charges" meta={data.recurring.length ? `${usd(monthly)} a month` : undefined}>
          <p className="pn-muted pn-intro pn-fold-hide">The same payee about every month for about the same amount, at least three times. Weekly, yearly and varying charges are not looked for.</p>
          {data.recurring.length === 0 ? <Empty>None found.</Empty> : (
            <DataTable>
              <thead>
                <tr><th>Payee</th><th className="pn-num">Amount</th><th className="pn-col-last">Last</th><th>Next</th></tr>
              </thead>
              <tbody>
                {data.recurring.map((r) => (
                  <tr key={r.key}>
                    <td className="pn-body"><Link to={link({ payee: r.key })}>{r.name}</Link><div className="pn-muted pn-meta">{r.n}× · {r.category}</div></td>
                    <td className="pn-num pn-strong">{usd(r.amount)}</td>
                    <td className="pn-when pn-col-last">{day(r.last)}</td>
                    <td className="pn-when">{day(r.next)}</td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          )}
        </Block>
      </div>

      <div className="pn-split">
        <Block title="Which days" meta="average spent on a day of that name">
          <Bars rows={data.habits.weekday.map((w) => ({ label: w.day, value: w.average ?? 0, text: w.average === null ? "—" : usd(w.average), note: w.n ? `${w.n}×` : undefined }))} />
        </Block>
        <Block title="How big" meta={`${plural(data.habits.purchases, "purchase")}, ${usd(data.habits.total)}`}>
          <Bars rows={data.habits.sizes.map((z) => ({ label: z.label, value: z.total, text: usd(z.total), note: `${z.n}×` }))} />
        </Block>
      </div>

      <Paperwork />

      <p className="pn-muted pn-intro">
        Receipts: {data.receipts.found.toLocaleString()} found in {data.receipts.read.toLocaleString()} Gmail and Proton emails read so far{data.receipts.last && !data.receipts.last.ok && " (the last run did not finish)"}.
        Each line, with its receipt, is on the <Link to="/transactions">Transactions</Link> page.
      </p>
    </>
  );
}
