import { partsOf } from "./zone";
export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export function signIn(): never {
  const next = window.location.pathname + window.location.search;
  window.location.href = `/api/auth/login?next=${encodeURIComponent(next)}`;
  throw new ApiError(401, "redirecting to sign-in");
}

export async function api<T>(path: string): Promise<T> {
  const res = await fetch(path, { credentials: "same-origin", headers: { Accept: "application/json" } });
  if (res.status === 401) signIn();
  if (!res.ok) {
    let msg = res.statusText;
    try {
      msg = (await res.json()).error ?? msg;
    } catch {
      /* not json */
    }
    throw new ApiError(res.status, msg);
  }
  return res.json() as Promise<T>;
}

export interface Me {
  username: string;
  name: string | null;
  email: string | null;
  groups: string[];
}

export interface Insight {
  key: string;
  kind: "stale" | "unusual" | "link" | "thisday";
  day: string | null;
  title: string;
  body: string;
}

export interface WeekItem {
  metric: string;
  label: string;
  unit: string;
  total: boolean;
  value: number;
  usual: number | null;
  days: number;
}

export interface Recent {
  days: string[]; // oldest first, today last
  rows: { metric: string; label: string; unit: string; total: boolean; values: (number | null)[]; value: number | null; usual: number | null }[];
}

export interface Place {
  place: string;
  label: string | null;
  visits: number;
  hours: number;
  last: string;
  lat: number;
  lon: number;
}

type Figures = Record<string, number | null>;

export interface Compared {
  through: string;
  days: number;
  before_days: number;
  now: Figures;
  usual: Figures;
}

type Rows = ({ date: string; days?: number } & Record<string, number | string | null | undefined>)[];

export interface InterestTerm {
  term: string;
  days: number;
  before: number;
  now: number; // share of days, percent
  usual: number;
}

export interface Patterns {
  ran: string | null;
  patterns: {
    day: { figures: Compared | null; daily: Rows; monthly: Rows };
    sleep: {
      figures: (Compared & { weekend_shift: number | null; week: { nights: number; usual_hours: number | null; short: number } }) | null;
      daily: Rows;
      monthly: Rows;
    };
    interests: {
      through: string;
      from: string;
      active: number;
      before_active: number;
      rising: InterestTerm[];
      new: InterestTerm[];
      faded: InterestTerm[];
      years: { year: number; active: number; terms: { term: string; days: number }[] }[];
    } | null;
  } | null;
}

export interface Insights {
  ran: string | null;
  problems: string[];
  insights: Insight[];
  recent: Recent | null;
  week: { week: string; items: WeekItem[]; narrative: string | null } | null;
  month: { month: string; items: WeekItem[]; narrative: string | null } | null;
  trips: { start_day: string; end_day: string; seen: number; km: number; lat: number; lon: number; places: string | null; ongoing: boolean }[];
  places: Place[];
}

export interface AskRecord {
  kind: string;
  when: string | null;
  title: string | null;
  text: string | null;
  link: string | null;
  ref?: string;
}

/** What a step of the model's work may show: a query and its rows, a search, or a record read in full. */
export interface AskDetail {
  id?: string;
  db?: string;
  query?: string;
  columns?: string[];
  rows?: unknown[][];
  truncated?: boolean;
  plan?: { words?: string[]; people?: string[]; from?: string | null; to?: string | null; sources?: string[] };
  records?: string[];
  ref?: string;
  text?: string;
}

export interface AskStep {
  tool: string;
  args: Record<string, unknown>;
  ok: boolean;
  summary: string;
  seconds: number;
  detail: AskDetail | null;
}

export interface AskTurn {
  n: number;
  question: string;
  answer: string | null;
  /** the model that answered (null for turns from before the choice existed) */
  model: string | null;
  state: "waiting" | "running" | "done" | "error" | "interrupted";
  error: string | null;
  steps: AskStep[];
  /** found by search, cited in the answer as [r1] */
  records: Record<string, AskRecord>;
  seconds: number;
  /** questions in line before this one */
  ahead: number | null;
}

export interface AskThread {
  id: string;
  title: string;
  created: string;
  updated: string;
  turns: AskTurn[];
}

export interface AskThreadBrief {
  id: string;
  title: string;
  updated: string;
  state: AskTurn["state"] | null;
}

export interface AskStatus {
  available: boolean;
  model: string;
  /** what may be chosen; the first is the default */
  models: string[];
  /** short note per model, from the server's configuration */
  notes?: Record<string, string>;
  sql: boolean;
  waiting: number;
}

export interface Overview {
  tables: Record<string, number | null>;
  pipeline: { state: string; finished?: string | null; failed?: string | null; steps?: Record<string, number> };
}

