import { Alert, Button, Callout, Card, CardList, Checkbox, Classes, Collapse, Dialog, DialogBody, EditableText, HTMLSelect, Icon, InputGroup, Intent, Menu, MenuItem, Popover, ProgressBar, SegmentedControl, Tab, Tabs, Tag, Tooltip } from "@blueprintjs/core";
import type { IconName } from "@blueprintjs/icons";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import PeopleNetwork, { strength } from "../components/PeopleNetwork";
import { inImmich } from "../immich";
import { send, type Identifier, type Channel, type Instagram, type ConnectionKind, type Match, type MentionContext, type MentionCounted, type MentionItem, type MentionLink, type MentionReview, type MentionStatus, type MergeRecord, type MessagePairs, type Pair, type Pairs, type PeopleList, type PersonBrief, type PersonCard, type PersonMentions, type PersonPhotos, type PersonProfile, type Suggestion, type HistoryItem, api, isoDay } from "../api";
import { Block, DataTable, Empty, Failed, FilterBar, Loading, PageHeader, Stat, Stats, failed, type ActiveFilter } from "../components/ui";
import { useCrumb } from "../crumbs";
import { clock, dateTime, day, plural, useDateFormat } from "../format";
import { useDebounced, useLoad } from "../useLoad";

const KIND: Record<string, string> = {
  phone: "phone",
  email: "email",
  immich: "face",
  ig_name: "Instagram name",
  ig_user: "Instagram account",
  discord: "Discord",
  linkedin: "LinkedIn",
  url: "link found online",
  account: "account found online",
};

/** "12 messages and calls · 3 mails · 5 photos": what there is of someone, as plain words. */
const amount = (n: number | undefined) => (n ? n.toLocaleString() : <span className="pn-muted">—</span>);

function Counts({ p }: { p: PersonBrief }) {
  const parts = [
    p.messages > 0 && `${p.messages.toLocaleString()} messages and calls`,
    p.mails > 0 && plural(p.mails, "mail"),
    p.photos > 0 && plural(p.photos, "photo"),
  ].filter(Boolean);
  return parts.length ? <span className="pn-meta">{parts.join(" · ")}</span> : null;
}

const FACE = 72;
type Face = NonNullable<PersonBrief["face"]>;

/** One face cut out of a library photo, scaled so the face fills the square. */
function Cut({ face, size }: { face: Face; size: number }) {
  const [x1, y1, x2, y2] = face.box;
  const side = Math.max(x2 - x1, y2 - y1) * 1.5 || 1;
  const k = size / side;
  return (
    <img
      alt=""
      loading="lazy"
      src={`/api/photos/${face.asset}/thumb?size=preview`}
      style={{ width: face.width * k, height: face.height * k, left: -((x1 + x2 - side) / 2) * k, top: -((y1 + y2 - side) / 2) * k }}
    />
  );
}

/** A face linked to its photo in Immich. */
function FaceTile({ face }: { face: Face }) {
  return (
    <a className="pn-face" style={{ width: FACE, height: FACE }} href={inImmich(face.asset)} target="_blank" rel="noreferrer" title="Open in Immich">
      <Cut face={face} size={FACE} />
    </a>
  );
}

/** The small round picture at the start of a directory row; a blank disc when there is no face. */
function Avatar({ face, size = 36 }: { face?: Face | null; size?: number }) {
  return <span className="pn-avatar" aria-hidden style={size === 36 ? undefined : { width: size, height: size }}>{face && <Cut face={face} size={size} />}</span>;
}

/** Handle and display name together, saying so when the export does not give one. */
function Insta({ i }: { i: Partial<Instagram> }) {
  return (
    <span>
      {i.handle ? <strong className="pn-mono">@{i.handle}</strong> : <span className="pn-muted">handle not in export</span>}
      {" · "}
      {i.display ? <span>{i.display}</span> : <span className="pn-muted">display name not in export</span>}
      {i.inferred && <span className="pn-meta" title="Only one account in your export has this display name"> (handle inferred from the name)</span>}
    </span>
  );
}

const isInstagram = (kind: string) => kind === "ig_user" || kind === "ig_name";

/** One way a person is known, spelled out. */
function Known({ i }: { i: Identifier }) {
  const span = i.items > 0 ? `${i.items.toLocaleString()} ${i.kind === "immich" ? "photos" : i.kind === "email" ? "mails" : "messages and calls"}, ${day(i.first_ts)} to ${day(i.last_ts)}` : "";
  const other = i.label && i.label.toLowerCase() !== i.value.toLowerCase() ? i.label : null;
  let what: string;
  if (i.kind === "immich") what = i.label ?? "unnamed";
  else what = `${i.value}${other ? ` (${other})` : ""}`;
  return (
    <div className="pn-known">
      <span className="pn-meta">{KIND[i.kind] ?? i.kind}</span> {isInstagram(i.kind) ? <Insta i={i} /> : <span className="pn-mono">{what}</span>}{" "}
      {span && <span className="pn-muted">{span}</span>}
    </div>
  );
}

/** As much as the sources say about someone, to judge whether two entries are one person. */
function Who({ p }: { p: PersonCard }) {
  return (
    <div className="pn-who">
      {p.face && <FaceTile face={p.face} />}
      <div className="pn-who-else">
        <Link to={`/people/${p.id}`}>
          <strong>{p.name}</strong>
        </Link>
        {p.identifiers.slice(0, 8).map((i) => (
          <Known key={`${i.kind}|${i.value}`} i={i} />
        ))}
        {p.identifiers.length > 8 && <div className="pn-muted">and {p.identifiers.length - 8} more</div>}
        {p.relations.length > 0 && <div className="pn-muted">Instagram: {p.relations.join(", ")}</div>}
        {p.latest && (
          <div className="pn-muted">
            Last message from {day(p.latest.ts)}: “{p.latest.text}”
          </div>
        )}
      </div>
    </div>
  );
}

const FIRST_SORT = "r30";

// what was being looked at, kept while a person is open (and until the page is reloaded)
const view = { q: "", show: "active", tab: "list", sort: FIRST_SORT, reverse: false, minSources: 0, minPoints: "", has: [] as string[], connections: "map", source: "photos" as ConnectionKind };

const HAS = [
  ["phone", "Phone number"],
  ["email", "Email address"],
  ["instagram", "Instagram"],
  ["discord", "Discord"],
  ["linkedin", "LinkedIn"],
  ["face", "Face in photos"],
  ["messages", "Messages or calls"],
  ["mails", "Mail"],
];

// ---------- list ----------
/** A column heading that sorts by its column. Defined here, not inside the page: a component made anew on every render would be rebuilt under the pointer and swallow clicks. */
function Head({ k, sort, reverse, onSort, className, title, children }: { k: string; sort: string; reverse: boolean; onSort: (k: string) => void; className?: string; title?: string; children: React.ReactNode }) {
  const on = sort === k;
  const up = (k === "name") !== reverse; // names run A to Z first, numbers largest first
  return (
    <th className={className} title={title} aria-sort={on ? (up ? "ascending" : "descending") : "none"}>
      <button type="button" className="pn-sort" onClick={() => onSort(k)}>
        {children}
        {on && <span aria-hidden>{up ? " ▲" : " ▼"}</span>}
      </button>
    </th>
  );
}

