/** A small, safe subset of markdown for Ask's answers.
 *
 * An answer can repeat what other people wrote, so it is never turned into HTML: this only builds a
 * tree of plain pieces that the page renders as React elements (text is escaped by React). Raw HTML
 * is therefore shown as text, images are dropped to their description, and a link is kept only when it
 * points inside this site (a path starting with one slash). Citations like [r3] and [q1] become their
 * own piece so the page can jump to the record or query they name. */

export type Inline =
  | { t: "text"; s: string }
  | { t: "bold" | "em" | "code"; s: string }
  | { t: "cite"; id: string }
  | { t: "link"; s: string; to: string };

export type Block =
  | { t: "p"; inline: Inline[] }
  | { t: "h"; level: number; inline: Inline[] }
  | { t: "ul" | "ol"; items: Inline[][] }
  | { t: "pre"; s: string }
  | { t: "table"; head: Inline[][]; rows: Inline[][][] };

/** A path inside this site, or null. Rules out other sites, other schemes, "//host" and backslash tricks. */
export function safePath(href: string): string | null {
  return /^\/(?![/\\])[^\s\\]*$/.test(href) ? href : null;
}

const TOKEN = /(!?)\[([^\]]*)\]\(([^)\s]*)\)|\[([rq]\d+)\]|`([^`]+)`|\*\*([^*]+)\*\*|(?<![\w*])\*([^*\s][^*]*?)\*(?![\w*])/g;

export function parseInline(s: string): Inline[] {
  const out: Inline[] = [];
  let last = 0;
  const text = (t: string) => {
    if (t) out.push({ t: "text", s: t });
  };
  for (const m of s.matchAll(TOKEN)) {
    text(s.slice(last, m.index));
    last = m.index + m[0].length;
    if (m[3] !== undefined) {
      // [text](url): an image keeps only its description; a link only if it stays on this site
      const to = m[1] ? null : safePath(m[3]);
      if (to) out.push({ t: "link", s: m[2] || m[3], to });
      else text(m[2]);
    } else if (m[4]) out.push({ t: "cite", id: m[4] });
    else if (m[5]) out.push({ t: "code", s: m[5] });
    else if (m[6]) out.push({ t: "bold", s: m[6] });
    else if (m[7]) out.push({ t: "em", s: m[7] });
  }
  text(s.slice(last));
  return out;
}

const SEPARATOR = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
const LIST = /^\s*([-*+]|\d+[.)])\s+(.*)$/;
const HEADING = /^(#{1,4})\s+(.*?)\s*#*\s*$/;

function cells(line: string): string[] {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

const startsBlock = (line: string, next?: string) =>
  /^```/.test(line) || HEADING.test(line) || LIST.test(line) || (line.trim().startsWith("|") && next !== undefined && SEPARATOR.test(next));

export function parseBlocks(text: string): Block[] {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const out: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
    } else if (/^```/.test(line)) {
      const body: string[] = [];
      for (i++; i < lines.length && !/^```/.test(lines[i]); i++) body.push(lines[i]);
      i++;
      out.push({ t: "pre", s: body.join("\n") });
    } else if (HEADING.test(line)) {
      const m = HEADING.exec(line)!;
      out.push({ t: "h", level: m[1].length, inline: parseInline(m[2]) });
      i++;
    } else if (line.trim().startsWith("|") && i + 1 < lines.length && SEPARATOR.test(lines[i + 1])) {
      const head = cells(line).map(parseInline);
      const rows: Inline[][][] = [];
      for (i += 2; i < lines.length && lines[i].trim().startsWith("|"); i++) rows.push(cells(lines[i]).map(parseInline));
      out.push({ t: "table", head, rows });
    } else if (LIST.test(line)) {
      const ordered = /^\s*\d/.test(line);
      const items: Inline[][] = [];
      for (; i < lines.length && LIST.test(lines[i]); i++) items.push(parseInline(LIST.exec(lines[i])![2]));
      out.push({ t: ordered ? "ol" : "ul", items });
    } else {
      const para: string[] = [];
      for (; i < lines.length && lines[i].trim() && !(para.length && startsBlock(lines[i], lines[i + 1])); i++) para.push(lines[i].trim());
      out.push({ t: "p", inline: parseInline(para.join(" ")) });
    }
  }
  return out;
}