export interface ManifestRow {
  id: number;
  received_at: string;
  original_name: string;
  size_bytes: number;
  kind: string;
  status: "filed" | "needs_parser" | "duplicate" | "imported" | "error";
  uploaded_by: string | null;
  detail: string | null;
  account: string | null;
}

export function formatBytes(n: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

export async function send<T>(method: "POST" | "DELETE", path: string, body?: unknown): Promise<T | null> {
  const res = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) signIn();
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      const d = j.detail ?? j.error ?? msg;
      // FastAPI validation errors come as a list of objects: never show "[object Object]"
      msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => (x && typeof x === "object" && "msg" in x ? `${(x.loc ?? []).join(".")}: ${x.msg}` : String(x))).join("; ") : JSON.stringify(d);
    } catch {
      /* not json */
    }
    throw new ApiError(res.status, msg);
  }
  return res.status === 204 ? null : ((await res.json()) as T);
}

/** YYYY-MM-DD in the chosen time zone (Settings; the browser's by default) */
export function isoDay(d: Date): string {
  const p = partsOf(d.getTime());
  return `${p.y}-${String(p.m).padStart(2, "0")}-${String(p.d).padStart(2, "0")}`;
}

export interface Device {
  id: number;
  name: string;
  kind: string;
  scopes: string[] | null; // what the token may send; null: everything (made before scopes existed)
  created_at: string;
  last_seen: string | null;
  points: number;
}

export interface Visit {
  place: string | null; // set on visits worked out from the location track
  start_ts: string;
  end_ts: string;
  label: string | null;
  lat: number | null;
  lon: number | null;
}

export interface Task {
  id: string;
  project: string | null;
  title: string;
  content: string | null;
  status: number;
  priority: number;
  due_at: string | null;
  completed_at: string | null;
  all_day: boolean;
  repeats: boolean;
  tags: string[];
  due_day?: string | null;
  done?: boolean;
}

export interface HealthMeasure {
  key: string;
  title: string;
  unit: string;
  group: string;
  mark: "bar" | "line";
  points: { date: string; value: number | null; days: number }[];
  average: number | null;
  before: number | null;
  latest: { date: string; value: number } | null;
  last_seen: string | null;
}

export interface HealthView {
  bucket: "day" | "week" | "month";
  newest_sample: string | null;
  stale: boolean;
  measures: HealthMeasure[];
  nights: { date: string; start: string; end: string; naps: number; stages: Record<"deep" | "light" | "rem" | "awake", number> }[];
  workouts: { start: string; source: string; kind: string; minutes: number; km: number | null; kcal: number | null; bpm: number | null }[];
  body: { date: string; weight: number; fat: number | null }[];
}

export interface TaskList {
  sync: { ran: string; ok: boolean; detail: string; good: string | null } | null;
  open: Record<"overdue" | "today" | "upcoming" | "later" | "undated", Task[]>;
  completed: Task[];
  completed_total: number;
}

export interface Source {
  id: string;
  name: string;
  group: string;
  automatic: boolean;
  how: string;
  records: number | null;
  last: string | null;
  ago_days: number | null;
  state: "ok" | "empty" | "due" | "failing" | "unknown";
  note: string | null;
}

export interface ExportDue {
  label: string;
  last: string | null;
  days: number | null;
  every_months: number;
  overdue: boolean;
}

export interface Watched {
  item_id: string;
  played_at: string;
  kind: string;
  title: string;
  series: string | null;
  season: number | null;
  episode: number | null;
  watched_s: number;
  finished: boolean;
}

export interface Played {
  ts: string;
  title: string | null;
  url: string | null;
  detail: string | null; // artist | album | time listened
}

export interface DayChat {
  id: string;
  title: string;
  first: string;
  prompts: number;
  models: string[];
  asked: string | null;
}

/** Time at a screen: all of it, or the computers' or the phone's share. */
export interface Screen {
  seconds: number;
  apps: { app: string; device: string; seconds: number }[];
  blocks: { start: string; end: string; apps: string[] }[];
}