function Directory({ reset }: { reset: number }) {
  const [q, setQ] = useState(view.q);
  // a click on the Directory tab opens the list without the old search
  useEffect(() => {
    if (reset) setQ("");
  }, [reset]);
  const [show, setShow] = useState(view.show);
  const [sort, setSort] = useState(view.sort);
  const [reverse, setReverse] = useState(view.reverse);
  const [minSources, setMinSources] = useState(view.minSources);
  const [minPoints, setMinPoints] = useState(view.minPoints);
  const [has, setHas] = useState(view.has);
  // the Directory link in the top bar opens the list clean
  const here = useLocation();
  useEffect(() => {
    if ((here.state as { reset?: boolean } | null)?.reset) setQ("");
  }, [here.key]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    Object.assign(view, { q, show, sort, reverse, minSources, minPoints, has });
  }, [q, show, sort, reverse, minSources, minPoints, has]);
  // a click sorts by that column, largest first (names A to Z); a second click turns it round
  const sortBy = (key: string) => {
    if (key === sort) setReverse(!reverse);
    else {
      setSort(key);
      setReverse(false);
    }
  };
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();
  const dateFormat = useDateFormat(); // sizes the Last column (the long format needs a wider one)

  // typing waits a moment before asking; a click on a heading asks at once
  const typed = { q: useDebounced(q), minPoints: useDebounced(minPoints) };
  const query = new URLSearchParams({ show, q: typed.q, sort, reverse: String(reverse), min_sources: String(minSources), min_points: typed.minPoints || "0", has: has.join(",") });
  const { data, error, reload } = useLoad<PeopleList>(`/api/people?${query.toString()}`);
  // the rows on screen are put in the new order straight away; the server's answer (which may reach people
  // beyond the 200 shown) replaces them
  const people = useMemo(() => {
    if (!data) return [];
    const value = (p: PersonBrief): number => {
      switch (sort) {
        case "r30": return p.lately?.["30"] ?? 0;
        case "messages": return p.messages;
        case "texts": return p.texts;
        case "ig_dms": return p.ig_dms;
        case "discord_msgs": return p.discord_msgs;
        case "mails": return p.mails;
        case "photos": return p.photos;
        case "reels_sent": return p.reels_sent ?? 0;
        case "reels_received": return p.reels_received ?? 0;
        case "sources": return p.sources ?? 0;
        case "recent": return p.last ? Date.parse(p.last) || 0 : -1;
        default: return 0;
      }
    };
    const by = sort === "name"
      ? (a: PersonBrief, b: PersonBrief) => a.name.localeCompare(b.name)
      : (a: PersonBrief, b: PersonBrief) => value(b) - value(a) || (b.points ?? 0) - (a.points ?? 0) || a.name.localeCompare(b.name);
    const sorted = [...data.people].sort(by);
    return reverse ? sorted.reverse() : sorted;
  }, [data, sort, reverse]);

  const refresh = () => {
    setBusy(true);
    send("POST", "/api/people/refresh")
      .then(reload)
      .catch(failed("Could not update from sources"))
      .finally(() => setBusy(false));
  };

  const active: ActiveFilter[] = [
    ...(minSources > 0 ? [{ key: "sources", label: `At least ${minSources} sources`, clear: () => setMinSources(0) }] : []),
    ...(minPoints !== "" ? [{ key: "points", label: `At least ${Number(minPoints).toLocaleString()} data points`, clear: () => setMinPoints("") }] : []),
    ...has.map((h) => ({ key: `has-${h}`, label: `Has ${HAS.find(([v]) => v === h)?.[1].toLowerCase()}`, clear: () => setHas(has.filter((x) => x !== h)) })),
  ];

  const filters = (
    <>
      <label className="pn-field">
        <span>Sources</span>
        <HTMLSelect value={minSources} onChange={(e) => setMinSources(Number(e.target.value))}>
          <option value={0}>Any number</option>
          {[2, 3, 4].map((n) => (
            <option key={n} value={n}>
              At least {n}
            </option>
          ))}
        </HTMLSelect>
      </label>
      <label className="pn-field">
        <span>Data points</span>
        <InputGroup value={minPoints} onValueChange={(v) => setMinPoints(v.replace(/\D/g, "").slice(0, 9))} inputMode="numeric" placeholder="At least" />
      </label>
      <div className="pn-field">
        <span>Has</span>
        <div className="pn-chips">
          {HAS.map(([value, label]) => (
            <Button key={value} size="small" active={has.includes(value)} intent={has.includes(value) ? Intent.PRIMARY : Intent.NONE} aria-pressed={has.includes(value)} text={label}
              onClick={() => setHas(has.includes(value) ? has.filter((h) => h !== value) : [...has, value])} />
          ))}
        </div>
      </div>
    </>
  );

  return (
    <>
      <FilterBar
        oneLine
        search={<InputGroup leftIcon="search" value={q} onValueChange={setQ} placeholder="Name, number, address or username" aria-label="Search people" />}
        sort={
          <>
            <HTMLSelect value={show} onChange={(e) => setShow(e.target.value)} aria-label="Show">
              <option value="active">With activity</option>
              <option value="all">Everyone</option>
              <option value="hidden">Hidden</option>
            </HTMLSelect>
          </>
        }
        filters={filters}
        active={active}
        onReset={() => {
          setMinSources(0);
          setMinPoints("");
          setHas([]);
        }}
      >
        <Button icon="refresh" text="Update" title="Update from sources" loading={busy} onClick={refresh} />
        {data && (
          <span className="pn-meta pn-fit">
            {data.total.toLocaleString()} people
            {data.refreshed ? `, updated ${dateTime(data.refreshed)}` : ""}
            {data.refreshing ? " (updating…)" : ""}
          </span>
        )}
      </FilterBar>
      {data?.error && <p className="pn-tone-danger">The last update failed: {data.error}</p>}
      {error && !data ? (
        <Failed error={error} title="People unavailable" retry={reload} />
      ) : !data ? (
        <Loading label="Reading your sources…" />
      ) : data.people.length === 0 ? (
        <Empty>Nobody matches.</Empty>
      ) : (
        <DataTable interactive className={`pn-people${dateFormat === "long" ? " pn-last-long" : ""}`}>
          <thead>
            <tr>
              <Head sort={sort} reverse={reverse} onSort={sortBy} k="name">Name</Head>
              <Head sort={sort} reverse={reverse} onSort={sortBy} k="r30" className="pn-num" title="Messages, calls, mails and photos in the last 30 days">30d</Head>
              {/* Text and Insta measure within 15% of each other in the UI font and share a width; Discord is spelled out and has a wider column (.pn-msg-wide) */}
              <Head sort={sort} reverse={reverse} onSort={sortBy} k="texts" className="pn-num pn-msg" title="Texts and calls on their phone numbers">Text</Head>
              <Head sort={sort} reverse={reverse} onSort={sortBy} k="ig_dms" className="pn-num pn-msg" title="Instagram direct messages">Insta</Head>
              <Head sort={sort} reverse={reverse} onSort={sortBy} k="discord_msgs" className="pn-num pn-msg-wide" title="Discord direct messages">Discord</Head>
              <Head sort={sort} reverse={reverse} onSort={sortBy} k="photos" className="pn-num">Photos</Head>
              <Head sort={sort} reverse={reverse} onSort={sortBy} k="reels_sent" className="pn-num pn-reel" title="Instagram reels you sent them">Reels out</Head>
              <Head sort={sort} reverse={reverse} onSort={sortBy} k="reels_received" className="pn-num pn-reel" title="Instagram reels they sent you">Reels in</Head>
              <Head sort={sort} reverse={reverse} onSort={sortBy} k="sources" className="pn-num pn-col-src" title="Phone, email, Instagram and face each count once">Src</Head>
              <Head sort={sort} reverse={reverse} onSort={sortBy} k="recent" className="pn-num">Last</Head>
            </tr>
          </thead>
          <tbody>
            {people.map((p) => {
              const first = p.instagram?.[0];
              const more = (p.instagram?.length ?? 0) - 1;
              return (
                <tr key={p.id} onClick={() => navigate(`/people/${p.id}`)}>
                  <td className="pn-name">
                    <div className="pn-who-cell">
                    <Avatar face={p.face} />
                    <div className="pn-who-text">
                    <Link to={`/people/${p.id}`} onClick={(e) => e.stopPropagation()}>
                      {p.name}
                    </Link>
                    {p.is_self && <span className="pn-meta"> · you</span>}
                    <div className="pn-meta pn-ellipsis" title={p.kinds.map((k) => KIND[k] ?? k).join(" · ")}>
                      {first ? (
                        <>
                          {first.handle ? `@${first.handle}` : first.display}
                          {more > 0 && ` +${more}`}
                        </>
                      ) : (
                        p.kinds.map((k) => KIND[k] ?? k).join(" · ")
                      )}
                    </div>
                    </div>
                    </div>
                  </td>
                  <td className="pn-num">{amount(p.lately?.["30"])}</td>
                  <td className="pn-num pn-msg">{amount(p.texts)}</td>
                  <td className="pn-num pn-msg">{amount(p.ig_dms)}</td>
                  <td className="pn-num pn-msg-wide">{amount(p.discord_msgs)}</td>
                  <td className="pn-num">{amount(p.photos)}</td>
                  <td className="pn-num">{amount(p.reels_sent)}</td>
                  <td className="pn-num">{amount(p.reels_received)}</td>
                  <td className="pn-num pn-col-src">{p.sources}</td>
                  <td className="pn-num">{day(p.last)}</td>
                </tr>
              );
            })}
          </tbody>
        </DataTable>
      )}
      {data && data.total > data.people.length && <p className="pn-meta">Showing the first {data.people.length}; search or filter to find others.</p>}
    </>
  );
}

