import { Button, Callout, HTMLSelect, Intent, Spinner, TextArea } from "@blueprintjs/core";
import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { send, type AskStatus, type AskStep, type AskThread, type AskThreadBrief, type AskTurn } from "../api";
import SafeMarkdown from "../components/SafeMarkdown";
import { Failed, Loading, PageHeader, errorText, failed } from "../components/ui";
import { useLoad } from "../useLoad";

const EXAMPLES = [
  "How many texts did I send each month this year?",
  "When did I last hear from my landlord, and what did they say?",
  "Which weeks this fall did I sleep under 6 hours a night?",
  "What did I spend on dining last month, compared with the month before?",
];
const active = (t: AskTurn) => t.state === "waiting" || t.state === "running";
const SHOWN_ROWS = 100;

/** The model's arguments in a few words, for the one-line summary of a step. */
function argText(step: AskStep): string {
  const a = step.args;
  const text = (v: unknown) => (typeof v === "string" ? v : Array.isArray(v) ? v.join(", ") : "");
  const line =
    step.tool === "sql" ? `${text(a.db)}: ${text(a.query)}` :
    step.tool === "search" ? [text(a.query), text(a.words), text(a.people)].filter(Boolean).join(" · ") :
    step.tool === "read" ? text(a.ref) :
    text(a.name) || text(a.date);
  return line.length > 110 ? line.slice(0, 110) + "…" : line;
}

/** Open what holds a citation and bring it into view. */
function showCitation(turn: number, id: string) {
  const el = document.getElementById(`ask-${turn}-${id}`);
  if (!el) return;
  for (let e: HTMLElement | null = el; e; e = e.parentElement) if (e instanceof HTMLDetailsElement) e.open = true;
  el.scrollIntoView({ block: "center", behavior: "smooth" });
}

function ResultTable({ columns, rows, truncated }: { columns: string[]; rows: unknown[][]; truncated?: boolean }) {
  return (
    <div className="pn-md-table">
      <table className="bp6-html-table bp6-compact">
        <thead>
          <tr>{columns.map((c, i) => <th key={i}>{c}</th>)}</tr>
        </thead>
        <tbody>
          {rows.slice(0, SHOWN_ROWS).map((r, i) => (
            <tr key={i}>{r.map((v, j) => <td key={j}>{String(v ?? "").slice(0, 200)}</td>)}</tr>
          ))}
        </tbody>
      </table>
      {(rows.length > SHOWN_ROWS || truncated) && <p className="pn-muted pn-meta">Showing the first {Math.min(rows.length, SHOWN_ROWS)} rows{truncated ? " of more" : ""}.</p>}
    </div>
  );
}

function Step({ step, turn }: { step: AskStep; turn: number }) {
  const d = step.detail;
  return (
    <li>
      <details id={d?.id ? `ask-${turn}-${d.id}` : undefined} className="pn-step">
        <summary>
          {d?.id && <span className="pn-muted">[{d.id}] </span>}
          <strong>{step.tool}</strong> <span className="pn-muted">{argText(step)}</span>
          {" · "}
          <span className={step.ok ? undefined : "pn-failed"}>{step.summary}</span>
          <span className="pn-muted"> · {step.seconds}s</span>
        </summary>
        {/* plain text on purpose: a query, a record or a search can repeat what other people wrote */}
        {d?.query && <pre className="pn-pre">{d.query}</pre>}
        {d?.columns && d.rows && <ResultTable columns={d.columns} rows={d.rows} truncated={d.truncated} />}
        {d?.plan && (
          <p className="pn-muted pn-meta">
            searched {[...(d.plan.words ?? []), ...(d.plan.people ?? [])].join(", ") || "by meaning"}
            {d.plan.from || d.plan.to ? ` · ${d.plan.from ?? "…"} to ${d.plan.to ?? "…"}` : ""} · {(d.plan.sources ?? []).join(", ")}
            {d.records?.length ? ` · gave the model ${d.records.join(", ")}` : ""}
          </p>
        )}
        {d?.text && <pre className="pn-pre">{d.text}</pre>}
      </details>
    </li>
  );
}

