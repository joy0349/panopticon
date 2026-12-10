import {
  Button,
  Callout,
  Classes,
  HTMLTable,
  Intent,
  NonIdealState,
  OverlayToaster,
  Popover,
  Position,
  Spinner,
  Tag,
  type IconName,
  type Toaster,
} from "@blueprintjs/core";
import { Fragment } from "react";
import { Link } from "react-router-dom";

/*
  The portal's furniture. Pages are built from these so that spacing, type and colour stay one system:
  - PageHeader: the page's name (with a trail back for detail views), a muted line under it, and page actions.
  - Block: a titled part of a page. Flat: a rule and a title row, no box.
  - Panel: the one surface with a fill, for things that need a frame (a map, a preview, a chart canvas).
  - Stats / Stat: figures in a plain row.
  - DataTable: every table, at one density.
  - FilterBar: search and sort inline, everything else behind one Filters button, active filters as chips.
  - Loading / Failed / Empty: the three states a part of a page can be in instead of showing data.
  - notify: what happened after an action, as a toast.
*/

export interface Crumb {
  label: string;
  to: string;
}

/** The head of a page: its name, an optional trail back (for a detail view), a muted line, and actions on the whole page. */
export function PageHeader({ title, crumbs, meta, children }: { title: React.ReactNode; crumbs?: Crumb[]; meta?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <header className="pn-pagehead">
      <div className="pn-pagehead-text">
        {crumbs && crumbs.length > 0 && (
          <nav className="pn-trail" aria-label="Back to">
            {crumbs.map((c) => (
              <Fragment key={c.to}>
                <Link to={c.to}>{c.label}</Link>
                <span aria-hidden="true">/</span>
              </Fragment>
            ))}
          </nav>
        )}
        <h1 className="pn-title">{title}</h1>
        {meta && <div className="pn-pagehead-meta">{meta}</div>}
      </div>
      {children && <div className="pn-pagehead-actions">{children}</div>}
    </header>
  );
}

interface BlockProps {
  title: React.ReactNode;
  /** muted words after the title: a count, a date range, when it was updated */
  meta?: React.ReactNode;
  /** controls for this block, on the right of the title */
  extra?: React.ReactNode;
  className?: string;
  id?: string;
  children: React.ReactNode;
  /** @deprecated blocks no longer carry icons */
  icon?: IconName;
  /** @deprecated blocks are flat; content sets its own spacing */
  padded?: boolean;
}

/** A titled part of a page: a rule, a title row, then the content. Tables run the full width. */
export function Block({ title, meta, extra, className, id, children }: BlockProps) {
  return (
    <section className={`pn-block${className ? ` ${className}` : ""}`} id={id}>
      <div className="pn-block-head">
        <h2 className="pn-block-title">{title}</h2>
        {meta != null && meta !== false && <span className="pn-block-meta">{meta}</span>}
        {extra && <div className="pn-block-extra">{extra}</div>}
      </div>
      <div className="pn-block-body">{children}</div>
    </section>
  );
}

/** A framed surface, for what needs an edge to sit in: a map, a document preview, a chart canvas. */
export function Panel({ className, children, ...rest }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={`pn-panel${className ? ` ${className}` : ""}`} {...rest}>
      {children}
    </div>
  );
}

/** Figures side by side, without boxes. */
export function Stats({ children, className }: { children: React.ReactNode; className?: string }) {
  return <dl className={`pn-stats${className ? ` ${className}` : ""}`}>{children}</dl>;
}

/** One figure: what it is, its value, and optionally how it compares or where it leads. */
export function Stat({ label, value, note, to, tone }: { label: React.ReactNode; value: React.ReactNode; note?: React.ReactNode; to?: string; tone?: "danger" | "success" }) {
  const body = (
    <>
      <dt>{label}</dt>
      <dd className={tone ? `pn-tone-${tone}` : undefined}>{value}</dd>
      {note != null && <dd className="pn-stat-note">{note}</dd>}
    </>
  );
  return to ? (
    <Link to={to} className="pn-stat pn-stat-link">
      {body}
    </Link>
  ) : (
    <div className="pn-stat">{body}</div>
  );
}