// ---------- review ----------
function Review() {
  const { data: rows, error, reload, setData } = useLoad<Suggestion[]>("/api/people/suggestions");
  const [busy, setBusy] = useState(false);

  // a decided pair is taken out where it is: reloading would reorder the list under the pointer
  const decide = (path: string, body: unknown, gone: (s: Suggestion) => boolean) => {
    setBusy(true);
    send("POST", path, body)
      .then(() => {
        const left = (rows ?? []).filter((s) => !gone(s));
        if (left.length === 0) return reload();
        setData(left);
      })
      .catch(failed("Could not save the decision"))
      .finally(() => setBusy(false));
  };
  // other pairs naming the folded entry no longer exist
  const approve = (s: Suggestion) => decide("/api/people/merge", { source: s.b.id, target: s.a.id }, (o) => o === s || o.a.id === s.b.id || o.b.id === s.b.id);
  const deny = (s: Suggestion) => decide("/api/people/reject", { a: s.a.id, b: s.b.id }, (o) => o === s);

  if (!rows) return error ? <Failed error={error} title="Suggestions unavailable" retry={reload} /> : <Loading />;
  if (rows.length === 0) return <Empty>Nothing to review.</Empty>;
  return (
    <div className="pn-review">
      <p className="pn-muted pn-intro">Similar names. Approve joins the two into one person; nothing is joined until you do.</p>
      {rows.map((s) => (
        <article key={`${s.a.id}-${s.b.id}`} className="pn-review-item">
          <div className="pn-decide">
            <Button intent={Intent.PRIMARY} text="Approve" disabled={busy} onClick={() => approve(s)} />
            <Button text="Deny" disabled={busy} onClick={() => deny(s)} />
            <span className="pn-meta">{s.reason}</span>
          </div>
          <div className="pn-pair">
            <Who p={s.a} />
            <Who p={s.b} />
          </div>
        </article>
      ))}
    </div>
  );
}

// ---------- names in messages ----------
/** The words as they stood, with the matched name marked. */
function Marked({ text, word }: { text: string; word: string }) {
  const at = text.toLowerCase().indexOf(word.toLowerCase());
  if (at < 0) return <>{text}</>;
  return (
    <>
      {text.slice(0, at)}
      <mark>{text.slice(at, at + word.length)}</mark>
      {text.slice(at + word.length)}
    </>
  );
}

/** Search the directory and pick one person. */
function PickPerson({ onPick }: { onPick: (p: PersonBrief) => void }) {
  const [q, setQ] = useState("");
  const [found, setFound] = useState<PersonBrief[]>([]);
  useEffect(() => {
    if (q.trim().length < 2) {
      setFound([]);
      return;
    }
    const timer = setTimeout(() => {
      api<PeopleList>(`/api/people?show=all&limit=8&q=${encodeURIComponent(q)}`).then((d) => setFound(d.people)).catch(failed("Could not search"));
    }, 250);
    return () => clearTimeout(timer);
  }, [q]);
  return (
    <div className="pn-mergeinto">
      <InputGroup autoFocus leftIcon="search" value={q} onValueChange={setQ} placeholder="Find the person" aria-label="Find the person this means" />
      {found.map((p) => (
        <div key={p.id} className="pn-row pn-gap-above">
          <Button size="small" intent={Intent.PRIMARY} text="This one" onClick={() => onPick(p)} />
          <Avatar face={p.face} />
          <span>{p.name}</span>
          <Counts p={p} />
        </div>
      ))}
    </div>
  );
}

/** More of what was said around one hit: the messages either side, or a wider slice of the mail. */
function MoreContext({ sample }: { sample: MentionItem["samples"][number] }) {
  const { data, error, reload } = useLoad<MentionContext>(`/api/people/mentions/context?src=${sample.src}&rec=${encodeURIComponent(sample.rec)}&word=${encodeURIComponent(sample.shown)}`);
  if (error && !data) return <Failed inline error={error} title="Context unavailable" retry={reload} />;
  if (!data) return <Loading />;
  if (data.kind === "email") {
    return (
      <div className="pn-mention-context">
        <p className="pn-meta">
          {data.direction === "sent" ? "Sent" : "Received"} {dateTime(data.ts)} · {data.subject || "(no subject)"} · {data.direction === "sent" ? `to ${data.to.join(", ")}` : `from ${data.from}`}
        </p>
        <p className="pn-mention-text"><Marked text={data.text} word={sample.shown} /></p>
      </div>
    );
  }
  return (
    <div className="pn-mention-context">
      {data.items.map((m, i) => (
        <p key={i} className={`pn-mention-line${m.here ? " pn-mention-here" : ""}`}>
          <Tag minimal>{m.direction === "out" ? "You" : m.who || "They"}</Tag> <span className="pn-meta">{dateTime(m.ts)}</span>{" "}
          {m.here ? <Marked text={m.text} word={sample.shown} /> : m.text}
        </p>
      ))}
    </div>
  );
}

function MentionSampleRow({ s }: { s: MentionItem["samples"][number] }) {
  const [more, setMore] = useState(false);
  return (
    <div className="pn-mention-sample">
      <p>
        <Tag minimal>{s.direction === "out" ? "You" : "They"}</Tag> <span className="pn-meta">{day(s.ts)}</span> <Marked text={s.snippet} word={s.shown} />{" "}
        <Button size="small" variant="minimal" icon={more ? "chevron-up" : "more"} text={more ? "Less" : "More context"} onClick={() => setMore(!more)} />
      </p>
      {more && <MoreContext sample={s} />}
    </div>
  );
}

type Verdict = { verdict: string; persons?: number[]; everywhere?: boolean };

function MentionCard({ item, busy, decide }: { item: MentionItem; busy: boolean; decide: (item: MentionItem, body: Verdict) => void }) {
  const [everywhere, setEverywhere] = useState(false);
  const [other, setOther] = useState(false);
  // several people can share these words in one conversation: tick every one that is meant
  const [extra, setExtra] = useState<{ id: number; name: string }[]>([]);
  const [ticked, setTicked] = useState<number[]>([]);
  const options = [...item.candidates.map((c) => ({ id: c.id, name: c.name, reason: c.reason })), ...extra.filter((e) => !item.candidates.some((c) => c.id === e.id)).map((e) => ({ ...e, reason: "picked by you" }))];
  const toggle = (id: number) => setTicked((t) => (t.includes(id) ? t.filter((x) => x !== id) : [...t, id]));
  const several = options.length > 1;
  const times = `${item.n.toLocaleString()} ${item.n === 1 ? "time" : "times"}`;
  const who = item.with ? <Link to={`/people/${item.with.id}`}>{item.with.name}</Link> : "conversations with no known other side";
  return (
    <article className="pn-review-item pn-mention">
      <div className="pn-mention-head">
        <strong>“{item.shown}”</strong>
        <span className="pn-meta">
          {times} ({item.sent.toLocaleString()} by you, {item.received.toLocaleString()} to you) · with {who} · last {day(item.last)}
        </span>
      </div>
      <div className="pn-mention-samples">
        {item.samples.map((s, i) => (
          <MentionSampleRow key={`${s.src}|${s.rec}|${i}`} s={s} />
        ))}
      </div>
      <div className="pn-decide">
        {options.map((c, i) =>
          several ? (
            <Button key={c.id} active={ticked.includes(c.id)} intent={ticked.includes(c.id) ? Intent.PRIMARY : Intent.NONE} icon={ticked.includes(c.id) ? "tick" : undefined} disabled={busy} title={`${c.reason}; click to tick or untick`} text={c.name} onClick={() => toggle(c.id)} />
          ) : (
            <Button key={c.id} intent={i === 0 ? Intent.PRIMARY : Intent.NONE} disabled={busy} title={c.reason} text={c.name} onClick={() => decide(item, { verdict: "person", persons: [c.id], everywhere })} />
          ),
        )}
        {several && <Button intent={Intent.PRIMARY} icon="saved" text={ticked.length > 1 ? `These ${ticked.length} people` : "This person"} title="Save the ticked people. Tick more than one when different people with these words come up in this conversation." disabled={busy || ticked.length === 0} onClick={() => decide(item, { verdict: "person", persons: ticked, everywhere })} />}
        <Button icon="search" text="Someone else…" disabled={busy} onClick={() => setOther(!other)} />
        <Button text="Not listed" title="A real person who is not in People" disabled={busy} onClick={() => decide(item, { verdict: "other", everywhere })} />
        <Button text="Not a name" title="Never ask about these words again, anywhere" disabled={busy} onClick={() => decide(item, { verdict: "not_name" })} />
        <Button text="No idea" title="Leave these words out for now. Nothing is counted; undo it under Your decisions to be asked again." disabled={busy} onClick={() => decide(item, { verdict: "unsure", everywhere })} />
      </div>
      {options.length > 0 && <p className="pn-meta pn-mention-why">{options.map((c) => `${c.name}: ${c.reason}`).join(" · ")}{several ? ". Tick every person who is meant; more than one counts for each." : ""}</p>}
      {item.with && (
        <label className="pn-mention-everywhere">
          <input type="checkbox" checked={everywhere} onChange={(e) => setEverywhere(e.target.checked)} /> Also in other conversations (leave off for a common first name)
        </label>
      )}
      <Collapse isOpen={other}>
        <PickPerson
          onPick={(p) => {
            setExtra((e) => (e.some((x) => x.id === p.id) ? e : [...e, { id: p.id, name: p.name }]));
            setTicked((t) => (t.includes(p.id) ? t : [...t, p.id]));
            setOther(false);
          }}
        />
      </Collapse>
    </article>
  );
}