function Turn({ turn }: { turn: AskTurn }) {
  const records = Object.entries(turn.records ?? {});
  const working = active(turn);
  return (
    <article className="pn-answer">
      <h2 className="pn-answer-q">{turn.question}</h2>
      {turn.steps.length > 0 && (
        <details className="pn-details" open={working}>
          <summary className="pn-muted">
            {turn.steps.length} step{turn.steps.length === 1 ? "" : "s"} it took
          </summary>
          <ol className="pn-steps">
            {turn.steps.map((s, i) => <Step key={i} step={s} turn={turn.n} />)}
          </ol>
        </details>
      )}
      {working && (
        <div className="pn-row pn-muted pn-gap-above">
          <Spinner size={14} />
          <span>
            {turn.state === "waiting"
              ? `Waiting for the model${turn.ahead ? `, ${turn.ahead} ahead` : ""}`
              : turn.steps.length ? "Working on it" : "Reading your question"}
            … {turn.seconds}s
          </span>
        </div>
      )}
      {turn.state === "interrupted" && <Callout intent={Intent.WARNING}>{turn.error ?? "This question was interrupted."} Ask it again.</Callout>}
      {turn.state === "error" && <Callout intent={Intent.DANGER}>{turn.error ?? "Something went wrong."}</Callout>}
      {turn.answer && <SafeMarkdown text={turn.answer} onCite={(id) => showCitation(turn.n, id)} />}
      {turn.state === "done" && <p className="pn-muted pn-meta">{turn.model ? `${turn.model}, ` : ""}took {turn.seconds}s. Check the steps and records: the model can be wrong.</p>}
      {records.length > 0 && (
        <details className="pn-details">
          <summary className="pn-muted">{records.length} records it found</summary>
          <ol className="pn-records">
            {records.map(([id, r]) => (
              <li key={id} id={`ask-${turn.n}-${id}`}>
                <span className="pn-muted">[{id}] {r.kind}</span> · {r.link && r.when ? <Link to={r.link}>{r.when}</Link> : r.when} <strong>{r.title}</strong>
                <div className="pn-muted">{r.text}</div>
              </li>
            ))}
          </ol>
        </details>
      )}
    </article>
  );
}