/** Every table: compact, ruled, sticky head; wide ones scroll sideways by themselves. */
export function DataTable({ className, interactive, children, ...rest }: React.TableHTMLAttributes<HTMLTableElement> & { interactive?: boolean }) {
  return (
    <div className="pn-table-wrap">
      <HTMLTable compact interactive={interactive} className={`pn-table${className ? ` ${className}` : ""}`} {...rest}>
        {children}
      </HTMLTable>
    </div>
  );
}

export interface ActiveFilter {
  key: string;
  label: React.ReactNode;
  clear: () => void;
}

/**
 * Search and sort stay in the row; the rest of the filters sit behind one button,
 * and whichever are set show as chips under it, each with its own way out.
 */
export function FilterBar({ search, sort, filters, active = [], onReset, children, oneLine }: {
  search?: React.ReactNode;
  sort?: React.ReactNode;
  filters?: React.ReactNode;
  active?: ActiveFilter[];
  onReset?: () => void;
  children?: React.ReactNode;
  /** keep everything on one row; the last item gives way first */
  oneLine?: boolean;
}) {
  return (
    <div className={oneLine ? "pn-filterbar pn-one-line" : "pn-filterbar"}>
      <div className="pn-filterbar-row">
        {search}
        {sort}
        {filters && (
          <Popover content={<div className="pn-filterpop">{filters}</div>} placement="bottom-start">
            <Button icon="filter" endIcon="caret-down" text="Filters" variant="outlined"
              intent={active.length ? Intent.PRIMARY : Intent.NONE} aria-label={`Filters, ${active.length} set`}>
            </Button>
          </Popover>
        )}
        {children}
      </div>
      {active.length > 0 && (
        <div className="pn-chips">
          {active.map((f) => (
            <Tag key={f.key} round onRemove={f.clear}>
              {f.label}
            </Tag>
          ))}
          {onReset && active.length > 1 && <Button variant="minimal" size="small" text="Clear all" onClick={onReset} />}
        </div>
      )}
    </div>
  );
}

/** Waiting for data. */
export function Loading({ label }: { label?: string }) {
  return (
    <div className="pn-state">
      <Spinner size={20} />
      {label && <span className={Classes.TEXT_MUTED}>{label}</span>}
    </div>
  );
}

/** A part of the page that could not load. `inline` keeps the rest of the page in view. */
export function Failed({ error, title = "Could not load this", retry, inline }: { error: unknown; title?: string; retry?: () => void; inline?: boolean }) {
  const message = errorText(error);
  if (inline) {
    return (
      <Callout intent={Intent.DANGER} icon="error" title={title} className="pn-failed">
        {message}
        {retry && <div><Button size="small" text="Try again" onClick={retry} /></div>}
      </Callout>
    );
  }
  return <NonIdealState icon="error" title={title} description={message} action={retry ? <Button text="Try again" onClick={retry} /> : undefined} />;
}

/** Nothing to show, said plainly. */
export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="pn-empty">{children}</p>;
}

export function errorText(e: unknown): string {
  if (e instanceof Error) return e.message;
  return String(e);
}

let toaster: Promise<Toaster> | null = null;

/** Tell the person how an action went. Failures stay until dismissed; the rest go by themselves. */
export async function notify(message: React.ReactNode, intent: Intent = Intent.NONE) {
  toaster ??= OverlayToaster.create({ position: Position.BOTTOM, maxToasts: 4 });
  (await toaster).show({ message, intent, timeout: intent === Intent.DANGER ? 0 : 4000, icon: intent === Intent.DANGER ? "error" : undefined });
}

/** For `.catch()`: show what failed as a toast. */
export const failed = (what: string) => (e: unknown) => notify(`${what}: ${errorText(e)}`, Intent.DANGER);