/** What is used without asking, and the decisions made; both can be taken back or corrected here. */
function Counted({ changed, q }: { changed: () => void; q: string }) {
  const [open, setOpen] = useState(false);
  const shown = open || q.trim() !== ""; // a search opens it
  const { data, error, reload } = useLoad<MentionCounted>(shown ? `/api/people/mentions/counted?q=${encodeURIComponent(q)}` : null);
  const [busy, setBusy] = useState(false);
  const act = (path: string, body: unknown, what: string) => {
    setBusy(true);
    send("POST", path, body)
      .then(() => {
        reload();
        changed();
      })
      .catch(failed(what))
      .finally(() => setBusy(false));
  };
  const verdictText = (d: MentionCounted["decided"][number]) =>
    d.verdict === "not_name" ? "not a name" : d.verdict === "other" ? "someone not listed" : d.verdict === "unsure" ? "no idea" : d.persons.length ? d.persons.map((p) => p.name).join(" and ") : "a person";
  return (
    <div className="pn-gap-above">
      <Button variant="minimal" icon={shown ? "chevron-down" : "chevron-right"} text="Counted automatically, and your decisions" onClick={() => setOpen(!shown)} />
      <Collapse isOpen={shown}>
        {error && !data ? (
          <Failed inline error={error} title="Could not load" retry={reload} />
        ) : !data ? (
          <Loading />
        ) : (
          <>
            <h3 className="pn-subhead">Counted without asking ({data.auto.length})</h3>
            <p className="pn-meta">A whole name only one person has. “Not a name” stops it everywhere, for organisations and the like.</p>
            {data.auto.length === 0 && <Empty>None.</Empty>}
            <CardList compact bordered={false}>
              {data.auto.map((a) => (
                <Card key={a.key} compact className="pn-alias">
                  <span className="pn-alias-name">
                    “{a.shown}” → {a.person ? <Link to={`/people/${a.person.id}`}>{a.person.name}</Link> : "?"}
                  </span>
                  <span className="pn-alias-sources">
                    <Tag minimal title={`last ${day(a.last)}`}>{a.n.toLocaleString()}× in {a.talks.toLocaleString()} {a.talks === 1 ? "conversation" : "conversations"}</Tag>
                    <Button size="small" variant="minimal" text="Not a name" disabled={busy} onClick={() => act("/api/people/mentions/decide", { key: a.key, verdict: "not_name" }, "Could not save the decision")} />
                  </span>
                </Card>
              ))}
            </CardList>
            <h3 className="pn-subhead">Your decisions ({data.decided.length})</h3>
            {data.decided.length === 0 && <Empty>None yet.</Empty>}
            <CardList compact bordered={false}>
              {data.decided.map((d) => (
                <Card key={`${d.key}|${d.with?.id ?? ""}`} compact className="pn-alias">
                  <span className="pn-alias-name">
                    “{d.shown}” → {verdictText(d)}
                    {d.with && <span className="pn-meta"> in conversations with {d.with.name}</span>}
                  </span>
                  <span className="pn-alias-sources">
                    <Tag minimal title={`decided ${day(d.at)}`}>{d.n.toLocaleString()}×</Tag>
                    <Button size="small" variant="minimal" text="Undo" title="Ask about these words again" disabled={busy} onClick={() => act("/api/people/mentions/undo", { key: d.key, with: d.with?.id ?? null }, "Could not undo the decision")} />
                  </span>
                </Card>
              ))}
            </CardList>
          </>
        )}
      </Collapse>
    </div>
  );
}

/** Names found inside messages and mail that are not settled yet. Whole names one person has count without asking. */
function Mentions() {
  const [single, setSingle] = useState(false);
  const [q, setQ] = useState("");
  const asked = useDebounced(q);
  const { data, error, reload, setData } = useLoad<MentionReview>(`/api/people/mentions/review?q=${encodeURIComponent(asked)}${single ? "&single=true" : ""}`);
  const status = useLoad<MentionStatus>("/api/people/mentions/status");
  const [busy, setBusy] = useState(false);
  const [scanning, setScanning] = useState(false);

  useEffect(() => {
    if (!scanning) return;
    const timer = setInterval(() => {
      api<MentionStatus>("/api/people/mentions/status").then((s) => {
        if (!s.running) {
          setScanning(false);
          status.reload();
          reload();
        }
      });
    }, 3000);
    return () => clearInterval(timer);
  }, [scanning]);

  const scan = () => {
    send("POST", "/api/people/mentions/scan").then(() => setScanning(true)).catch(failed("Could not start the scan"));
  };
  const decide = (item: MentionItem, body: Verdict) => {
    setBusy(true);
    const global = body.everywhere || body.verdict === "not_name";
    send("POST", "/api/people/mentions/decide", { key: item.key, with: item.with?.id ?? null, ...body })
      .then(() => {
        const left = (data?.items ?? []).filter((o) => o.key !== item.key || (!global && o.with?.id !== item.with?.id));
        if (left.length === 0) return reload();
        setData((d) => d && { ...d, total: d.total - (d.items.length - left.length), reviewed: d.reviewed + 1, items: left });
      })
      .catch(failed("Could not save the decision"))
      .finally(() => setBusy(false));
  };

  const s = status.data;
  return (
    <div className="pn-review">
      <p className="pn-muted pn-intro">
        Names found inside your messages and mail. A whole name only one person has is counted at once; the rest waits here. A decision covers those words everywhere it applies, so it is asked once.
      </p>
      <FilterBar search={<InputGroup leftIcon="search" value={q} onValueChange={setQ} placeholder="Words, person or conversation" aria-label="Search names in messages" />}>
        {s && (
          <span className="pn-meta">
            {s.mentions.toLocaleString()} names found · {data ? `${data.reviewed.toLocaleString()} settled, ${data.total.toLocaleString()} to review` : ""} · {s.scanned ? `scanned ${dateTime(s.scanned)}` : "not scanned yet"}
            {s.error ? ` · last scan failed (${s.error})` : ""}
            {s.last && !s.last.proton ? " · Proton mail could not be read" : ""}
          </span>
        )}
        <Checkbox
          inline
          label={`Include single words${data && !single && data.single_words_held_back ? ` (${data.single_words_held_back.toLocaleString()} held back)` : ""}`}
          checked={single}
          onChange={(e) => setSingle(e.currentTarget.checked)}
        />
        <Button size="small" icon="refresh" text={scanning || s?.running ? "Scanning…" : "Scan now"} loading={scanning || s?.running} disabled={scanning || s?.running} onClick={scan} />
      </FilterBar>
      {error && !data ? (
        <Failed error={error} title="Mentions unavailable" retry={reload} />
      ) : !data ? (
        <Loading />
      ) : data.items.length === 0 ? (
        <Empty>{asked.trim() ? "Nothing to review matches this search." : s?.scanned ? "Nothing to review." : "Nothing yet: the first scan has not finished."}</Empty>
      ) : (
        data.items.map((item) => <MentionCard key={`${item.key}|${item.with?.id ?? ""}`} item={item} busy={busy} decide={decide} />)
      )}
      {data && data.total > data.items.length && <p className="pn-meta">Showing the {data.items.length} most frequent of {data.total.toLocaleString()}; the rest follow as these are settled.</p>}
      <Counted changed={reload} q={asked} />
    </div>
  );
}

