import { AnchorButton, Button, FormGroup, HTMLSelect, InputGroup, Intent, Tag } from "@blueprintjs/core";
import { Fragment, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { send } from "../api";
import CategoryPick from "../components/CategoryPick";
import { ActiveFilter, DataTable, Empty, Failed, FilterBar, Loading, PageHeader, failed } from "../components/ui";
import { clock, count, day, monthYear, plural, usd } from "../format";
import { useDebounced, useLoad } from "../useLoad";

interface Receipt {
  id: number;
  day: string;
  merchant: string;
  total: number;
  items: string[];
  subject: string | null;
}
interface Row {
  txn_key: string;
  source: "bank" | "receipt";
  local_date: string;
  timestamp_utc: string | null;
  amount: number;
  payee: string | null;
  description: string | null;
  account: string | null;
  category: string | null;
  category_source: string | null;
  suggested: string | null;
  key: string;
  kind: string;
  pending: boolean;
  receipt: Receipt | null;
  receipt_id?: number;
}
interface Page {
  available: boolean;
  count: number;
  offset: number;
  rows: Row[];
  spent: number;
  income: number;
  categories: string[];
  accounts: { id: string; label: string }[];
  kinds: string[];
  receipt_only: number;
}
interface Brief {
  txn_key: string;
  local_date: string;
  amount: number;
  payee: string | null;
  description: string | null;
  account: string | null;
  category: string | null;
}
interface Detail {
  transfer: Brief | null;
  refund_of: Brief | null;
  refunded_by: Brief | null;
  receipt: Receipt | null;
  amazon: { order_id: string; day: string; total: number; items: { title: string; qty: number; total: number }[] }[];
  posted_utc: string | null;
  mcc: string | null;
}

const LIMIT = 100;
const SORTS: [string, string, string][] = [["newest", "date", "desc"], ["oldest", "date", "asc"], ["largest", "amount", "desc"], ["smallest", "amount", "asc"]];
const KIND_LABEL: Record<string, string> = { spending: "Spending", refunded: "Refunded", "not spending": "Not spending", transfer: "Transfer", investment: "Investment", income: "Money in", receipt: "Receipt only" };
const WHY: Record<string, string> = { you: "set by you", override: "your override file", "merchant code": "the bank's merchant code", rule: "a payee rule", none: "nothing matched" };

/** Time of day, when the bank gave one (many lines carry only a date, stored as midnight UTC). */
const timeOf = (ts: string | null) => (ts && !ts.includes("T00:00:00") ? clock(ts) : null);

/** What the line is, in a column of its own so the tags line up. A plain posted purchase has none. */
function Kind({ row }: { row: Row }) {
  if (row.kind === "spending" && !row.pending) return null;
  return (
    <div className="pn-kinds">
      {row.kind !== "spending" && <Tag minimal round intent={row.kind === "income" ? Intent.SUCCESS : row.kind === "receipt" ? Intent.PRIMARY : Intent.NONE}>{KIND_LABEL[row.kind] ?? row.kind}</Tag>}
      {row.pending && <Tag minimal round>Pending</Tag>}
    </div>
  );
}

function Other({ what, o }: { what: string; o: Brief }) {
  return (
    <div>
      <span className="pn-muted">{what}: </span>
      <Link to={`/timeline?date=${o.local_date}`}>{day(o.local_date)}</Link> · {o.payee || o.description} · {usd(o.amount)}{o.account && <span className="pn-muted"> · {o.account}</span>}
    </div>
  );
}

/** What is known about one line: asked for only when it is opened. */
function More({ row }: { row: Row }) {
  const { data, error } = useLoad<Detail>(row.source === "bank" ? `/api/transactions/${encodeURIComponent(row.txn_key)}` : null);
  const r = data?.receipt ?? row.receipt;
  return (
    <div className="pn-txn-more">
      <div>
        <span className="pn-muted">Day: </span><Link to={`/timeline?date=${row.local_date}`}>{day(row.local_date, { weekday: true })}</Link>
        {row.timestamp_utc && timeOf(row.timestamp_utc) && <> · {timeOf(row.timestamp_utc)}</>}
        {data?.posted_utc && <span className="pn-muted"> · posted {day(data.posted_utc)}</span>}
      </div>
      {row.account && <div><span className="pn-muted">Account: </span>{row.account}</div>}
      {row.source === "bank" && (
        <div>
          <span className="pn-muted">Category: </span>{row.category}{row.category_source && <span className="pn-muted"> · from {WHY[row.category_source] ?? row.category_source}</span>}
          {row.suggested && <span className="pn-muted"> · the model proposes {row.suggested}</span>}
        </div>
      )}
      {data?.mcc && <div><span className="pn-muted">Merchant code: </span>{data.mcc}</div>}
      {row.description && row.description !== row.payee && <div><span className="pn-muted">Bank wording: </span>{row.description}</div>}
      {error != null && <div className="pn-muted">Could not load the rest.</div>}
      {data?.transfer && <Other what="Other side of the transfer" o={data.transfer} />}
      {data?.refunded_by && <Other what="Paid back by" o={data.refunded_by} />}
      {data?.refund_of && <Other what="Pays back" o={data.refund_of} />}
      {r && (
        <div>
          <span className="pn-muted">Receipt: </span>{r.merchant} · {usd(r.total)} · {day(r.day)}
          {r.items.length > 0 && <div className="pn-muted pn-meta">{r.items.join(", ")}</div>}
          {r.subject && <div className="pn-muted pn-meta">Email: {r.subject}</div>}
        </div>
      )}
      {data?.amazon.map((o) => (
        <div key={o.order_id}>
          <span className="pn-muted">Amazon order {o.order_id}</span> · {day(o.day)} · {usd(o.total)}
          <div className="pn-muted pn-meta">{o.items.map((i) => `${i.qty > 1 ? `${i.qty}× ` : ""}${i.title}`).join("; ")}</div>
        </div>
      ))}
    </div>
  );
}

/** A number box that changes the address when it is left, not on every key. */
function Amount({ value, onCommit, label }: { value: string; onCommit: (v: string) => void; label: string }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  return <InputGroup type="number" min={0} value={text} onValueChange={setText} onBlur={() => onCommit(text)} onKeyDown={(e) => e.key === "Enter" && onCommit(text)} aria-label={label} placeholder="$" />;
}

export default function TransactionsPage() {
  const [params, setParams] = useSearchParams();
  const [open, setOpen] = useState<string | null>(null);
  const get = (k: string) => params.get(k) ?? "";
  const set = (changes: Record<string, string | null>, keepPage = false) => {
    const next = new URLSearchParams(params);
    if (!keepPage) next.delete("page");
    for (const [k, v] of Object.entries(changes)) (v === null || v === "" ? next.delete(k) : next.set(k, v));
    setParams(next, { replace: true });
  };

  const [text, setText] = useState(get("q"));
  const asked = useDebounced(text, 300);
  useEffect(() => { if (asked !== get("q")) set({ q: asked }); }, [asked]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => setText(get("q")), [params.get("q")]); // eslint-disable-line react-hooks/exhaustive-deps

  const query = new URLSearchParams(params);
  query.delete("page");
  const offset = Math.max(0, (Number(get("page")) || 0)) * LIMIT;
  const { data, error, reload } = useLoad<Page>(`/api/transactions?${query}&offset=${offset}&limit=${LIMIT}`);

  const save = (payee: string, category: string | null) =>
    send("POST", "/api/spending/category", { payee, category }).then(reload).catch(failed("Could not save that"));
  const dismiss = (id: number) => send("POST", "/api/spending/receipt/dismiss", { id }).then(reload).catch(failed("Could not save that"));

  if (!data) return error ? <Failed error={error} title="Transactions unavailable" retry={reload} /> : <Loading />;

  const sort = SORTS.find(([, s, d]) => s === (get("sort") || "date") && d === (get("dir") || "desc")) ?? SORTS[0];
  const account = (id: string) => data.accounts.find((a) => a.id === id)?.label ?? id;
  const active: ActiveFilter[] = [
    get("month") && { key: "month", label: monthYear(get("month"), true), clear: () => set({ month: null }) },
    get("since") && { key: "since", label: `from ${day(get("since"))}`, clear: () => set({ since: null }) },
    get("until") && { key: "until", label: `to ${day(get("until"))}`, clear: () => set({ until: null }) },
    get("category") && { key: "category", label: get("category"), clear: () => set({ category: null }) },
    get("account") && { key: "account", label: account(get("account")), clear: () => set({ account: null }) },
    get("kind") && { key: "kind", label: get("kind").split(",").map((k) => KIND_LABEL[k] ?? k).join(", "), clear: () => set({ kind: null }) },
    get("source") && get("source") !== "both" && { key: "source", label: get("source") === "bank" ? "Bank lines only" : "Receipts only", clear: () => set({ source: null }) },
    get("receipt") && { key: "receipt", label: get("receipt") === "with" ? "Has a receipt" : "No receipt", clear: () => set({ receipt: null }) },
    get("min") && { key: "min", label: `at least ${usd(Number(get("min")))}`, clear: () => set({ min: null }) },
    get("max") && { key: "max", label: `at most ${usd(Number(get("max")))}`, clear: () => set({ max: null }) },
    get("payee") && { key: "payee", label: `payee: ${get("payee")}`, clear: () => set({ payee: null }) },
  ].filter(Boolean) as ActiveFilter[];

  const pages = Math.max(1, Math.ceil(data.count / LIMIT));
  const page = Math.floor(data.offset / LIMIT);
  const csv = `/api/transactions.csv?${query}`;

  return (
    <>
      <PageHeader title="Transactions" meta={`${count(data.count)} lines`}>
        <AnchorButton size="small" icon="download" text="CSV" href={csv} download="transactions.csv" />
      </PageHeader>
      <p className="pn-muted pn-intro">
        <span className="pn-fold-hide">Every line from your bank feed, with its receipt when one was found, and receipts with no bank line yet (tagged “Receipt only”; they count in no total). </span>
        In this selection: spent {usd(data.spent)}, money in {usd(data.income)}. Totals by month and habits are on <Link to="/spending">Spending</Link>.
      </p>

      <FilterBar
        search={<InputGroup leftIcon="search" value={text} onValueChange={setText} placeholder="Payee, wording, category, account or receipt" aria-label="Search transactions" className="pn-search-input" />}
        sort={
          <HTMLSelect aria-label="Sort" value={sort[0]} onChange={(e) => { const s = SORTS.find(([n]) => n === e.currentTarget.value)!; set({ sort: s[1] === "date" ? null : s[1], dir: s[2] === "desc" ? null : s[2] }); }}>
            {SORTS.map(([n]) => <option key={n} value={n}>{n[0].toUpperCase() + n.slice(1)}</option>)}
          </HTMLSelect>
        }
        active={active}
        onReset={() => setParams(get("q") ? { q: get("q") } : {}, { replace: true })}
        filters={
          <>
            <FormGroup label="From" labelFor="tx-since"><InputGroup id="tx-since" type="date" value={get("since")} onValueChange={(v) => set({ since: v, month: null })} /></FormGroup>
            <FormGroup label="To" labelFor="tx-until"><InputGroup id="tx-until" type="date" value={get("until")} onValueChange={(v) => set({ until: v, month: null })} /></FormGroup>
            <FormGroup label="Category">
              <HTMLSelect aria-label="Category" value={get("category")} onChange={(e) => set({ category: e.currentTarget.value })}>
                <option value="">Any</option>
                {data.categories.map((c) => <option key={c} value={c}>{c}</option>)}
                <option value="uncategorized">uncategorized</option>
              </HTMLSelect>
            </FormGroup>
            <FormGroup label="Account">
              <HTMLSelect aria-label="Account" value={get("account")} onChange={(e) => set({ account: e.currentTarget.value })}>
                <option value="">Any</option>
                {data.accounts.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
              </HTMLSelect>
            </FormGroup>
            <FormGroup label="Kind">
              <HTMLSelect aria-label="Kind" value={get("kind")} onChange={(e) => set({ kind: e.currentTarget.value })}>
                <option value="">All</option>
                <option value="spending">Spending</option>
                <option value="income">Money in</option>
                <option value="transfer">Transfers</option>
                <option value="spending,refunded,not spending">Anything paid out</option>
                {data.kinds.filter((k) => !["spending", "income", "transfer"].includes(k)).map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
              </HTMLSelect>
            </FormGroup>
            <FormGroup label="Source">
              <HTMLSelect aria-label="Source" value={get("source") || "both"} onChange={(e) => set({ source: e.currentTarget.value === "both" ? null : e.currentTarget.value })}>
                <option value="both">Bank lines and receipts</option>
                <option value="bank">Bank lines only</option>
                <option value="receipt">Receipts without a bank line</option>
              </HTMLSelect>
            </FormGroup>
            <FormGroup label="Receipt">
              <HTMLSelect aria-label="Receipt" value={get("receipt")} onChange={(e) => set({ receipt: e.currentTarget.value })}>
                <option value="">Either</option>
                <option value="with">Has a receipt</option>
                <option value="without">No receipt</option>
              </HTMLSelect>
            </FormGroup>
            <FormGroup label="At least"><Amount value={get("min")} onCommit={(v) => set({ min: v })} label="Smallest amount" /></FormGroup>
            <FormGroup label="At most"><Amount value={get("max")} onCommit={(v) => set({ max: v })} label="Largest amount" /></FormGroup>
          </>
        }
      />

      {!data.available && <p className="pn-muted pn-intro">The analytics tables are being rebuilt; bank lines are missing for the moment.</p>}
      {data.rows.length === 0 ? <Empty>Nothing matches.</Empty> : (
        <DataTable className="pn-txn">
          <thead>
            <tr><th /><th>Date</th><th>Payee</th><th className="pn-col-type">Type</th><th className="pn-col-account">Account</th><th className="pn-num">Amount</th><th>Category</th></tr>
          </thead>
          <tbody>
            {data.rows.map((t) => {
              const on = open === t.txn_key;
              const items = t.receipt?.items ?? [];
              return (
                <Fragment key={t.txn_key}>
                  <tr className={t.kind === "transfer" || t.kind === "investment" ? "pn-dim" : undefined}>
                    <td><Button size="small" variant="minimal" icon={on ? "chevron-down" : "chevron-right"} aria-expanded={on} aria-label="Details" onClick={() => setOpen(on ? null : t.txn_key)} /></td>
                    <td className="pn-when">{day(t.local_date)}{timeOf(t.timestamp_utc) && <div className="pn-muted pn-meta pn-col-time">{timeOf(t.timestamp_utc)}</div>}</td>
                    <td className="pn-body">
                      {t.payee || t.description}
                      {t.source === "receipt" && t.description && <div className="pn-muted pn-meta">{t.description}</div>}
                      {t.source === "bank" && t.receipt && (
                        <div className="pn-muted pn-meta">
                          receipt: {t.receipt.merchant}{items.length > 0 && ` — ${items.join(", ")}`}
                          <Button size="small" variant="minimal" icon="cross" aria-label="This is not a receipt" title="Not a receipt" onClick={() => dismiss(t.receipt!.id)} />
                        </div>
                      )}
                    </td>
                    <td className="pn-col-type"><Kind row={t} /></td>
                    <td className="pn-when pn-muted pn-col-account">{t.account ?? "—"}</td>
                    <td className="pn-num">{usd(t.amount)}</td>
                    <td className="pn-when">
                      {t.source === "receipt" ? (
                        <Button size="small" variant="minimal" icon="cross" text="Not a receipt" onClick={() => dismiss(t.receipt_id!)} />
                      ) : t.kind === "transfer" || t.kind === "investment" || t.kind === "income" ? (
                        <span className="pn-muted">—</span>
                      ) : (
                        <>
                          <CategoryPick categories={data.categories} value={t.category ?? "uncategorized"} onPick={(c) => save(t.key, c)} label={`Category for ${t.payee || t.description}`} />
                          {t.category_source === "you" && (
                            <Button size="small" variant="minimal" icon="undo" aria-label="Undo your category" title="Undo your category" onClick={() => save(t.key, null)} />
                          )}
                        </>
                      )}
                    </td>
                  </tr>
                  {on && (
                    <tr>
                      <td />
                      <td colSpan={6}><More row={t} /></td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </DataTable>
      )}

      {pages > 1 && (
        <div className="pn-pager">
          <Button size="small" icon="chevron-left" disabled={page === 0} onClick={() => set({ page: page - 1 ? String(page - 1) : null }, true)}>Previous</Button>
          <span className="pn-muted pn-meta">{count(data.offset + 1)}–{count(Math.min(data.count, data.offset + LIMIT))} of {plural(data.count, "line")}</span>
          <Button size="small" endIcon="chevron-right" disabled={page + 1 >= pages} onClick={() => set({ page: String(page + 1) }, true)}>Next</Button>
        </div>
      )}
    </>
  );
}
