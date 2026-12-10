import { Fragment } from "react";
import { Link } from "react-router-dom";
import { parseBlocks, type Inline } from "../markdown";

/** An answer as plain React elements. Nothing here ever becomes raw HTML (see ../markdown.ts). */
export default function SafeMarkdown({ text, onCite }: { text: string; onCite: (id: string) => void }) {
  const inline = (parts: Inline[]) =>
    parts.map((p, i) => {
      switch (p.t) {
        case "text":
          return <Fragment key={i}>{p.s}</Fragment>;
        case "bold":
          return <strong key={i}>{p.s}</strong>;
        case "em":
          return <em key={i}>{p.s}</em>;
        case "code":
          return <code key={i}>{p.s}</code>;
        case "link":
          return <Link key={i} to={p.to}>{p.s}</Link>;
        case "cite":
          return (
            <button key={i} type="button" className="pn-cite" onClick={() => onCite(p.id)} title="Show where this came from">
              {p.id}
            </button>
          );
      }
    });
  return (
    <div className="pn-md">
      {parseBlocks(text).map((b, i) => {
        switch (b.t) {
          case "p":
            return <p key={i}>{inline(b.inline)}</p>;
          case "h":
            return <p key={i} className="pn-md-head">{inline(b.inline)}</p>;
          case "ul":
            return <ul key={i}>{b.items.map((it, j) => <li key={j}>{inline(it)}</li>)}</ul>;
          case "ol":
            return <ol key={i}>{b.items.map((it, j) => <li key={j}>{inline(it)}</li>)}</ol>;
          case "pre":
            return <pre key={i}>{b.s}</pre>;
          case "table":
            return (
              <div key={i} className="pn-md-table">
                <table className="bp6-html-table bp6-compact">
                  <thead>
                    <tr>{b.head.map((c, j) => <th key={j}>{inline(c)}</th>)}</tr>
                  </thead>
                  <tbody>
                    {b.rows.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k}>{inline(c)}</td>)}</tr>)}
                  </tbody>
                </table>
              </div>
            );
        }
      })}
    </div>
  );
}