/** On a profile: who names this person, and whom their conversations name. Each link can be taken away. */
function MentionsBlock({ id, name }: { id: number; name: string }) {
  const { data, reload } = useLoad<PersonMentions>(`/api/people/${id}/mentions`);
  // a link is "words said in `with`'s conversations that mean `person`"
  const [removing, setRemoving] = useState<{ with: number; person: number; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  if (!data || (data.named_by.length === 0 && data.names.length === 0)) return null;
  const remove = () => {
    if (!removing) return;
    setBusy(true);
    send("POST", "/api/people/mentions/unlink", { with: removing.with, person: removing.person })
      .then(() => {
        setRemoving(null);
        reload();
      })
      .catch(failed("Could not remove the link"))
      .finally(() => setBusy(false));
  };
  const list = (title: string, rows: MentionLink[], link: (m: MentionLink) => { with: number; person: number; text: string }) =>
    rows.length > 0 && (
      <>
        <h3 className="pn-subhead">{title}</h3>
        <CardList compact bordered={false}>
          {rows.map((m) => (
            <Card key={m.id} compact className="pn-alias">
              <Link className="pn-alias-name" to={`/people/${m.id}`}>{m.name}</Link>
              <span className="pn-alias-sources">
                {m.shared && <Tag minimal title="Several people share these words in that conversation: it is counted for each of them">shared</Tag>}
                <Tag minimal title={`${m.sent} by you, ${m.received} to you; last ${day(m.last)}`}>{m.n.toLocaleString()}×</Tag>
                <Button size="small" variant="minimal" icon="cross" title="Remove this link" aria-label={`Remove the link with ${m.name}`} onClick={() => setRemoving(link(m))} />
              </span>
            </Card>
          ))}
        </CardList>
      </>
    );
  return (
    <Block title="Names in messages" meta="from the words, not photos">
      {list("Named in conversations with", data.named_by, (m) => ({ with: m.id, person: id, text: `${name} named in conversations with ${m.name}` }))}
      {list("Names in their conversations", data.names, (m) => ({ with: id, person: m.id, text: `${m.name} named in conversations with ${name}` }))}
      <Alert
        isOpen={removing !== null}
        confirmButtonText="Remove link"
        cancelButtonText="Keep"
        intent={Intent.DANGER}
        loading={busy}
        onConfirm={remove}
        onCancel={() => setRemoving(null)}
      >
        <p>Remove this link: {removing?.text}?</p>
        <p className="pn-meta">Those words stop counting for this person in that conversation (if they were shared with other people, the others stay). It is saved as a decision: undo it under Names in messages → Your decisions.</p>
      </Alert>
    </Block>
  );
}

// ---------- merge history ----------
function Merges({ reset }: { reset: number }) {
  const [q, setQ] = useState("");
  useEffect(() => {
    if (reset) setQ("");
  }, [reset]);
  const { data, error, reload, setData } = useLoad<{ total: number; merges: MergeRecord[] }>(`/api/people/merges?q=${encodeURIComponent(useDebounced(q))}`);
  const [busy, setBusy] = useState(false);

  const undo = (id: number) => {
    setBusy(true);
    send("POST", `/api/people/merges/${id}/undo`)
      // taken out where it is, so the next Undo does not move
      .then(() => setData((d) => d && { total: d.total - 1, merges: d.merges.filter((m) => m.id !== id) }))
      .catch(failed("Could not undo the merge"))
      .finally(() => setBusy(false));
  };

  return (
    <div className="pn-review">
      <FilterBar search={<InputGroup leftIcon="search" value={q} onValueChange={setQ} placeholder="Name or handle" aria-label="Search merges" />}>
        {data && <span className="pn-meta">{data.total.toLocaleString()} merges, newest first</span>}
      </FilterBar>
      {error && !data ? (
        <Failed error={error} title="Merge history unavailable" retry={reload} />
      ) : !data ? (
        <Loading />
      ) : data.merges.length === 0 ? (
        <Empty>No merges.</Empty>
      ) : (
        data.merges.map((m) => (
          <article key={m.id} className="pn-review-item">
            <div className="pn-decide">
              <Button size="small" icon="undo" text="Undo" disabled={busy} onClick={() => undo(m.id)} />
              <span>
                <strong>{m.name}</strong> merged into <Link to={`/people/${m.into.id}`}>{m.into.name}</Link>
              </span>
              <span className="pn-meta">{m.at ? dateTime(m.at) : "before history was kept"}</span>
            </div>
            {m.identifiers.map((i) => (
              <Known key={`${i.kind}|${i.value}`} i={i} />
            ))}
          </article>
        ))
      )}
      {data && data.total > data.merges.length && <p className="pn-meta">Showing the newest {data.merges.length}; search to find others.</p>}
    </div>
  );
}

// ---------- one person ----------
const CHANNEL_NAME: Record<Channel, string> = { texts: "Texts and calls", instagram: "Instagram", discord: "Discord", linkedin: "LinkedIn", mail: "Mail" };
const CHANNELS: Channel[] = ["texts", "instagram", "discord", "linkedin", "mail"];

const yearOf = (v: string | null) => (v ? new Date(v).getFullYear() : null);
/** "2019–2026", or the one year. */
function years(a: string | null, b: string | null) {
  const x = yearOf(a);
  const y = yearOf(b);
  if (!x || !y) return "";
  return x === y ? String(x) : `${x}–${y}`;
}

/** Months of messages and mail, stacked by where they happened; a click opens the Timeline at that month. */
function Months({ months }: { months: PersonProfile["months"] }) {
  const top = Math.max(...months.map((m) => m.n));
  const present = CHANNELS.filter((c) => months.some((m) => m.by[c]));
  // the first month, and each January that is not too close to an end, labelled at its place along the axis
  const ticks = months
    .map((m, i) => ({ i, label: m.month.endsWith("-01") ? m.month.slice(0, 4) : i === 0 ? m.month : null }))
    .filter((t) => t.label && (t.i === 0 || (t.i / months.length > 0.08 && t.i / months.length < 0.95)));
  return (
    <>
      <div className="pn-months" role="img" aria-label="Messages and mail per month">
        {months.map((m) => (
          <Link
            key={m.month}
            className="pn-month"
            to={`/timeline?date=${m.month}-01`}
            title={`${m.month}: ${m.n.toLocaleString()}${CHANNELS.filter((c) => m.by[c]).map((c) => `, ${CHANNEL_NAME[c].toLowerCase()} ${m.by[c]!.toLocaleString()}`).join("")}`}
            style={{ height: `${Math.max(2, (m.n / top) * 100)}%` }}
          >
            {CHANNELS.filter((c) => m.by[c]).map((c) => (
              <span key={c} className={`pn-ch pn-ch-${c}`} style={{ flexGrow: m.by[c] }} />
            ))}
          </Link>
        ))}
      </div>
      <div className="pn-months-ticks pn-meta" aria-hidden>
        {ticks.map((t) => (
          <span key={t.i} className={t.i === 0 ? "pn-first" : undefined} style={{ left: `${(t.i / months.length) * 100}%` }}>
            {t.label}
          </span>
        ))}
      </div>
      <div className="pn-legend pn-meta">
        {present.map((c) => (
          <span key={c}>
            <i className={`pn-ch pn-ch-${c}`} />
            {CHANNEL_NAME[c]}
          </span>
        ))}
      </div>
    </>
  );
}

function MergeInto({ id, done }: { id: number; done: (id: number) => void }) {
  const [q, setQ] = useState("");
  const [found, setFound] = useState<PersonBrief[]>([]);
  useEffect(() => {
    if (q.trim().length < 2) {
      setFound([]);
      return;
    }
    const timer = setTimeout(() => {
      api<PeopleList>(`/api/people?show=all&limit=8&q=${encodeURIComponent(q)}`)
        .then((d) => setFound(d.people.filter((p) => p.id !== id)))
        .catch(failed("Could not search"));
    }, 250);
    return () => clearTimeout(timer);
  }, [q, id]);
  return (
    <div className="pn-mergeinto">
      <InputGroup autoFocus leftIcon="merge-columns" value={q} onValueChange={setQ} placeholder="Find who else this is" aria-label="Find who else this is" />
      {found.map((p) => (
        <div key={p.id} className="pn-row pn-gap-above">
          <Button size="small" intent={Intent.PRIMARY} text="Merge" onClick={() => send<{ id: number }>("POST", "/api/people/merge", { source: id, target: p.id }).then((r) => done(r!.id)).catch(failed("Could not merge"))} />
          <Avatar face={p.face} />
          <Link to={`/people/${p.id}`} target="_blank" rel="noreferrer" title="Open this person in a new tab">{p.name}</Link>
          <Counts p={p} />
        </div>
      ))}
    </div>
  );
}

/** Others with a similar name: one line until opened, then each to approve or deny. */
function Matches({ id, version, merged }: { id: number; version: number; merged: (kept: number) => void }) {
  const [rows, setRows] = useState<Match[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    api<Match[]>(`/api/people/${id}/matches`)
      .then(setRows)
      .catch(failed("Could not read the possible matches"));
  }, [id, version]);

  const drop = (other: number) => setRows((have) => have?.filter((r) => r.person.id !== other) ?? null);
  const act = (work: Promise<unknown>, what: string) => {
    setBusy(true);
    work.catch(failed(what)).finally(() => setBusy(false));
  };
  if (!rows || rows.length === 0) return null;
  const names = rows.slice(0, 3).map((r) => r.person.name).join(", ");
  return (
    <Callout intent={Intent.PRIMARY} compact icon="duplicate" className="pn-gap-below">
      <div className="pn-banner">
        <span>
          {plural(rows.length, "possible duplicate")}: {names}
          {rows.length > 3 ? ` and ${rows.length - 3} more` : ""}
        </span>
        <Button size="small" variant="minimal" text={open ? "Close" : "Review"} endIcon={open ? "chevron-up" : "chevron-down"} aria-expanded={open} onClick={() => setOpen(!open)} />
      </div>
      <Collapse isOpen={open}>
        {rows.map(({ person, reason }) => (
          <div key={person.id} className="pn-match">
            <div className="pn-decide">
              <Button size="small" intent={Intent.PRIMARY} text="Approve" disabled={busy} onClick={() => act(send<{ id: number }>("POST", "/api/people/merge", { source: person.id, target: id }).then((r) => (drop(person.id), merged(r!.id))), "Could not merge")} />
              <Button size="small" text="Deny" disabled={busy} onClick={() => act(send("POST", "/api/people/reject", { a: id, b: person.id }).then(() => drop(person.id)), "Could not save the decision")} />
              <span className="pn-meta">{reason}</span>
            </div>
            <Who p={person} />
          </div>
        ))}
      </Collapse>
    </Callout>
  );
}

const HISTORY_CHANNELS: [string, string][] = [["", "All"], ["texts", "Texts"], ["calls", "Calls"], ["instagram", "Instagram"], ["discord", "Discord"], ["linkedin", "LinkedIn"], ["mail", "Mail"]];