export interface Day {
  screen: Screen & { desktop: Screen; mobile: Screen; unlocks: number };
  phone: {
    notifications: number;
    copies: number;
    apps: { app: string; total: number; only_here: number }[];
    list: { ts: string; app: string; title: string; body: string }[];
    media: { ts: string; app: string; title: string; body: string }[];
    states: { ts: string; kind: string; app: string; title: string; body: string }[];
  };
  weather: { code: number | null; high_f: number | null; low_f: number | null; rain_in: number | null; sun_h: number | null } | null;
  tasks: Task[];
  watched: Watched[];
  music: Played[];
  chats: DayChat[];
  health: { type: string; unit: string | null; samples: number; min: number | null; avg: number | null; max: number | null }[];
  sleep: { start_ts: string; end_ts: string; device: string | null }[];
  activity: { ts: string; account: string; product: string; title: string | null; url: string | null }[];
  events: { start_ts: string; end_ts: string | null; all_day: boolean; account: string; calendar: string | null; summary: string | null; location: string | null; recurring: boolean }[];
  metrics: { source: string; account: string; metric: string; value: number }[];
  date: string;
  location: { points: number; first: string | null; last: string | null; metres: number };
  visits: Visit[];
  messages: { ts: string; channel: string; direction: string; address: string; contact: string | null; body: string | null }[];
  calls: { ts: string; direction: string; address: string; contact: string | null; duration_s: number }[];
  photos: { asset_id: string; media_type: string; timestamp_utc: string; latitude: number | null; longitude: number | null; city: string | null; state: string | null }[] | null;
  transactions: { timestamp_utc: string; amount: number; payee: string | null; description: string | null; institution: string | null; is_transfer: boolean; refunded: boolean; spending: boolean }[] | null;
  /** The last day the bank feed covers. */
  bank_through: string | null;
  emails: { message_id: string; timestamp_utc: string; direction: string; from_addr: string | null; from_name: string | null; subject: string | null; mailbox: string }[] | null;
  thumbnails: boolean;
}

export interface MapData {
  stamp: string | null;
  points: { ts: string; source: string; device: string; lat: number; lon: number }[];
  visits: Visit[];
  latest: { ts: string; device: string; battery_pct: number | null; lat: number; lon: number } | null;
  photos: { asset_id: string; local_date: string; latitude: number; longitude: number }[] | null;
  thumbnails: boolean;
}

export interface MapPlace {
  place: string | null; // set on places worked out from the location track
  label: string | null;
  visits: number;
  hours: number;
  last: string;
  lat: number;
  lon: number;
}

export interface FaceExample {
  asset: string;
  date: string;
  distance: number;
  box: [number, number, number, number]; // pixels of a width x height picture
  width: number;
  height: number;
}

export interface FaceSearch {
  detected: number;
  faces: {
    box: [number, number, number, number]; // fractions of the picture sent
    score: number;
    people: { person: string | null; name: string | null; distance: number; strength: "strong" | "possible" | "weak"; matches: number; examples: FaceExample[] }[];
    social: SocialFace[];
  }[];
}

async function sendPicture(path: string, picture: Blob): Promise<Response> {
  const res = await fetch(path, { method: "POST", credentials: "same-origin", headers: { "Content-Type": picture.type || "application/octet-stream" }, body: picture });
  if (res.status === 401) signIn();
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const body = await res.json();
      msg = body.detail ?? body.error ?? msg;
    } catch {
      /* not json */
    }
    throw new ApiError(res.status, msg);
  }
  return res;
}

export interface SocialFace {
  id: number;
  distance: number;
  strength: "strong" | "possible" | "weak";
  source: string;
  kind: string;
  thread: string | null;
  sender: string | null;
  title: string | null;
  date: string | null;
}

export async function searchFaces(picture: Blob): Promise<FaceSearch> {
  return (await sendPicture("/api/faces/search", picture)).json() as Promise<FaceSearch>;
}

export async function convertPicture(original: Blob): Promise<Blob> {
  return (await sendPicture("/api/faces/convert", original)).blob();
}

export interface PersonBrief {
  id: number;
  name: string;
  is_self: boolean;
  hidden: boolean;
  messages: number;
  texts: number; // texts and calls on their phone numbers
  ig_dms: number;
  discord_msgs: number;
  mails: number;
  photos: number;
  reels_sent?: number;
  reels_received?: number;
  last: string | null;
  kinds: string[];
  instagram?: Instagram[];
  sources?: number;
  points?: number;
  lately?: Record<"30" | "90" | "365", number>;
  /** a face of theirs to cut out of a library photo (Immich's chosen one first), when they have one */
  face?: { asset: string; box: [number, number, number, number]; width: number; height: number } | null;
}

export interface Instagram {
  handle: string | null;
  display: string | null;
  inferred: boolean; // the handle is only known because one account has this display name
}

export interface Identifier extends Partial<Instagram> {
  kind: string;
  value: string;
  label: string | null;
  items: number;
  first_ts: string | null;
  last_ts: string | null;
  recent_30?: number;
}

export interface PeopleList {
  total: number;
  people: PersonBrief[];
  refreshed: string | null;
  refreshing: boolean;
  error: string | null;
}

export interface PersonCard extends PersonBrief {
  identifiers: Identifier[];
  relations: string[];
  latest: { ts: string; text: string } | null;
}

export interface Suggestion {
  reason: string;
  a: PersonCard;
  b: PersonCard;
}

export interface Match {
  reason: string;
  person: PersonCard;
}

export interface MergeRecord {
  id: number;
  at: string | null;
  name: string;
  into: { id: number; name: string };
  identifiers: Identifier[];
}