export default function AskPage() {
  const status = useLoad<AskStatus>("/api/ask");
  const list = useLoad<{ threads: AskThreadBrief[] }>("/api/ask/threads");
  const [selected, setSelected] = useState<string | null>(null);
  const thread = useLoad<AskThread>(selected ? `/api/ask/threads/${selected}` : null);
  const handed = (useLocation().state as { question?: string } | null)?.question;
  const [question, setQuestion] = useState(handed ?? "");
  const [chosen, setChosen] = useState<string | null>(() => localStorage.getItem("pn-ask-model"));
  useEffect(() => {
    if (handed) {
      setQuestion(handed);
      setSelected(null); // a question from Ctrl+K or a link starts a new conversation
    }
  }, [handed]);

  const turns = thread.data && thread.data.id === selected ? thread.data.turns : [];
  const busy = turns.some(active);
  const reloadThread = thread.reload;
  const reloadList = list.reload;
  useEffect(() => {
    if (!busy) {
      reloadList();
      return;
    }
    const timer = setInterval(reloadThread, 2000);
    return () => clearInterval(timer);
  }, [busy, reloadThread, reloadList]);

  const models = status.data?.models ?? [];
  const model = chosen && models.includes(chosen) ? chosen : (models[0] ?? undefined);
  const ask = () => {
    const q = question.trim();
    if (q.length < 3 || busy) return;
    const body = { question: q, model };
    (selected ? send<AskThread>("POST", `/api/ask/threads/${selected}`, body) : send<AskThread>("POST", "/api/ask/threads", body))
      .then((t) => {
        setQuestion("");
        if (t) {
          thread.setData(t);
          setSelected(t.id);
        }
        reloadList();
        status.reload();
      })
      .catch(failed("Could not send the question"));
  };
  const forget = (id: string) =>
    send("DELETE", `/api/ask/threads/${id}`)
      .then(() => {
        if (selected === id) setSelected(null);
        reloadList();
      })
      .catch(failed("Could not delete the conversation"));

  if (!status.data) return status.error ? <Failed error={status.error} title="Ask unavailable" retry={status.reload} /> : <Loading />;
  const threads = list.data?.threads ?? [];
  return (
    <div className="pn-ask">
      <aside className="pn-ask-list" aria-label="Conversations">
        <Button fill icon="plus" text="New question" onClick={() => { setSelected(null); setQuestion(""); }} disabled={!selected && !question && !turns.length} />
        <ul>
          {threads.map((t) => (
            <li key={t.id} className={t.id === selected ? "is-on" : undefined}>
              <button type="button" className="pn-ask-pick" onClick={() => setSelected(t.id)} title={t.title}>
                {(t.state === "waiting" || t.state === "running") && <Spinner size={10} />} {t.title}
              </button>
              <Button variant="minimal" size="small" icon="trash" aria-label={`Delete “${t.title}”`} onClick={() => forget(t.id)} />
            </li>
          ))}
        </ul>
        {!threads.length && <p className="pn-muted pn-meta">Conversations are kept here.</p>}
      </aside>
      <section className="pn-ask-main">
        <PageHeader title="Ask" meta={`Answered by ${model ?? status.data.model} on your own server, with tools.`} />
        <p className="pn-muted pn-intro">
          It searches your records and runs read-only queries, step by step, so counts and totals come from the data rather than a sample. Expect a few minutes: the model is
          slow and shared. Every step, query and record is kept under the answer so you can check it.
        </p>
        {status.error ? <Callout intent={Intent.DANGER} className="pn-gap-below">{errorText(status.error)}</Callout> : null}
        {status.data.available && !status.data.sql && (
          <Callout intent={Intent.WARNING} className="pn-gap-below">Counting and totals need database access that is not set up (ASK_PG_DSN); searching still works.</Callout>
        )}
        {selected && thread.data?.id !== selected && !thread.error ? <Loading /> : null}
        {selected && Boolean(thread.error) && <Failed inline error={thread.error} title="Could not load this conversation" retry={thread.reload} />}
        {turns.map((t) => <Turn key={t.n} turn={t} />)}
        <div className="pn-gap-above">
          <TextArea
            fill
            autoResize
            value={question}
            maxLength={2000}
            aria-label="Question"
            placeholder={selected ? "Ask a follow-up…" : "e.g. How many texts did I send each month this year?"}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                ask();
              }
            }}
          />
        </div>
        <div className="pn-row pn-gap-above">
          {models.length > 1 && (
            <HTMLSelect
              value={model}
              aria-label="Model"
              options={models.map((m) => ({ value: m, label: status.data?.notes?.[m] ? `${m} (${status.data.notes[m]})` : m }))}
              onChange={(e) => {
                setChosen(e.target.value);
                localStorage.setItem("pn-ask-model", e.target.value);
              }}
            />
          )}
          <Button intent={Intent.PRIMARY} icon="chat" text="Ask" disabled={!status.data.available || question.trim().length < 3 || busy} onClick={ask} />
          {busy && <span className="pn-muted">Still answering the last question.</span>}
          {!status.data.available && <span className="pn-failed">No model key is configured</span>}
        </div>
        {!question && !selected && (
          <div className="pn-row pn-gap-above">
            <span className="pn-muted">Try</span>
            {EXAMPLES.map((e) => <Button key={e} size="small" variant="outlined" text={e} onClick={() => setQuestion(e)} />)}
          </div>
        )}
      </section>
    </div>
  );
}