function History({ id, channels }: { id: number; channels: string[] }) {
  const [channel, setChannel] = useState("");
  const [items, setItems] = useState<HistoryItem[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const asked = useRef(0);
  const load = (before: string | null) => {
    const mine = ++asked.current;
    setBusy(true);
    const query = new URLSearchParams({ ...(before ? { before } : {}), ...(channel ? { channel } : {}) }).toString();
    api<{ items: HistoryItem[]; next: string | null }>(`/api/people/${id}/history${query ? `?${query}` : ""}`)
      .then((r) => {
        if (mine !== asked.current) return; // a newer filter was chosen meanwhile
        setItems((have) => (before ? [...have, ...r.items] : r.items));
        setNext(r.next);
      })
      .catch((e) => mine === asked.current && setError(e))
      .finally(() => mine === asked.current && setBusy(false));
  };
  useEffect(() => {
    load(null);
  }, [id, channel]); // eslint-disable-line react-hooks/exhaustive-deps
  const options = HISTORY_CHANNELS.filter(([v]) => v === "" || channels.includes(v));
  const filter =
    options.length > 2 ? (
      <div className="pn-gap-below">
        <SegmentedControl aria-label="Show history from" inline small options={options.map(([value, label]) => ({ value, label }))} value={channel} onValueChange={setChannel} />
      </div>
    ) : null;
  if (error) return <Failed inline error={error} title="History unavailable" retry={() => { setError(null); load(null); }} />;
  if (!busy && items.length === 0) return <>{filter}<Empty>{channel ? "Nothing in this channel." : "No messages, calls or mail."}</Empty></>;
  let last = "";
  return (
    <>
      {filter}
      <DataTable>
        <tbody>
          {items.flatMap((i, n) => {
            const date = isoDay(new Date(i.ts));
            const head = date !== last ? (last = date) : null;
            return [
              head && (
                <tr key={`day-${date}`} className="pn-dayrow">
                  <td colSpan={3}>{day(i.ts, { year: true, weekday: true })}</td>
                </tr>
              ),
              <tr key={n}>
                <td className="pn-when">
                  <Link to={`/timeline?date=${date}`}>{clock(i.ts)}</Link>
                </td>
                <td className={`pn-when${i.direction === "out" ? "" : " pn-muted"}`}>
                  {i.kind} {i.direction === "out" ? "sent" : "received"}
                </td>
                <td className="pn-body">{i.text}</td>
              </tr>,
            ];
          })}
        </tbody>
      </DataTable>
      {busy ? <Loading /> : next && <Button variant="minimal" icon="chevron-down" text="Older" onClick={() => load(next)} />}
    </>
  );
}

const KIND_ICON: Record<string, IconName> = { phone: "mobile-phone", email: "envelope", immich: "camera", ig_name: "chat", ig_user: "chat", discord: "chat", linkedin: "id-number", url: "link", account: "globe-network" };
const KIND_TAG: Record<string, string> = { ig_name: "IG", ig_user: "IG", discord: "DC", linkedin: "in" };

/** What an identifier reads as in a row: the name or number itself, nothing else (other names are Aliases). */
function idText(i: Identifier): string {
  if (i.kind === "immich") return i.label ?? "unnamed face";
  if (isInstagram(i.kind)) return i.handle ? `@${i.handle}` : i.display ?? i.value;
  return i.value;
}

function IdRow({ i, relations, onSeparate }: { i: Identifier; relations: PersonProfile["connections"]; onSeparate?: () => void }) {
  const span = i.items > 0 ? `${i.items.toLocaleString()} ${i.kind === "immich" ? "photos" : i.kind === "email" ? "mails" : "messages and calls"}, ${day(i.first_ts)} to ${day(i.last_ts)}` : "no activity";
  return (
    <Card compact className="pn-idrow">
      <Tooltip content={KIND[i.kind] ?? i.kind} placement="left">
        <Icon icon={KIND_ICON[i.kind] ?? "dot"} size={14} className={Classes.TEXT_MUTED} />
      </Tooltip>
      {KIND_TAG[i.kind] && <Tag minimal>{KIND_TAG[i.kind]}</Tag>}
      <span className="pn-id-value" title={idText(i)}>{idText(i)}</span>
      {relations.map((c) => (
        <Tag key={c.relation} minimal round title={c.since ? `since ${day(c.since)}` : undefined}>{c.relation}</Tag>
      ))}
      {i.items > 0 && (
        <Tooltip content={span} placement="left">
          <span className="pn-id-count pn-muted">{i.items.toLocaleString()} · {years(i.first_ts, i.last_ts)}</span>
        </Tooltip>
      )}
      <Popover
        placement="bottom-end"
        content={
          <Menu>
            <MenuItem icon="duplicate" text="Copy" onClick={() => navigator.clipboard?.writeText(i.kind === "immich" ? (i.label ?? i.value) : i.value)} />
            onSeparate && <MenuItem icon="split-columns" text="Not theirs" intent={Intent.DANGER} onClick={onSeparate} />
          </Menu>
        }
      >
        <Button size="small" variant="minimal" icon="more" aria-label={`Actions for ${idText(i)}`} />
      </Popover>
    </Card>
  );
}

/** Every identifier as one line, busiest first; the ones with nothing behind them fold away. */
function KnownBy({ person, reload }: { person: PersonProfile; reload: () => void }) {
  const [quiet, setQuiet] = useState(false);
  const active = person.identifiers.filter((i) => i.items > 0);
  const none = active.length === 0 ? [] : person.identifiers.filter((i) => i.items === 0);
  const shown = active.length === 0 ? person.identifiers : active;
  const row = (i: Identifier) => (
    <IdRow
      key={`${i.kind}|${i.value}`}
      i={i}
      relations={i.kind === "ig_user" ? person.connections.filter((c) => c.username.toLowerCase() === i.value) : []}
      onSeparate={person.identifiers.length > 1 ? () => send("POST", `/api/people/${person.id}/separate`, { kind: i.kind, value: i.value }).then(reload).catch(failed("Could not separate")) : undefined}
    />
  );
  const sources = new Set(person.identifiers.map((i) => (isInstagram(i.kind) ? "ig" : i.kind))).size;
  return (
    <Block title="Known by" meta={`${person.identifiers.length} in ${plural(sources, "source")}`}>
      <CardList compact bordered={false}>{shown.map(row)}</CardList>
      {none.length > 0 && (
        <>
          <Button size="small" variant="minimal" icon={quiet ? "chevron-up" : "chevron-down"} text={`${quiet ? "Hide" : "Show"} ${none.length} with no activity`} onClick={() => setQuiet(!quiet)} />
          <Collapse isOpen={quiet}>
            <CardList compact bordered={false}>{none.map(row)}</CardList>
          </Collapse>
        </>
      )}
    </Block>
  );
}

/** Every other name a source gives this person, and who gives it. */
function Aliases({ id, aliases, use, merge, reload }: { id: number; aliases: PersonProfile["aliases"]; use: (name: string) => void; merge: () => void; reload: () => void }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const add = () => {
    if (!text.trim()) return;
    setBusy(true);
    send("POST", `/api/people/${id}/aliases`, { name: text })
      .then(() => {
        setText("");
        reload();
      })
      .catch(failed("Could not add the alias"))
      .finally(() => setBusy(false));
  };
  const drop = (name: string) => {
    setBusy(true);
    send("DELETE", `/api/people/${id}/aliases`, { name })
      .then(reload)
      .catch(failed("Could not remove the alias"))
      .finally(() => setBusy(false));
  };
  return (
    <Block title="Aliases" meta={aliases.length || undefined} id="aliases">
      {aliases.length > 0 && (
        <CardList compact bordered={false}>
          {aliases.map((a) => (
            <Card key={a.name} compact className="pn-alias">
              <span className="pn-alias-name">{a.name}</span>
              <span className="pn-alias-sources">
                {a.sources.map((s) => (
                  <Tag key={s} minimal>{s}</Tag>
                ))}
                <Button size="small" variant="minimal" text="Use as name" title="Make this their name" onClick={() => use(a.name)} />
                {a.typed && <Button size="small" variant="minimal" icon="cross" title="Remove this alias" aria-label={`Remove alias ${a.name}`} disabled={busy} onClick={() => drop(a.name)} />}
              </span>
            </Card>
          ))}
        </CardList>
      )}
      <form className="pn-alias-add" onSubmit={(e) => { e.preventDefault(); add(); }}>
        <InputGroup
          size="small"
          value={text}
          onValueChange={setText}
          placeholder="Add a name they go by"
          aria-label="Add an alias"
          maxLength={200}
          rightElement={<Button size="small" variant="minimal" type="submit" icon="plus" text="Add" disabled={busy || !text.trim()} />}
        />
      </form>
      <Button size="small" variant="minimal" icon="merge-columns" text="Merge with…" title="Find the person this is also, and fold this one into them" onClick={merge} />
    </Block>
  );
}

function PhotosBlock({ state }: { state: ReturnType<typeof useLoad<PersonPhotos>> }) {
  const [more, setMore] = useState(false);
  const { data, error, reload } = state;
  if (error && !data) return <Block title="Photos"><Failed inline error={error} title="Photos unavailable" retry={reload} /></Block>;
  if (!data) return <Block title="Photos"><Loading /></Block>;
  if (!data.available) return <p className="pn-muted">Photos are unavailable: Immich could not be asked.</p>;
  if (data.photos.length === 0) return null;
  const shown = more ? data.photos : data.photos.slice(0, 12);
  return (
    <Block title="Photos" meta={data.total.toLocaleString()}>
      <div className="pn-thumbs">
        {shown.map((p) => (
          <a key={p.asset} href={inImmich(p.asset)} target="_blank" rel="noreferrer" title={`${p.date}, open in Immich`}>
            <img className="pn-thumb" loading="lazy" src={`/api/photos/${p.asset}/thumb`} alt={`photo from ${p.date}`} />
          </a>
        ))}
      </div>
      {data.photos.length > shown.length && <Button size="small" variant="minimal" icon="chevron-down" text={`Show ${data.photos.length - shown.length} more`} onClick={() => setMore(true)} />}
      {data.places.length > 0 && (
        <div className="pn-chips pn-gap-above">
          {data.places.map((p) => (
            <Tag key={p.place} minimal title={plural(p.photos, "photo")}>{p.place} · {p.photos}</Tag>
          ))}
        </div>
      )}
    </Block>
  );
}

function Profile({ id }: { id: number }) {
  const { data: person, error, reload } = useLoad<PersonProfile>(`/api/people/${id}`);
  const photos = useLoad<PersonPhotos>(`/api/people/${id}/photos`);
  useCrumb([{ label: TAB_NAMES[view.tab] ?? "Directory", to: "/people", state: { reset: true } }, person && { label: person.name }]);
  const [name, setName] = useState("");
  const [version, setVersion] = useState(0);
  const [merging, setMerging] = useState(false);
  const navigate = useNavigate();
  useEffect(() => {
    if (!person) return;
    setName(person.name);
    setVersion((v) => v + 1);
  }, [person]);

  if (!person) return error ? <Failed error={error} title="This person could not be loaded" retry={reload} /> : <Loading />;
  const change = (body: unknown) => send("POST", `/api/people/${id}`, body).then(reload).catch(failed("Could not save"));
  const firsts = person.identifiers.map((i) => i.first_ts).filter(Boolean) as string[];
  const lasts = person.identifiers.map((i) => i.last_ts).filter(Boolean) as string[];
  const byTime = (a: string, b: string) => Date.parse(a) - Date.parse(b);
  const kept = (to: number) => {
    setMerging(false);
    return to === id ? reload() : navigate(`/people/${to}`);
  };
  const meta = [
    person.is_self && "You",
    firsts.length > 0 && `First seen ${day(firsts.sort(byTime)[0])}`,
    lasts.length > 0 && `Last seen ${day(lasts.sort(byTime)[lasts.length - 1])}`,
  ].filter(Boolean).join(" · ");
  const s = person.stats;
  const figures: [string, number][] = [
    ["Last 30 days", s.lately],
    ["Texts and calls", s.texts],
    ["Instagram", s.instagram],
    ["Discord", s.discord],
    ["LinkedIn", s.linkedin],
    ["Mail", s.mails],
    ["Photos", s.photos],
  ];
  const kinds = new Set(person.identifiers.filter((i) => i.items > 0 || true).map((i) => i.kind));
  const channels = [kinds.has("phone") && "texts", kinds.has("phone") && "calls", kinds.has("ig_name") && "instagram", kinds.has("discord") && "discord", kinds.has("linkedin") && "linkedin", kinds.has("email") && "mail"].filter(Boolean) as string[];
  const hasFace = person.identifiers.some((i) => i.kind === "immich");
  const face = photos.data?.face;

  return (
    <>
      <PageHeader
        crumbs={[{ label: "People", to: "/people" }]}
        title={<EditableText value={name} onChange={setName} onConfirm={(v) => v.trim() && v !== person.name && change({ name: v })} selectAllOnFocus />}
        meta={meta}
      >
        <Popover
          placement="bottom-end"
          content={
            <Menu>
              {!person.is_self && person.name_rank >= 100 && person.identifiers.some((i) => i.kind === "immich" && i.label) && (
                <MenuItem icon="reset" text="Use Immich name" onClick={() => change({ default_name: true })} />
              )}
              {!person.is_self && <MenuItem icon={person.hidden ? "eye-open" : "eye-off"} text={person.hidden ? "Unhide" : "Hide (not a person)"} onClick={() => change({ hidden: !person.hidden })} />}
            </Menu>
          }
        >
          <Button variant="minimal" icon="more" text="Actions" />
        </Popover>
      </PageHeader>

      <Dialog isOpen={merging} onClose={() => setMerging(false)} title="Merge with…" icon="merge-columns">
        <DialogBody>
          <p className="pn-muted">Find the person this is also, and fold {person.name} into them.</p>
          <MergeInto id={id} done={kept} />
        </DialogBody>
      </Dialog>

      {person.hidden && (
        <Callout intent={Intent.WARNING} compact icon="eye-off" className="pn-gap-below">
          <div className="pn-banner">
            <span>Hidden: not counted as a person.</span>
            <Button size="small" variant="minimal" text="Unhide" onClick={() => change({ hidden: false })} />
          </div>
        </Callout>
      )}

      <div className="pn-ident">
        {face && <FaceTile face={face} />}
        <div className="pn-ident-main">
          {person.aliases.length > 0 && (
            <div className="pn-ident-alias">
              <span className="pn-meta">Also</span>
              {person.aliases.slice(0, 2).map((a) => (
                <Tag key={a.name} minimal>{a.name}</Tag>
              ))}
              {person.aliases.length > 2 && (
                <a href="#aliases" onClick={(e) => { e.preventDefault(); document.getElementById("aliases")?.scrollIntoView({ behavior: "smooth", block: "start" }); }}>
                  <Tag minimal interactive>+{person.aliases.length - 2}</Tag>
                </a>
              )}
            </div>
          )}
          <Stats>
            {figures.filter(([, n]) => n > 0).map(([label, n]) => (
              <Stat key={label} label={label} value={n.toLocaleString()} />
            ))}
          </Stats>
        </div>
      </div>

      {!person.is_self && <Matches id={id} version={version} merged={kept} />}

      <div className="pn-profile">
        <div className="pn-profile-main">
          {person.months.length > 1 && (
            <Block title="Activity" meta="messages and mail per month">
              <Months months={person.months} />
            </Block>
          )}
          {hasFace && <PhotosBlock state={photos} />}
          {!person.is_self && (
            <Block title="History">
              <History key={version} id={id} channels={channels} />
            </Block>
          )}
        </div>
        <aside className="pn-profile-rail">
          <Aliases id={id} aliases={person.aliases} use={(n) => change({ name: n })} merge={() => setMerging(true)} reload={reload} />
          <KnownBy person={person} reload={reload} />
          {!person.is_self && <MentionsBlock id={id} name={person.name} />}
          {hasFace && (
            <Block title="Connections" meta="people in the same photos">
              <Connections key={version} id={id} />
            </Block>
          )}
        </aside>
      </div>
    </>
  );
}

// ---------- connections: who is in pictures with whom ----------
function Pictures({ pair }: { pair: Pair }) {
  return (
    <div className="pn-pair-pictures">
      {pair.assets.map((p) => (
        <a key={p.asset} href={inImmich(p.asset)} target="_blank" rel="noreferrer" title={`${p.date}, open in Immich`}>
          <img className="pn-thumb" loading="lazy" src={`/api/photos/${p.asset}/thumb`} alt={`both in a photo from ${p.date}`} />
        </a>
      ))}
    </div>
  );
}

/** One line per pair (the other person, for one person's connections): faces, names, how many photos, the last year;
 *  a click opens the dates and the newest pictures under it. */
function ConnectionRows({ pairs, faces, focus, limit, kind = "photos" }: { pairs: Pair[]; faces: Pairs["faces"]; focus?: number; limit: number; kind?: ConnectionKind }) {
  const [open, setOpen] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  const top = Math.max(1, ...pairs.map((p) => p.photos));
  const shown = all ? pairs : pairs.slice(0, limit);
  const who = (p: Pair["a"]) => (
    <>
      <Avatar face={faces[p.id]} size={24} />
      <Link to={`/people/${p.id}`} onClick={(e) => e.stopPropagation()}>{p.name}</Link>
    </>
  );
  return (
    <>
      <CardList compact bordered={false}>
        {shown.map((p) => {
          const key = `${p.a.id}-${p.b.id}`;
          const isOpen = open === key;
          const toggle = () => setOpen(isOpen ? null : key);
          return (
            <Card key={key} compact interactive className="pn-conn-row" role="button" tabIndex={0} aria-expanded={isOpen} onClick={toggle} onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), toggle())}>
              <div className="pn-conn-line">
                {focus === undefined && <>{who(p.a)}<Icon icon="link" size={12} className={Classes.TEXT_MUTED} /></>}
                {who(p.b)}
                <ProgressBar className="pn-conn-bar" value={p.photos / top} animate={false} stripes={false} aria-label={strength(p, kind)} />
                <span className="pn-conn-count" title={strength(p, kind)}>{p.photos.toLocaleString()}</span>
                <span className="pn-conn-year pn-muted">{yearOf(p.last)}</span>
              </div>
              <Collapse isOpen={isOpen}>
                <div className="pn-conn-more" onClick={(e) => e.stopPropagation()}>
                  <div className="pn-meta">{strength(p, kind)} · {p.first === p.last ? day(p.last) : `${day(p.first)} – ${day(p.last)}`}{p.shared ? " · counted for each of several people with a shared name" : ""}</div>
                  {p.assets.length > 0 && <Pictures pair={p} />}
                </div>
              </Collapse>
            </Card>
          );
        })}
      </CardList>
      {shown.length < pairs.length && <Button size="small" variant="minimal" icon="chevron-down" text={`Show all ${pairs.length}`} onClick={() => setAll(true)} />}
    </>
  );
}