export interface MentionSample {
  src: "message" | "email";
  rec: string;
  ts: string;
  direction: "in" | "out"; // out: you wrote it
  shown: string;
  snippet: string;
}

export type MentionContext =
  | { kind: "message"; channel: string; items: { ts: string; direction: string; who: string | null; text: string; here: boolean }[] }
  | { kind: "email"; subject: string | null; from: string | null; to: string[]; direction: string; ts: string; text: string };

export interface MentionItem {
  key: string;
  shown: string;
  with: { id: number; name: string } | null; // whose conversation it was said in
  n: number;
  sent: number;
  received: number;
  last: string;
  status: "proposed" | "ambiguous";
  candidates: { id: number; name: string; score: number; reason: string }[];
  samples: MentionSample[];
}

export interface MentionReview {
  total: number;
  reviewed: number;
  single_words_held_back: number;
  items: MentionItem[];
}

export interface MentionStatus {
  scanned: string | null;
  mentions: number;
  running: boolean;
  error: string | null;
  last: { found: number; full: boolean; proton: boolean; names: number } | null;
}

export interface MentionCounted {
  auto: { key: string; shown: string; person: { id: number; name: string } | null; n: number; talks: number; last: string }[];
  decided: { key: string; shown: string; verdict: "person" | "other" | "not_name" | "unsure"; persons: { id: number; name: string }[]; with: { id: number; name: string } | null; at: string; n: number }[];
}

export interface MentionLink {
  id: number;
  name: string;
  n: number;
  sent: number;
  received: number;
  last: string;
  /** counted for every person the words may mean, not only this one */
  shared: boolean;
}

/** `named_by`: people in whose conversations this person was named; `names`: people named in this person's conversations. */
export interface PersonMentions {
  named_by: MentionLink[];
  names: MentionLink[];
}

export type Channel = "texts" | "instagram" | "discord" | "linkedin" | "mail";

export interface PersonProfile {
  id: number;
  name: string;
  name_rank: number; // 100: typed by hand
  is_self: boolean;
  hidden: boolean;
  identifiers: Identifier[];
  months: { month: string; n: number; by: Partial<Record<Channel, number>> }[];
  connections: { relation: string; username: string; since: string | null }[];
  /** every other name a source gives them, with the sources that use it */
  aliases: { name: string; sources: string[]; typed: boolean }[];
  stats: { lately: number; texts: number; instagram: number; discord: number; linkedin: number; mails: number; photos: number };
}

/** The library part of a profile, read apart because Immich may be slow or away. */
export interface PersonPhotos {
  available: boolean;
  total: number;
  photos: { asset: string; date: string }[];
  places: { place: string; photos: number }[];
  face: NonNullable<PersonBrief["face"]> | null;
}

export interface Pair {
  a: { id: number; name: string; is_self?: boolean };
  b: { id: number; name: string; is_self?: boolean };
  /** the strength of the pair in the map being shown: photos, mentions, or both added */
  photos: number;
  /** of that strength: photos together, and names in messages (a map of one kind leaves the other out) */
  pics?: number;
  msgs?: number;
  /** names in messages are counted for several people with the same name */
  shared?: boolean;
  first: string;
  last: string;
  assets: { asset: string; date: string }[]; // the newest few
}

/** Connections made by names in messages (GET /api/people/mentions/graph). */
export interface MessagePairs {
  available: boolean;
  total: number;
  pairs: { a: Pair["a"]; b: Pair["b"]; messages: number; sent: number; received: number; shared: boolean; first: string; last: string }[];
}

export type ConnectionKind = "photos" | "messages" | "both" | "overlay";

export interface Pairs {
  available: boolean;
  total: number;
  /** a face for each person on the list, by person id */
  faces: Record<string, NonNullable<PersonBrief["face"]>>;
  pairs: Pair[];
}

export interface HistoryItem {
  ts: string;
  kind: string;
  direction: string;
  who: string | null;
  text: string | null;
}

export interface DocumentCard {
  id: number;
  title: string;
  created: string;
  added: string | null;
  correspondent: number | null;
  doctype: number | null;
  tags: number[];
  archived: boolean;
  pages: number | null;
  mime: string | null;
  file: string | null;
  snippet: string | null;
  deleted?: string | null;
}

export interface DocumentList {
  total: number;
  page: number;
  pages: number;
  documents: DocumentCard[];
}

export interface DocumentLabel {
  id: number;
  name: string;
  color: string | null;
  count: number | null;
}

export interface DocumentMeta {
  tags: DocumentLabel[];
  correspondents: DocumentLabel[];
  types: DocumentLabel[];
}

export interface DocumentDetail extends DocumentCard {
  text: string;
  notes: { id: number; note: string; created: string }[];
}

export interface DocumentTask {
  id: string;
  number: number;
  status: string;
  file: string | null;
  at: string | null;
  error: string | null;
  acknowledged: boolean | null;
}
