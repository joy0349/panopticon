import { Button, Classes, HTMLTable, Icon, InputGroup, Intent, Spinner, Tag } from "@blueprintjs/core";
import type { IconName } from "@blueprintjs/icons";
import { useState } from "react";
import { api, send, type Day, type Visit } from "../../api";
import { clock as fmtClock, day as fmtDay } from "../../format";
import { MIN } from "./scale";
import { inImmich } from "../../immich";

/** Everything with a time, as one list, from one day or several. */

export const clock = (t: number | string) => fmtClock(t);
export const dayName = (t: number) => fmtDay(t, { weekday: true, year: false });
export const length = (ms: number) => {
  const min = Math.max(1, Math.round(ms / MIN));
  return min < 60 ? `${min} min` : `${Math.floor(min / 60)} h${min % 60 ? ` ${min % 60} min` : ""}`;
};
export const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
// only ever link to web addresses: history can hold javascript:, file: and app schemes
const webUrl = (u: string | null) => (u && /^https?:\/\//i.test(u) ? u : null);

export const KINDS = {
  sleep: { name: "Sleep", icon: "moon", color: "var(--pn-kind-sleep)" },
  place: { name: "Places", icon: "map-marker", color: "var(--pn-kind-place)" },
  calendar: { name: "Calendar", icon: "calendar", color: "var(--pn-kind-calendar)" },
  desktop: { name: "Desktop", icon: "desktop", color: "var(--pn-kind-desktop)" },
  mobile: { name: "Mobile", icon: "mobile-phone", color: "var(--pn-kind-mobile)" },
  message: { name: "Messages", icon: "chat", color: "var(--pn-kind-message)" },
  email: { name: "Email", icon: "envelope", color: "var(--pn-kind-email)" },
  photo: { name: "Photos", icon: "media", color: "var(--pn-kind-photo)" },
  web: { name: "Web", icon: "globe-network", color: "var(--pn-kind-web)" },
  watched: { name: "Watched", icon: "video", color: "var(--pn-kind-watched)" },
  music: { name: "Music", icon: "music", color: "var(--pn-kind-music)" },
  chat: { name: "AI chats", icon: "predictive-analysis", color: "var(--pn-kind-chat)" },
  task: { name: "Tasks", icon: "tick-circle", color: "var(--pn-kind-task)" },
} satisfies Record<string, { name: string; icon: IconName; color: string }>;
export type Kind = keyof typeof KINDS;
/** A kind's colour as a hex value, for the map, which cannot read CSS variables. Follows the theme in force. */
export const kindHex = (k: Kind) => getComputedStyle(document.documentElement).getPropertyValue(`--pn-kind-${k}`).trim() || "#8f99a8";
export const ORDER = Object.keys(KINDS) as Kind[];
/** the lanes the timeline comes with; tasks, AI chats, what was watched and music can be ticked on */
export const DEFAULT_SOURCES: Kind[] = ORDER.filter((k) => k !== "task" && k !== "chat" && k !== "watched" && k !== "music");
export const MOST = 10; // as many lanes as the timeline has room for

export interface Entry {
  key: string;
  kind: Kind;
  start: number;
  end: number; // equal to start for something that happened at a moment
  at: number[]; // the moments inside a group; empty for something that lasts or happened once
  title: string;
  sub?: string;
  visit?: Visit; // a stay somewhere: it can be named
  pos?: [number, number]; // lon, lat, when the entry itself knows where it was; otherwise the track tells
  body?: () => React.ReactNode; // the first of it
  more?: () => React.ReactNode; // the rest
}

/** Things that last are drawn as bars, the others as dots. */
export const lasts = (e: Entry) => !e.at.length && e.end - e.start >= MIN && e.kind !== "message";

/** The same record can come with two days: one that runs over midnight. */
function once<T>(items: T[], key: (t: T) => string): T[] {
  const found = new Map<string, T>();
  for (const i of items) if (!found.has(key(i))) found.set(key(i), i);
  return [...found.values()];
}

/** Several days as if they were one long one. Figures that belong to a single day stay with that day. */
export function merge(days: Day[]): Day | null {
  if (!days.length) return null;
  const all = <T,>(pick: (d: Day) => T[]) => days.flatMap(pick);
  const some = <T,>(pick: (d: Day) => T[] | null) => (days.every((d) => pick(d) === null) ? null : days.flatMap((d) => pick(d) ?? []));
  return {
    ...days[0],
    thumbnails: days.some((d) => d.thumbnails),
    sleep: once(all((d) => d.sleep), (s) => `${s.start_ts}|${s.device}`),
    visits: once(all((d) => d.visits), (v) => `${v.start_ts}|${v.place}`),
    events: once(all((d) => d.events), (e) => `${e.start_ts}|${e.summary}`),
    screen: {
      ...days[0].screen,
      desktop: { ...days[0].screen.desktop, blocks: all((d) => d.screen.desktop.blocks) },
      mobile: { ...days[0].screen.mobile, blocks: all((d) => d.screen.mobile.blocks) },
    },
    messages: all((d) => d.messages),
    calls: all((d) => d.calls),
    emails: some((d) => d.emails) && once(some((d) => d.emails)!, (m) => m.message_id),
    photos: some((d) => d.photos) && once(some((d) => d.photos)!, (p) => p.asset_id),
    activity: all((d) => d.activity),
    watched: once(all((d) => d.watched), (w) => `${w.item_id}|${w.played_at}`),
    music: once(all((d) => d.music), (m) => `${m.ts}|${m.url ?? m.title}`),
    chats: once(all((d) => d.chats), (c) => `${c.id}|${c.first}`),
    tasks: once(all((d) => d.tasks), (t) => t.id),
  };
}

/** Items of one key that follow each other within `pause` become one group. */
function gather<T>(items: T[], at: (t: T) => number, key: (t: T) => string, pause: number): T[][] {
  const open = new Map<string, T[]>();
  const out: T[][] = [];
  for (const item of [...items].sort((a, b) => at(a) - at(b))) {
    const group = open.get(key(item));
    if (group && at(item) - at(group[group.length - 1]) <= pause) group.push(item);
    else {
      const fresh = [item];
      open.set(key(item), fresh);
      out.push(fresh);
    }
  }
  return out;
}

type Mail = NonNullable<Day["emails"]>[number];

function EmailLine({ mail }: { mail: Mail }) {
  const [open, setOpen] = useState(false);
  const [body, setBody] = useState<string | null>(null);
  const toggle = () => {
    setOpen(!open);
    if (!open && body === null)
      api<{ body: string | null }>(`/api/email?id=${encodeURIComponent(mail.message_id)}`)
        .then((r) => setBody(r.body ?? "This message has no readable text."))
        .catch((e) => setBody(String(e.message ?? e)));
  };
  return (
    <div>
      <Button variant="minimal" size="small" alignText="left" icon={open ? "chevron-down" : "chevron-right"} aria-expanded={open} onClick={toggle}
        text={<span><span className="pn-mono">{clock(mail.timestamp_utc)}</span> · {mail.direction === "sent" ? "sent" : mail.from_name ?? mail.from_addr} · {mail.subject ?? "(no subject)"}{mail.mailbox !== "proton" && <span className={Classes.TEXT_MUTED}> · {mail.mailbox}</span>}</span>} />
      {open && <div className="pn-mailbody">{body ?? <Spinner size={16} />}</div>}
    </div>
  );
}

/** When a task belongs between `from` and `to`, or null if it only belongs to its day. */
export function timed(t: Day["tasks"][number], from: number, to: number): number | null {
  const stamp = t.done ? t.completed_at : t.all_day ? null : t.due_at;
  const at = stamp ? Date.parse(stamp) : NaN;
  return at >= from && at < to ? at : null;
}

export function entries(day: Day): Entry[] {
  const out: Entry[] = [];
  const add = (e: Omit<Entry, "end" | "at"> & { end?: number; at?: number[] }) =>
    out.push({ ...e, end: Math.max(e.start, e.end ?? e.start), at: e.at ?? [] });
  const span = (a: number, b: number) => length(b - a);
  const until = (a: number, b: number) => (new Date(a).toDateString() === new Date(b).toDateString() ? clock(b) : `${dayName(b)}, ${clock(b)}`);

  day.sleep.forEach((s) => {
    const [a, b] = [Date.parse(s.start_ts), Date.parse(s.end_ts)];
    add({ key: `sleep|${s.start_ts}|${s.device}`, kind: "sleep", start: a, end: b, title: `Slept until ${until(a, b)}`, sub: [span(a, b), s.device].filter(Boolean).join(" · ") });
  });
  day.visits.forEach((v) => {
    const [a, b] = [Date.parse(v.start_ts), Date.parse(v.end_ts)];
    add({ key: `visit|${v.start_ts}|${v.place}`, kind: "place", start: a, end: b, pos: v.lat != null && v.lon != null ? [v.lon, v.lat] : undefined, visit: v.place || (v.lat != null && v.lon != null) ? v : undefined, title: v.label ?? "An unnamed place",
      sub: [`until ${until(a, b)}`, span(a, b), v.label || v.lat === null || v.lat === undefined ? null : `${v.lat.toFixed(4)}, ${v.lon?.toFixed(4)}`].filter(Boolean).join(" · ") });
  });
  day.events.filter((e) => !e.all_day).forEach((e) => {
    const a = Date.parse(e.start_ts);
    const b = e.end_ts ? Date.parse(e.end_ts) : a;
    add({ key: `event|${e.start_ts}|${e.summary}`, kind: "calendar", start: a, end: b, title: e.summary ?? "(untitled event)",
      sub: [b > a ? `until ${until(a, b)} · ${span(a, b)}` : null, e.location, e.recurring ? "repeats" : null].filter(Boolean).join(" · ") });
  });
  for (const [kind, where] of [["desktop", "the computer"], ["mobile", "the phone"]] as const)
    day.screen[kind].blocks.forEach((s) => {
      const [a, b] = [Date.parse(s.start), Date.parse(s.end)];
      const apps = s.apps.filter(Boolean).join(", ");
      add({ key: `${kind}|${s.start}`, kind, start: a, end: b, title: apps || `On ${where}`, sub: `On ${where} until ${until(a, b)} · ${span(a, b)}` });
    });

  gather(day.messages, (m) => Date.parse(m.ts), (m) => `${m.channel}|${m.address}`, 45 * MIN).forEach((g) => {
    const who = g.find((m) => m.direction !== "out" && m.contact)?.contact ?? g[0].contact ?? g[0].address;
    const mine = g.filter((m) => m.direction === "out").length;
    const times = g.map((m) => Date.parse(m.ts));
    const said = (m: Day["messages"][number], n: number) => (
      <div key={n} className={m.direction === "out" ? "pn-say pn-say-out" : "pn-say"}>
        <span className={`pn-mono ${Classes.TEXT_MUTED}`}>{clock(m.ts)}</span> <strong>{m.direction === "out" ? "Me" : m.contact ?? who}</strong>{" "}
        {m.body || <span className={Classes.TEXT_MUTED}>no text</span>}
      </div>
    );
    add({ key: `message|${g[0].ts}|${g[0].channel}|${g[0].address}`, kind: "message", start: times[0], end: times[times.length - 1], at: times, title: `${who} · ${g[0].channel}`,
      sub: `${plural(g.length, "message")}: ${g.length - mine} received, ${mine} sent`,
      body: () => <>{g.map(said)}</> });
  });
  day.calls.forEach((c) => {
    const a = Date.parse(c.ts);
    add({ key: `call|${c.ts}|${c.address}`, kind: "message", start: a, end: a + c.duration_s * 1000, title: `Call ${c.direction === "out" ? "to" : "with"} ${c.contact ?? c.address}`,
      sub: `${c.direction} · ${Math.floor(c.duration_s / 60)} min ${c.duration_s % 60} s` });
  });

  gather(day.emails ?? [], (m) => Date.parse(m.timestamp_utc), (m) => m.direction, 60 * MIN).forEach((g) => {
    const times = g.map((m) => Date.parse(m.timestamp_utc));
    const sent = g[0].direction === "sent";
    const first = g[0];
    add({ key: `email|${first.message_id}`, kind: "email", start: times[0], end: times[times.length - 1], at: times,
      title: g.length === 1 ? first.subject ?? "(no subject)" : `${plural(g.length, "email")} ${sent ? "sent" : "received"}`,
      sub: g.length === 1 ? (sent ? "sent" : `from ${first.from_name ?? first.from_addr}`)
        : [...new Set(g.map((m) => (sent ? m.subject : m.from_name ?? m.from_addr) ?? ""))].filter(Boolean).slice(0, 4).join(" · "),
      body: () => <>{g.map((m) => <EmailLine key={m.message_id} mail={m} />)}</> });
  });

  gather(day.photos ?? [], (p) => Date.parse(p.timestamp_utc), () => "", 45 * MIN).forEach((g) => {
    const times = g.map((p) => Date.parse(p.timestamp_utc));
    const where = [...new Set(g.map((p) => p.city).filter(Boolean))].join(", ");
    const tiles = () => (
      <div className="pn-thumbs">
        {g.slice(0, 200).map((p) => day.thumbnails ? (
          <a key={p.asset_id} href={inImmich(p.asset_id)} target="_blank" rel="noreferrer">
            <img className="pn-thumb" loading="lazy" src={`/api/photos/${p.asset_id}/thumb`} alt={`${p.media_type} at ${clock(p.timestamp_utc)}`} title={`${clock(p.timestamp_utc)}, open in Immich`} />
          </a>
        ) : <a key={p.asset_id} className="pn-thumb" href={inImmich(p.asset_id)} target="_blank" rel="noreferrer" title={`${clock(p.timestamp_utc)}, open in Immich`}><Icon icon="media" /></a>)}
      </div>
    );
    const shot = g.find((p) => p.latitude !== null && p.longitude !== null);
    add({ key: `photo|${g[0].asset_id}`, kind: "photo", pos: shot ? [shot.longitude!, shot.latitude!] : undefined, start: times[0], end: times[times.length - 1], at: times, title: plural(g.length, "photo"), sub: where || undefined,
      body: tiles });
  });

  gather(day.activity, (a) => Date.parse(a.ts), () => "", 20 * MIN).forEach((g) => {
    const times = g.map((a) => Date.parse(a.ts));
    const names = [...new Set(g.map((a) => a.title ?? a.url ?? "").filter(Boolean))];
    add({ key: `web|${g[0].ts}`, kind: "web", start: times[0], end: times[times.length - 1], at: times,
      title: g.length === 1 ? names[0] ?? g[0].product : `${plural(g.length, "page and search item")}`,
      sub: g.length === 1 ? g[0].product : names.slice(0, 3).map((n) => (n.length > 70 ? `${n.slice(0, 70)}…` : n)).join(" · "),
      body: () => (
        <HTMLTable compact striped style={{ width: "100%" }}>
          <tbody>
            {g.map((a, n) => (
              <tr key={n}>
                <td className="pn-mono pn-when">{clock(a.ts)}</td>
                <td><Tag minimal title={a.account}>{a.product}</Tag></td>
                <td className="pn-body">{webUrl(a.url) ? <a href={webUrl(a.url)!} target="_blank" rel="noreferrer noopener">{a.title ?? a.url}</a> : a.title ?? a.url}</td>
              </tr>
            ))}
          </tbody>
        </HTMLTable>
      ) });
  });

  day.watched.forEach((v) => {
    const a = Date.parse(v.played_at);
    add({ key: `watched|${v.item_id}|${v.played_at}`, kind: "watched", start: a, end: a + v.watched_s * 1000, title: v.series ? `${v.series} · S${v.season ?? "?"}E${v.episode ?? "?"} · ${v.title}` : v.title,
      sub: v.finished ? `finished · ${length(v.watched_s * 1000)}` : `stopped at ${length(v.watched_s * 1000)}` });
  });
  // plays within 15 minutes of each other are one stretch of listening
  const song = (m: Day["music"][number]) => (m.title ?? "").replace(/^Listened to /, "");
  const artist = (m: Day["music"][number]) => (m.detail ?? "").split(" | ")[0];
  gather(day.music ?? [], (m) => Date.parse(m.ts), () => "", 15 * MIN).forEach((g) => {
    const times = g.map((m) => Date.parse(m.ts));
    const artists = [...new Set(g.map(artist).filter(Boolean))];
    add({ key: `music|${g[0].ts}`, kind: "music", start: times[0], end: times[times.length - 1], at: g.length > 1 ? times : [],
      title: g.length === 1 ? song(g[0]) : `${plural(g.length, "track")}`,
      sub: g.length === 1 ? artists[0] : artists.slice(0, 4).join(" · ") + (artists.length > 4 ? ` +${artists.length - 4}` : ""),
      body: () => (
        <HTMLTable compact striped style={{ width: "100%" }}>
          <tbody>
            {g.map((m, n) => (
              <tr key={n}>
                <td className="pn-mono pn-when">{clock(m.ts)}</td>
                <td className="pn-body">{webUrl(m.url) ? <a href={webUrl(m.url)!} target="_blank" rel="noreferrer noopener">{song(m)}</a> : song(m)}</td>
                <td className={Classes.TEXT_MUTED}>{(m.detail ?? "").split(" | ").slice(0, 2).join(" · ")}</td>
              </tr>
            ))}
          </tbody>
        </HTMLTable>
      ) });
  });
  day.chats.forEach((c) => {
    add({ key: `chat|${c.id}|${c.first}`, kind: "chat", start: Date.parse(c.first), title: c.title, sub: [plural(c.prompts, "prompt"), c.models.join(", ")].filter(Boolean).join(" · "),
      body: c.asked ? () => <div className={`${Classes.TEXT_MUTED} pn-say`}>{c.asked}</div> : undefined });
  });
  day.tasks.forEach((t) => {
    const at = timed(t, -Infinity, Infinity);
    if (at !== null) add({ key: `task|${t.id}`, kind: "task", start: at, title: t.title, sub: [t.done ? "completed" : "due", t.project].filter(Boolean).join(" · ") });
  });

  return out.sort((a, b) => a.start - b.start || ORDER.indexOf(a.kind) - ORDER.indexOf(b.kind));
}

/** A name belongs to the spot, not to this one stay: it shows on every visit there. */
export function PlaceName({ visit, onSaved, onLocate }: { visit: Visit; onSaved: () => void; onLocate: () => void }) {
  const [name, setName] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const guessed = visit.label?.endsWith(" (guess)") ?? false;
  if (name === null)
    return (
      <Button variant="minimal" size="small" icon="edit" text={!visit.label ? "Name this place" : guessed ? "Confirm name" : "Rename"}
        onClick={() => { onLocate(); setError(null); setName(visit.label?.replace(/ \(guess\)$/, "") ?? ""); }} />
    );
  const save = () => {
    setSaving(true);
    send("POST", "/api/places/name", visit.place ? { place: visit.place, name } : { lat: visit.lat, lon: visit.lon, name })
      .then(() => { setName(null); onSaved(); })
      .catch((e) => setError(String(e.message ?? e)))
      .finally(() => setSaving(false));
  };
  return (
    <form className="pn-filters" onSubmit={(e) => { e.preventDefault(); save(); }} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); setName(null); } }}>
      <InputGroup size="small" autoFocus maxLength={60} value={name} onValueChange={setName} aria-label="Name of this place"
        placeholder={visit.label ? "empty removes the name" : "name of this place"} />
      <Button size="small" type="submit" intent={Intent.PRIMARY} loading={saving} text="Save" />
      <Button size="small" variant="minimal" text="Cancel" onClick={() => setName(null)} />
      {error && <Tag intent={Intent.DANGER} multiline>{error}</Tag>}
    </form>
  );
}