/** One person's photo connections, on their profile. */
function Connections({ id }: { id: number }) {
  const { data, error, reload } = useLoad<Pairs>(`/api/people/${id}/connections`);
  if (error && !data) return <Failed inline error={error} title="Connections unavailable" retry={reload} />;
  if (!data) return <Loading />;
  if (!data.available) return <Empty>Photos are unavailable: Immich could not be asked.</Empty>;
  if (!data.pairs.length) return <Empty>No photo has two named faces with this person in it.</Empty>;
  return (
    <>
      <ConnectionRows pairs={data.pairs} faces={data.faces ?? {}} focus={id} limit={10} />
      {data.total > data.pairs.length && <p className="pn-meta">The {data.pairs.length} strongest of {data.total.toLocaleString()}.</p>}
    </>
  );
}

/** Photos and names in messages as one list of pairs. `photos` of a pair is its strength for the kind shown. */
function mergePairs(kind: ConnectionKind, photos: Pairs | null, messages: MessagePairs | null): Pair[] {
  const key = (a: { id: number }, b: { id: number }) => (a.id < b.id ? `${a.id}-${b.id}` : `${b.id}-${a.id}`);
  const out = new Map<string, Pair>();
  if (kind !== "messages" && photos?.available) {
    for (const p of photos.pairs) out.set(key(p.a, p.b), { ...p, pics: p.photos, msgs: 0 });
  }
  if (kind !== "photos" && messages) {
    for (const m of messages.pairs) {
      const k = key(m.a, m.b);
      const have = out.get(k);
      if (have) {
        have.msgs = m.messages;
        have.shared = m.shared;
        have.first = m.first < have.first ? m.first : have.first;
        have.last = m.last > have.last ? m.last : have.last;
      } else {
        out.set(k, { a: m.a, b: m.b, photos: 0, pics: 0, msgs: m.messages, shared: m.shared, first: m.first, last: m.last, assets: [] });
      }
    }
  }
  const all = [...out.values()].map((p) => ({ ...p, photos: kind === "photos" ? p.pics ?? 0 : kind === "messages" ? p.msgs ?? 0 : (p.pics ?? 0) + (p.msgs ?? 0) }));  // both and overlay: added together
  // overlay: messages are drawn on the photo network, so a pair never seen together in a photo is left out
  return all.filter((p) => p.photos > 0 && (kind !== "overlay" || (p.pics ?? 0) > 0)).sort((a, b) => b.photos - a.photos);
}

/** The strongest pairs among everyone, from photos, names in messages, or both. */
function AllConnections() {
  const [kind, setKind] = useState<ConnectionKind>(view.source);
  const [mode, setMode] = useState(view.connections);
  const photos = useLoad<Pairs>(kind === "messages" ? null : "/api/people/connections");
  const messages = useLoad<MessagePairs>(kind === "photos" ? null : "/api/people/mentions/graph");
  const wants = [kind !== "messages" && photos, kind !== "photos" && messages].filter(Boolean) as { data: unknown; error: unknown; reload: () => void }[];
  const failedOne = wants.find((w) => w.error && !w.data);
  const pairs = useMemo(() => mergePairs(kind, photos.data, messages.data), [kind, photos.data, messages.data]);
  const switcher = (
    <div className="pn-gap-below pn-row">
      <SegmentedControl
        aria-label="Connections from"
        inline
        options={[
          { label: "Photos", value: "photos" },
          { label: "Messages", value: "messages" },
          { label: "Overlay", value: "overlay" },
          { label: "Both", value: "both" },
        ]}
        value={kind}
        onValueChange={(v) => setKind((view.source = v as ConnectionKind))}
      />
      <SegmentedControl
        aria-label="Show connections as"
        inline
        options={[
          { label: "Map", value: "map" },
          { label: "List", value: "list" },
        ]}
        value={mode}
        onValueChange={(v) => setMode((view.connections = v))}
      />
      <span className="pn-meta">
        {kind === "photos" ? "people in the same photos" : kind === "messages" ? "names in messages (People → Names in messages)" : kind === "both" ? "photos and names in messages added together" : "messages drawn over the photo network (pairs that share a photo)"}
      </span>
    </div>
  );
  if (failedOne) return <>{switcher}<Failed inline error={failedOne.error} title="Connections unavailable" retry={failedOne.reload} /></>;
  if (wants.some((w) => !w.data)) return <>{switcher}<Loading /></>;
  const photosGone = kind !== "messages" && photos.data && !photos.data.available;
  if (!pairs.length) {
    return (
      <>
        {switcher}
        <Empty>
          {photosGone && (kind === "photos" || kind === "overlay")
            ? "Photos are unavailable: Immich could not be asked."
            : kind === "photos" || kind === "overlay"
              ? "No photo has two named faces."
              : "No connections yet: names in messages count once a whole name is matched or you confirm one."}
        </Empty>
      </>
    );
  }
  const total =
    pairs.length +
    (kind !== "messages" && photos.data ? Math.max(0, photos.data.total - photos.data.pairs.length) : 0) +
    (kind !== "photos" && messages.data ? Math.max(0, messages.data.total - messages.data.pairs.length) : 0);
  const faces = photos.data?.faces ?? {};
  return (
    <>
      {switcher}
      {photosGone && kind !== "overlay" && <p className="pn-meta pn-gap-below">Photos are unavailable (Immich could not be asked), so only names in messages are shown.</p>}
      {mode === "map" ? (
        <PeopleNetwork key={kind} kind={kind} pairs={pairs} total={total} pictures={(p) => (p.assets.length ? <Pictures pair={p} /> : null)} />
      ) : (
        <>
          <ConnectionRows pairs={pairs} faces={faces} limit={40} kind={kind} />
          {total > pairs.length && <p className="pn-meta">The {pairs.length} strongest of {total.toLocaleString()}.</p>}
        </>
      )}
    </>
  );
}

const TAB_NAMES: Record<string, string> = { list: "Directory", connections: "Connections", review: "Potential matches", mentions: "Names in messages", merges: "Merge history" };

export default function PeoplePage() {
  const { id } = useParams();
  const asked = new URLSearchParams(useLocation().search).get("tab");
  const [tabId, setTabId] = useState(view.tab);
  useEffect(() => {
    // links to a tab arrive here with ?tab=
    if (asked && TAB_NAMES[asked]) {
      view.tab = asked;
      setTabId(asked);
    }
  }, [asked]);
  const [resets, setResets] = useState(0);
  // clicking a tab, even the one already open, starts its search again; the old text is dropped before the tab is shown
  const fresh = (e: React.MouseEvent) => {
    const tab = (e.target as HTMLElement).closest<HTMLElement>('[role="tab"]')?.dataset.tabId;
    if (tab !== "list" && tab !== "merges") return;
    view.q = "";
    setResets((n) => n + 1);
  };
  useCrumb([!id && { label: TAB_NAMES[tabId], ...(tabId === "list" ? { to: "/people", state: { reset: true } } : {}) }]);
  if (id) return <Profile key={id} id={Number(id)} />;
  return (
    <>
      <PageHeader title="People" />
      <div onClickCapture={fresh}>
      <Tabs id="people" renderActiveTabPanelOnly selectedTabId={tabId} onChange={(tab) => {
          view.tab = String(tab);
          setTabId(String(tab));
        }} className="pn-pagetabs">
        <Tab id="list" title="Directory" panel={<Directory reset={resets} />} />
        <Tab id="connections" title="Connections" panel={<AllConnections />} />
        <Tab id="review" title="Potential matches" panel={<Review />} />
        <Tab id="mentions" title="Names in messages" panel={<Mentions />} />
        <Tab id="merges" title="Merge history" panel={<Merges reset={resets} />} />
      </Tabs>
      </div>
    </>
  );
}
