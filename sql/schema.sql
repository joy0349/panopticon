-- Panopticon serving database. Run as postgres; idempotent.
create extension if not exists postgis;
create extension if not exists vector;
create extension if not exists pg_trgm;

do $$ begin
  if not exists (select from pg_roles where rolname = 'collector') then create role collector login; end if;
  if not exists (select from pg_roles where rolname = 'portal') then create role portal login; end if;
end $$;

create table if not exists manifest (
  id            bigserial primary key,
  sha256        text not null,
  original_name text not null,
  size_bytes    bigint not null,
  kind          text not null,
  status        text not null check (status in ('filed', 'needs_parser', 'duplicate', 'imported', 'error')),
  stored_path   text,
  uploaded_by   text,
  received_at   timestamptz not null default now(),
  detail        text
);
-- which of several accounts an export came from (chosen at upload, or read from the export)
alter table manifest add column if not exists account text;
create unique index if not exists manifest_sha256_unique on manifest (sha256) where status <> 'duplicate';
create index if not exists manifest_received_at on manifest (received_at desc);

grant connect on database panopticon to collector, portal;
grant usage on schema public to collector, portal;
grant select, insert, update on manifest to collector;
grant usage on sequence manifest_id_seq to collector;
grant select on manifest to portal;
grant update (account, detail) on manifest to portal;

-- ---------- Phase 1: devices, location, communications ----------
create table if not exists devices (
  id           bigserial primary key,
  name         text not null unique,
  kind         text not null default 'phone',
  token_sha256 bytea not null unique,
  created_by   text,
  created_at   timestamptz not null default now(),
  last_seen    timestamptz
);
-- what the token may send (location | health | activity | phone); null: everything, as before scopes existed
alter table devices add column if not exists scopes text[];

create table if not exists location_points (
  id          bigserial primary key,
  ts          timestamptz not null,
  geom        geography(Point, 4326) not null,
  accuracy_m  real,
  altitude_m  real,
  speed_mps   real,
  battery_pct smallint,
  source      text not null,          -- owntracks | google-timeline
  device      text not null default '',
  manifest_id bigint references manifest(id),
  unique (source, device, ts)
);
create index if not exists location_points_ts on location_points (ts);

create table if not exists visits (
  id          bigserial primary key,
  start_ts    timestamptz not null,
  end_ts      timestamptz not null,
  geom        geography(Point, 4326),
  place_id    text,
  label       text,
  source      text not null,
  manifest_id bigint references manifest(id),
  unique (source, start_ts, end_ts)
);
create index if not exists visits_start on visits (start_ts);

create table if not exists messages (
  id          bigserial primary key,
  ts          timestamptz not null,
  channel     text not null,          -- sms | mms
  direction   text not null,          -- in | out | other
  address     text not null,          -- counterpart, normalised
  contact     text,
  body        text,
  source      text not null,
  dedupe      bytea not null unique,
  manifest_id bigint references manifest(id)
);
create index if not exists messages_ts on messages (ts);
create index if not exists messages_address on messages (address);

create table if not exists calls (
  id          bigserial primary key,
  ts          timestamptz not null,
  direction   text not null,          -- in | out | missed | rejected | blocked | voicemail | other
  address     text not null,
  contact     text,
  duration_s  integer not null default 0,
  source      text not null,
  dedupe      bytea not null unique,
  manifest_id bigint references manifest(id)
);
create index if not exists calls_ts on calls (ts);

-- files already taken from the phone's Syncthing folder (path + size + mtime)
create table if not exists phone_files (
  path      text not null,
  size      bigint not null,
  mtime     double precision not null,
  taken_at  timestamptz not null default now(),
  primary key (path, size, mtime)
);

grant select, insert, update, delete on devices to portal;
grant usage on sequence devices_id_seq to portal;
grant select, insert on location_points to portal, collector;
grant usage on sequence location_points_id_seq to portal, collector;
grant select on visits, messages, calls to portal;
grant select, insert on visits, messages, calls to collector;
grant usage on sequence visits_id_seq, messages_id_seq, calls_id_seq to collector;
grant select, insert on phone_files to collector;

-- exports copied out of Dropbox; removed_at once the Dropbox copy was deleted
create table if not exists drive_files (
  drive_id   text primary key,
  path       text not null,
  size       bigint not null,
  modtime    text not null,
  sha256     text not null,
  taken_at   timestamptz not null default now(),
  removed_at timestamptz
);
grant select, insert, update on drive_files to collector;
grant select on drive_files to portal;
-- an export folder is taken once its listing has stayed the same since `since`
create table if not exists drive_folders (
  folder    text primary key,
  signature text not null,
  since     timestamptz not null default now()
);
grant select, insert, update on drive_folders to collector;

-- ---------- Phase 1: Google Takeout ----------
create table if not exists activity (
  id          bigserial primary key,
  ts          timestamptz not null,
  source      text not null,          -- google
  account     text not null default '',
  product     text not null,          -- chrome | youtube | search | maps | keep | saved places | ...
  title       text,
  url         text,
  detail      text,
  dedupe      bytea not null,
  manifest_id bigint references manifest(id),
  unique (account, dedupe)
);
create index if not exists activity_ts on activity (ts);

create table if not exists calendar_events (
  id          bigserial primary key,
  start_ts    timestamptz not null,
  end_ts      timestamptz,
  all_day     boolean not null default false,
  source      text not null,
  calendar    text,
  summary     text,
  location    text,
  description text,
  rrule       text,                   -- recurring events are stored once, not expanded
  account     text not null default '',
  dedupe      bytea not null,
  manifest_id bigint references manifest(id),
  unique (account, dedupe)
);
create index if not exists calendar_events_start on calendar_events (start_ts);

create table if not exists contacts (
  id          bigserial primary key,
  source      text not null,
  name        text,
  emails      text[] not null default '{}',
  phones      text[] not null default '{}',
  org         text,
  birthday    text,
  account     text not null default '',
  dedupe      bytea not null,
  manifest_id bigint references manifest(id),
  unique (account, dedupe)
);

create table if not exists emails (
  id          bigserial primary key,
  ts          timestamptz not null,
  source      text not null,          -- gmail | outlook (.pst files)
  account     text not null default '',
  message_id  text not null,
  thread_id   text,
  direction   text not null,          -- received | sent
  from_addr   text,
  from_name   text,
  to_addrs    text[] not null default '{}',
  cc_addrs    text[] not null default '{}',
  subject     text,
  body        text,
  labels      text[] not null default '{}',
  is_spam     boolean not null default false,
  is_trash    boolean not null default false,
  attachments integer not null default 0,
  manifest_id bigint references manifest(id),
  unique (source, account, message_id)
);
create index if not exists emails_ts on emails (ts);

create table if not exists daily_metrics (
  date        date not null,
  source      text not null,          -- google-fit
  account     text not null default '',
  metric      text not null,
  value       double precision not null,
  manifest_id bigint references manifest(id),
  primary key (source, account, metric, date)
);
create index if not exists daily_metrics_date on daily_metrics (date);

-- measurements and sessions from wearables (phone app now, Samsung export later)
create table if not exists health_samples (
  source      text not null,          -- samsung-health
  type        text not null,          -- heart_rate | sleep | blood_oxygen | ...
  uid         text not null,          -- the record id at the source
  start_ts    timestamptz not null,
  end_ts      timestamptz,
  value       double precision,
  unit        text,
  device      text,
  data        jsonb not null default '{}',
  manifest_id bigint references manifest(id),
  primary key (source, type, uid)
);
create index if not exists health_samples_start on health_samples (start_ts);

grant select, insert, update, delete on health_samples to portal;
grant select, insert, update on health_samples to collector;

-- follower/following lists and the like; the raw material for the people database
create table if not exists connections (
  id          bigserial primary key,
  source      text not null,          -- instagram
  account     text not null default '',
  relation    text not null,          -- follower | following | close friend | ...
  username    text not null,
  name        text,
  url         text,
  since       timestamptz,
  dedupe      bytea not null,
  manifest_id bigint references manifest(id),
  unique (account, dedupe)
);
create index if not exists connections_username on connections (username);

grant select on connections to portal;
grant select, insert on connections to collector;
grant usage on sequence connections_id_seq to collector;
grant select on activity, calendar_events, contacts, emails, daily_metrics to portal;
grant select, insert on activity, calendar_events, contacts, emails to collector;
grant select, insert, update on daily_metrics to collector;
grant usage on sequence activity_id_seq, calendar_events_id_seq, contacts_id_seq, emails_id_seq to collector;
grant insert, update on daily_metrics to portal;

-- ---------- Phase 2: faces in social exports (importers/social_faces.py) ----------
create table if not exists face_pictures (
  manifest_id bigint not null references manifest(id),
  member      text not null,          -- path of the picture inside the export archive
  model       text not null,
  kind        text not null,          -- message | posts | stories | ...
  thread      text,
  sender      text,
  title       text,
  taken       timestamptz,
  faces       integer not null,       -- -1: the picture could not be read
  scanned_at  timestamptz not null default now(),
  primary key (manifest_id, member)
);
create table if not exists faces (
  id          bigserial primary key,
  manifest_id bigint not null,
  member      text not null,
  box         real[] not null,        -- x1, y1, x2, y2 as fractions of the picture
  score       real not null,
  embedding   vector(512) not null,
  foreign key (manifest_id, member) references face_pictures (manifest_id, member) on delete cascade
);
create index if not exists faces_picture on faces (manifest_id, member);

grant select, insert, delete on face_pictures, faces to collector;
grant usage on sequence faces_id_seq to collector;
grant select on face_pictures, faces to portal;

-- export pictures copied into an Immich album by hand (importers/immich_album.py)
create table if not exists immich_imports (
  manifest_id bigint not null references manifest(id),
  member      text not null,
  asset_id    uuid not null,          -- the Immich asset
  created     boolean not null,       -- false: Immich already had the picture
  in_album    boolean not null default false,
  imported_at timestamptz not null default now(),
  primary key (manifest_id, member)
);
grant select, insert, update on immich_imports to collector;
grant select on immich_imports to portal;

-- ---------- Phase 2: people profiles (api/people.py) ----------
create table if not exists people (
  id         bigserial primary key,
  name       text not null,
  name_rank  integer not null default 0,   -- where the name came from; a manual one wins
  is_self    boolean not null default false,
  hidden     boolean not null default false,
  created_at timestamptz not null default now()
);
create unique index if not exists people_one_self on people (is_self) where is_self;
create table if not exists person_identifiers (
  kind      text not null,                 -- phone | email | immich | ig_name | ig_user | discord | linkedin
  value     text not null,
  person_id bigint not null references people(id) on delete cascade,
  label     text,
  items     bigint not null default 0,     -- messages and calls, mails or photos, as of the last refresh
  first_ts  timestamptz,
  last_ts   timestamptz,
  primary key (kind, value)
);
create index if not exists person_identifiers_person on person_identifiers (person_id);
create table if not exists person_pairs (
  a       bigint not null references people(id) on delete cascade,
  b       bigint not null references people(id) on delete cascade,
  verdict text not null check (verdict in ('suggested', 'rejected')),
  primary key (a, b),
  check (a < b)
);
create table if not exists people_state (
  id        boolean primary key default true check (id),
  refreshed timestamptz not null
);
create index if not exists messages_instagram_contact on messages (contact) where channel = 'instagram';
-- every name a source gives an identifier, with the source that gives it: the aliases of a person (api/people.py)
create table if not exists person_names (
  kind   text not null,
  value  text not null,
  source text not null,                    -- Google contact | Phone contact | Texts | Calls | Mail | Immich | Instagram | Discord | LinkedIn
  name   text not null,
  primary key (kind, value, source, name)
);
create index if not exists person_names_identifier on person_names (kind, value);
grant select, insert, update, delete on people, person_identifiers, person_pairs, people_state, person_names to portal;
grant usage on sequence people_id_seq to portal;
-- names typed in by hand for a person: they survive a refresh (person_names is rebuilt) and follow a merge (api/people.py)
create table if not exists person_aliases (
  person_id  bigint not null references people(id) on delete cascade,
  key        text not null,                -- the name as norm() reduces it
  name       text not null,                -- as typed
  created_at timestamptz not null default now(),
  primary key (person_id, key)
);
grant select, insert, update, delete on person_aliases to portal;

-- names of people found inside message and mail bodies (api/mentions.py). Only the words and where they stood are
-- kept; who they mean is worked out when read, so a merge, an alias or a decision applies to everything at once.
create table if not exists mentions (
  src        text not null,                -- message | email
  rec        text not null,                -- messages.id, or the mail's Message-ID
  key        text not null,                -- the matched words as norm() reduces them
  ts         timestamptz not null,
  direction  text not null,                -- in | out (what the owner wrote)
  with_ident text,                         -- 'kind:value' of the other side of a one-to-one conversation
  shown      text not null,                -- as written
  snippet    text not null,
  primary key (src, rec, key)
);
create index if not exists mentions_key on mentions (key);
create index if not exists mentions_with on mentions (with_ident);
create table if not exists mention_rules (
  id          bigserial primary key,
  key         text not null,
  with_person bigint references people(id) on delete cascade,   -- null: in any conversation
  verdict     text not null check (verdict in ('person', 'not_name', 'other', 'unsure')),   -- other: not listed; unsure: no idea
  person_id   bigint references people(id) on delete cascade,
  created_at  timestamptz not null default now(),
  check ((verdict = 'person') = (person_id is not null))
);
-- 'unsure' joined the verdicts after the table was first made: replace the column's check
alter table mention_rules drop constraint if exists mention_rules_verdict_check;
alter table mention_rules add constraint mention_rules_verdict_check check (verdict in ('person', 'not_name', 'other', 'unsure'));
-- one row per person a decision names: several people can share the words in one conversation
drop index if exists mention_rules_scope;
create unique index if not exists mention_rules_scope_person on mention_rules (key, coalesce(with_person, 0), coalesce(person_id, 0));
create table if not exists mention_state (
  id          boolean primary key default true check (id),
  keys_hash   text not null default '',
  messages_to bigint not null default 0,
  emails_to   bigint not null default 0,
  proton_to   timestamptz,
  scanned_at  timestamptz
);
grant select, insert, update, delete on mentions, mention_rules, mention_state to portal;
grant usage on sequence mention_rules_id_seq to portal;


-- display names an Instagram export states beside a handle (api/people.py)
create table if not exists ig_profiles (
  username text primary key,
  name     text not null,
  only_one boolean not null            -- no other account in that export has this display name
);
create table if not exists ig_scanned (manifest_id bigint primary key references manifest(id));
grant select, insert, update on ig_profiles, ig_scanned to portal;

-- what each merge brought in, so it can be undone (api/people.py)
create table if not exists person_merges (
  id          bigserial primary key,
  at          timestamptz default now(),   -- null: recovered, from before the history was kept
  name        text not null,               -- the person that was folded in
  name_rank   integer not null,
  kept_name   text,                        -- the other person's name before the merge
  kept_rank   integer,
  identifiers jsonb not null,              -- [[kind, value], ...] it brought
  undone_at   timestamptz
);
grant select, insert, update on person_merges to portal;
grant usage on sequence person_merges_id_seq to portal;

-- activity in the last 30, 90 and 365 days as of the latest refresh (api/people.py)
alter table person_identifiers add column if not exists recent_30 integer not null default 0;
alter table person_identifiers add column if not exists recent_90 integer not null default 0;
alter table person_identifiers add column if not exists recent_365 integer not null default 0;

-- ---------- Phase 4: unattended analysis (importers/analyze.py) ----------
create table if not exists daily_series (
  metric text not null,
  day    date not null,
  value  double precision not null,
  primary key (metric, day)
);
create table if not exists insights (
  key   text primary key,
  kind  text not null,                -- stale | unusual | link | thisday
  day   date,
  score double precision not null default 0,
  title text not null,
  body  text not null
);
create table if not exists digests (
  week  date primary key,             -- its Monday
  items jsonb not null,
  built timestamptz not null default now()
);
-- the same week in words, written by the local model (importers/digest.py)
alter table digests add column if not exists narrative text;
alter table digests add column if not exists narrative_of text;      -- fingerprint of the figures it was written from
alter table digests add column if not exists narrative_at timestamptz;
create table if not exists analysis_state (
  id     boolean primary key default true check (id),
  ran    timestamptz not null,
  detail jsonb not null
);
-- the operator's decisions, kept across rebuilds
create table if not exists insight_dismissed (key text primary key, at timestamptz not null default now());
create table if not exists place_names (
  id   bigserial primary key,
  geom geography(Point, 4326) not null,
  name text not null
);
grant select, insert, update, delete on daily_series, insights, digests, analysis_state to collector;
grant select on place_names, insight_dismissed, location_points, health_samples, daily_metrics to collector;
grant delete on visits to collector;
grant select on daily_series, insights, digests, analysis_state to portal;
grant select, insert, delete on insight_dismissed, place_names to portal;
grant usage on sequence place_names_id_seq to portal;
grant update (label) on visits to portal;

-- ---------- Phase 3: TickTick (importers/ticktick.py), read only ----------
create table if not exists tasks (
  id           text primary key,
  project_id   text not null default '',
  project      text,
  title        text not null default '',
  content      text,
  status       integer not null default 0,    -- 0 open, 2 completed, -1 abandoned
  priority     integer not null default 0,    -- 0 none, 1 low, 3 medium, 5 high
  start_at     timestamptz,
  due_at       timestamptz,
  completed_at timestamptz,
  all_day      boolean not null default false,
  tz           text,
  repeats      text,
  tags         text[] not null default '{}',
  seen_at      timestamptz not null default now(),
  gone_at      timestamptz                    -- no longer returned by TickTick
);
create index if not exists tasks_completed on tasks (completed_at);
create index if not exists tasks_open on tasks (due_at) where status = 0;
create table if not exists sync_state (
  name   text primary key,
  ran    timestamptz not null,
  ok     boolean not null,
  detail text not null,
  good   timestamptz                          -- last successful run
);
grant select, insert, update on tasks, sync_state to collector;
grant select on tasks, sync_state to portal;

-- ---------- Phase 3b: the user's own Jellyfin history and Open WebUI chats, read only ----------
create table if not exists watched (
  item_id   text not null,
  played_at timestamptz not null,
  kind      text not null,                    -- movie | episode
  title     text not null default '',
  series    text,
  season    integer,
  episode   integer,
  runtime_s integer,
  watched_s integer not null default 0,
  finished  boolean not null default false,
  seen_at   timestamptz not null default now(),
  primary key (item_id, played_at)
);
create index if not exists watched_at on watched (played_at);
create table if not exists ai_chats (
  id          text primary key,
  title       text not null default '',
  created_at  timestamptz,
  updated_at  timestamptz,
  updated_raw bigint not null default 0,      -- the source's own stamp, to spot changes
  seen_at     timestamptz not null default now(),
  gone_at     timestamptz                     -- deleted in Open WebUI
);
alter table ai_chats add column if not exists owner text;
create table if not exists ai_messages (
  chat_id text not null references ai_chats(id) on delete cascade,
  id      text not null,
  ts      timestamptz,
  role    text not null,                      -- user | assistant
  model   text,
  content text not null,
  primary key (chat_id, id)
);
create index if not exists ai_messages_ts on ai_messages (ts);
grant select, insert, update, delete on watched, ai_chats, ai_messages to collector;
grant select on watched, ai_chats, ai_messages to portal;

-- ---------- portal: access log (append only for the portal) ----------
create table if not exists access_log (
  id     bigserial primary key,
  ts     timestamptz not null default now(),
  who    text not null,
  method text not null,
  path   text not null,
  status integer not null,
  remote text not null default ''
);
create index if not exists access_log_ts on access_log (ts);
grant select, insert on access_log to portal;
grant usage on sequence access_log_id_seq to portal;

-- ---------- trips, monthly digest, weather ----------
create table if not exists trips (
  start_day date primary key,
  end_day   date not null,
  seen      int not null,                     -- days in it with any location
  km        int not null,                     -- farthest from anywhere usual
  lat       double precision not null,
  lon       double precision not null,
  places    text,                             -- towns named by the trip's own photos
  ongoing   boolean not null default false
);
create table if not exists months (
  month        date primary key,
  items        jsonb not null,
  built        timestamptz not null default now(),
  narrative    text,
  narrative_of text,
  narrative_at timestamptz
);
create table if not exists weather_days (
  day     date primary key,
  lat     double precision not null,          -- rounded to one decimal: what was sent
  lon     double precision not null,
  code    int,
  high_f  real,
  low_f   real,
  rain_in real,
  sun_h   real,
  fetched timestamptz not null default now()
);
grant select, insert, update, delete on trips, months to collector;
grant select, insert, update on weather_days to collector;
grant select on trips, months, weather_days to portal;

-- ---------- spending categories and receipts ----------
create table if not exists spend_rules (
  payee    text primary key,                  -- money.payee_key()
  category text not null,
  source   text not null check (source in ('you', 'model')),
  updated  timestamptz not null default now()
);
create table if not exists receipts (
  email_id bigint primary key references emails(id) on delete cascade,
  day      date not null,
  status   text not null,                     -- receipt | not | rejected | unreadable | dismissed
  merchant text,
  total    numeric(12,2),
  items    text[] not null default '{}',
  read_at  timestamptz not null default now()
);
-- receipts also come from Proton mail, which is not in `emails`: each row names one or the other
alter table receipts add column if not exists id bigint generated by default as identity;
alter table receipts add column if not exists proton_id text;
alter table receipts add column if not exists subject text;        -- Proton only
do $$ begin
  if exists (select from pg_constraint where conrelid = 'receipts'::regclass and contype = 'p'
             and pg_get_constraintdef(oid) = 'PRIMARY KEY (email_id)') then
    alter table receipts drop constraint receipts_pkey;
    alter table receipts add primary key (id);
  end if;
end $$;
alter table receipts alter column email_id drop not null;
create unique index if not exists receipts_email on receipts (email_id);
create unique index if not exists receipts_proton on receipts (proton_id);
create index if not exists receipts_day on receipts (day) where status = 'receipt';
grant select, insert on spend_rules, receipts to collector;
grant select, insert, update, delete on spend_rules to portal;
grant select on receipts to portal;
grant update (status) on receipts to portal;

-- ---------- fields read out of documents ----------
create table if not exists doc_fields (
  doc_id   int primary key,                   -- Paperless id
  modified text not null,                     -- Paperless's own stamp: read again when it changes
  title    text not null default '',
  fields   jsonb,                             -- null: nothing usable in it
  read_at  timestamptz not null default now()
);
grant select, insert, update, delete on doc_fields to portal;

-- document dates taken from file names (api/docread.py); `was` is the date before, for undoing
create table if not exists doc_dates (
  doc_id int primary key,                     -- Paperless id
  was    date,
  now    date not null,
  at     timestamptz not null default now()
);
alter table doc_dates add column if not exists source text not null default 'name';  -- or 'model'
grant select, insert on doc_dates to portal;

-- ---------- face-based match proposals (api/facehints.py) ----------
create table if not exists face_matches (
  face_id bigint primary key references faces(id) on delete cascade,
  grp     text,                               -- nearest named Immich face group, if close enough
  looked  timestamptz not null default now()
);
grant select, insert, update on face_matches to portal;

-- ---------- screen time pushed by the person's own devices (api/activitywatch.py) ----------
create table if not exists screen_events (
  device     text not null,
  bucket     text not null,
  kind       text not null,                   -- window | afk | web | phone
  start_ts   timestamptz not null,
  duration_s real not null,
  app        text not null default '',        -- afk: the status
  title      text not null default '',
  primary key (device, bucket, start_ts)
);
create index if not exists screen_events_start on screen_events (start_ts);
grant select, insert, update on screen_events to portal;
grant select on screen_events to collector;


-- ---------- the phone's notifications and state (api/phone.py; importers/phone_dedupe.py) ----------
create table if not exists phone_events (
  id       bigserial primary key,
  device   text not null,
  ts       timestamptz not null,
  kind     text not null,
  app      text not null default '',
  package  text not null default '',
  title    text not null default '',
  body     text not null default '',
  data     jsonb not null default '{}',
  copy_of  text,                              -- what already holds this: message | email | call | notification | spotify
  dedupe   bytea not null,
  unique (device, dedupe)
);
create index if not exists phone_events_ts on phone_events (ts);
grant select, insert, update on phone_events to portal;
grant usage on sequence phone_events_id_seq to portal;
grant select, update on phone_events to collector;


-- ---------- search by meaning (importers/meaning.py): numbers and a pointer back, never the text ----------
create table if not exists embeddings (
  source text not null,                       -- message | email | proton | calendar | task | chat
  ref    text not null,
  chunk  integer not null default 0,
  ts     timestamptz,
  hash   bytea not null,                      -- of the text the numbers were made from
  vec    vector(1024),                        -- null: the model would not take it
  made   timestamptz not null default now(),
  primary key (source, ref, chunk)
);
grant select, insert, update, delete on embeddings to collector;
grant select on embeddings to portal;

-- ---------- documents attached to mail (importers/mail_documents.py, api/maildocs.py) ----------
create table if not exists mail_documents (
  sha256     text primary key,
  name       text not null,
  ext        text not null,
  size       bigint not null,
  source     text not null,                  -- proton | gmail
  account    text not null default '',
  message_id text not null,
  sent_at    timestamptz not null,
  from_addr  text,
  subject    text,
  status     text not null,                  -- waiting | sent | added | duplicate | failed | too large
  task       text,                           -- Paperless's task for it
  sent_to_paperless timestamptz,
  doc_id     int,
  detail     text,
  found_at   timestamptz not null default now()
);
create table if not exists mail_documents_read (  -- mail files and exports already looked through
  key text primary key,
  at  timestamptz not null default now()
);
grant select, insert, update on mail_documents to collector;
grant select, insert on mail_documents_read to collector;
grant select, update on mail_documents to portal;

-- ---------- GitHub activity (importers/github.py, read with a token by panopticon-pull@github) ----------
-- One row per commit-day in a repository, pull request opened or merged, issue opened, review, comment, star and
-- repository created. Repository names and titles are kept and are visible to Ask (ask.github): the owner chose that.
create table if not exists github_events (
  id      bigserial primary key,
  ts      timestamptz not null,
  kind    text not null,                -- commit | pr_opened | pr_merged | issue_opened | review | comment | star | repo_created
  repo    text not null,                -- owner/name
  title   text,
  count   integer not null default 1,   -- commits that day, for kind = commit
  account text not null default '',     -- the GitHub login
  dedupe  bytea not null,
  unique (account, dedupe)
);
create index if not exists github_events_ts on github_events (ts);
grant select on github_events to portal;
grant select, insert, update on github_events to collector;
grant usage on sequence github_events_id_seq to collector;

-- ---------- Hinge export (importers/hinge.py) ----------
-- One row per like, pass, block, rose, message sent or received, and one `chat` per conversation at its first message.
-- Times only: no text, names or ids. Deliberately not in any ask view, not in messages, people or the embeddings.
create table if not exists hinge_events (
  id          bigserial primary key,
  ts          timestamptz not null,
  kind        text not null,                -- like | skip | block | rose | sent | received | chat
  account     text not null default '',
  dedupe      bytea not null,
  manifest_id bigint references manifest(id),
  unique (account, dedupe)
);
create index if not exists hinge_events_ts on hinge_events (ts);
grant select on hinge_events to portal;
grant select, insert on hinge_events to collector;
grant usage on sequence hinge_events_id_seq to collector;

-- ---------- Discord data package (importers/discord.py) ----------
-- one row per channel the package names: who a DM is with, which server a channel belongs to
create table if not exists discord_channels (
  id          text primary key,
  type        text not null,          -- DM | GROUP_DM | GUILD_TEXT | GUILD_VOICE | ...
  name        text,
  guild_id    text,
  guild_name  text,
  other_id    text,                   -- the other person of a DM (Discord user id)
  other_name  text,
  manifest_id bigint references manifest(id)
);
create index if not exists discord_channels_other on discord_channels (other_id) where other_id is not null;
grant select on discord_channels to portal;
grant select, insert, update on discord_channels to collector;

-- ---------- Ask: saved conversations (api/ask.py) ----------
create table if not exists ask_threads (
  id       uuid primary key default gen_random_uuid(),
  username text not null,
  title    text not null,
  created  timestamptz not null default now(),
  updated  timestamptz not null default now()
);
create index if not exists ask_threads_user on ask_threads (username, updated desc);
create table if not exists ask_turns (
  id        bigserial primary key,
  thread_id uuid not null references ask_threads(id) on delete cascade,
  n         integer not null,
  question  text not null,
  answer    text,
  state     text not null default 'waiting',   -- waiting | running | done | error | interrupted
  error     text,
  steps     jsonb not null default '[]',        -- what the model asked for and what came back
  records   jsonb not null default '{}',        -- {"r1": {...}} found by search/read, cited as [r1]
  started   timestamptz not null default now(),
  finished  timestamptz,
  unique (thread_id, n)
);
alter table ask_turns add column if not exists model text;      -- the model that answered
grant select, insert, update, delete on ask_threads, ask_turns to portal;
grant usage on sequence ask_turns_id_seq to portal;

-- ---------- Ask: what the model may query ----------
-- The model's SQL runs as panopticon_ask, which can read only these views. They resolve people,
-- use the local calendar day and leave out spam, trash and removed records, so a question like
-- "how many texts with X" needs no joins the model could get wrong. Recreated on every deploy.
do $$ begin
  if not exists (select from pg_roles where rolname = 'panopticon_ask') then
    create role panopticon_ask login nosuperuser nocreatedb nocreaterole noinherit connection limit 4;
  end if;
end $$;  -- the operator sets the password by hand (ALTER ROLE panopticon_ask PASSWORD ...), never kept here
alter role panopticon_ask set default_transaction_read_only = on;
alter role panopticon_ask set statement_timeout = '20s';
alter role panopticon_ask set search_path = ask, pg_catalog;

begin;
drop schema if exists ask cascade;
create schema ask;

create view ask.people as
  select p.id, p.name, p.is_self,
         coalesce(sum(i.items) filter (where i.kind = 'phone'), 0)   as phone_items,
         coalesce(sum(i.items) filter (where i.kind = 'ig_name'), 0) as instagram_items,
         coalesce(sum(i.items) filter (where i.kind = 'email'), 0)   as email_items,
         coalesce(sum(i.items) filter (where i.kind = 'immich'), 0)  as photo_items,
         min(i.first_ts) as first_ts, max(i.last_ts) as last_ts,
         coalesce(sum(i.recent_30), 0) as recent_30, coalesce(sum(i.recent_90), 0) as recent_90, coalesce(sum(i.recent_365), 0) as recent_365
  from people p left join person_identifiers i on i.person_id = p.id
  where not p.hidden group by p.id;

create view ask.messages as
  with addr as (
    select distinct on (address) address, person_id from (
      select value as address, person_id from person_identifiers where kind in ('phone', 'email')
      union all select 'dm:' || value, person_id from person_identifiers where kind = 'discord'
      union all select 'li:' || value, person_id from person_identifiers where kind = 'linkedin') a order by address, person_id),
  ig_thread as (
    select t.address, i.person_id from (
      select address, min(contact) as contact from messages where channel = 'instagram' and direction = 'in'
      group by address having count(distinct contact) = 1) t
    join person_identifiers i on i.kind = 'ig_name' and i.value = t.contact)
  select m.id, m.ts, (m.ts at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as local_date, m.channel, m.direction,
         case when m.channel = 'instagram' then coalesce(ign.person_id, igt.person_id) else a.person_id end as person_id,
         m.contact, m.address, m.body
  from messages m
  left join addr a on m.channel <> 'instagram' and a.address = m.address
  left join person_identifiers ign on m.channel = 'instagram' and m.direction = 'in' and ign.kind = 'ig_name' and ign.value = m.contact
  left join ig_thread igt on m.channel = 'instagram' and igt.address = m.address
  where m.body <> '';

create view ask.calls as
  select c.id, c.ts, (c.ts at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as local_date, c.direction, c.duration_s,
         (select person_id from person_identifiers i where i.kind = 'phone' and i.value = c.address) as person_id, c.contact, c.address
  from calls c;

create view ask.emails as
  select e.id, e.ts, (e.ts at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as local_date, e.direction, e.from_name, e.from_addr, e.to_addrs,
         e.subject, e.body, e.labels, e.attachments,
         (select person_id from person_identifiers i where i.kind = 'email'
            and i.value = case when e.direction = 'sent' then lower(e.to_addrs[1]) else lower(e.from_addr) end) as person_id
  from emails e where not e.is_spam and not e.is_trash;

create view ask.calendar as
  select id, start_ts, (start_ts at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as local_date, end_ts, all_day, calendar, summary, location, description, rrule
  from calendar_events;

create view ask.tasks as
  select id, project, title, content, case status when 0 then 'open' when 2 then 'completed' else 'abandoned' end as status, priority,
         start_at, due_at, completed_at, (completed_at at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as completed_date,
         (due_at at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as due_date, tags, repeats
  from tasks where gone_at is null;

-- Hinge numbers stay out of what the model can read (the portal's Analytics page still shows them)
create view ask.daily as select metric, day, value from daily_series where metric not like 'hinge\_%';

create view ask.visits as
  select v.id, v.start_ts, v.end_ts, (v.start_ts at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as local_date,
         round((extract(epoch from v.end_ts - v.start_ts) / 3600)::numeric, 2) as hours,
         coalesce(v.label, 'unnamed place ' || v.place_id) as place, v.place_id,
         st_y(v.geom::geometry) as lat, st_x(v.geom::geometry) as lon
  from visits v;

create view ask.trips as select start_day, end_day, seen as days_seen, km as km_from_usual, places, ongoing from trips;

create view ask.github as
  select id, ts, (ts at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as local_date, kind, repo, title, count
  from github_events;

create view ask.watched as
  select item_id, played_at, (played_at at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as local_date, kind, title, series, season, episode,
         round(runtime_s / 60.0) as runtime_min, round(watched_s / 60.0) as watched_min, finished
  from watched;

create view ask.web as
  select id, ts, (ts at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as local_date, product, title, url, detail from activity;

create view ask.ai_messages as
  select c.id as chat_id, c.title as chat_title, m.id as message_id, m.ts, (m.ts at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as local_date,
         m.role, m.model, m.content
  from ai_messages m join ai_chats c on c.id = m.chat_id where c.gone_at is null;

create view ask.receipts as
  select id, day as local_date, merchant, total, items, subject from receipts where status = 'receipt';

create view ask.doc_fields as select doc_id, title, fields, modified, read_at from doc_fields where fields is not null;

create view ask.health as
  select type, start_ts, end_ts, (start_ts at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as local_date, value, unit, device, data
  from health_samples;

create view ask.screen as
  select kind, device, start_ts, (start_ts at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as local_date,
         round((duration_s / 60)::numeric, 2) as minutes, app, title
  from screen_events;

create view ask.weather as select day as local_date, high_f, low_f, rain_in, sun_h, code from weather_days;

create view ask.notifications as
  select id, ts, (ts at time zone coalesce(current_setting('panopticon.tz', true), 'UTC'))::date as local_date, kind, app, title, body
  from phone_events where copy_of is null;

create view ask.insights as select key, kind, day, score, title, body from insights;
create view ask.digests as select week as week_start, narrative from digests where narrative is not null;

comment on view ask.people is 'People you know (not hidden). *_items count that person''s messages+calls (phone), Instagram messages, mails and shared photos. Join other views on person_id = people.id.';
comment on view ask.messages is 'Texts and chats (sms, mms, instagram, discord...). direction: in = they wrote, out = you wrote. person_id is the other person (null if unknown or a group). Count with count(*), group by local_date or date_trunc(''month'', local_date).';
comment on view ask.calls is 'Phone calls. direction: in | out | missed | rejected | blocked | voicemail. duration_s in seconds.';
comment on view ask.emails is 'Gmail and imported Outlook files, no spam or trash. direction: received | sent. person_id = the sender (received) or first recipient (sent). Proton mail is in the DuckDB database as silver_emails.';
comment on view ask.calendar is 'Calendar events. Recurring events appear once (rrule is set).';
comment on view ask.tasks is 'TickTick tasks. status: open | completed | abandoned.';
comment on view ask.daily is 'One number per metric per day. Metrics: screen_h unlocks notifications temp_high rain_in sun_h steps distance_km active_min exercise_min sleep_h sleep_score energy_score resting_hr blood_oxygen skin_temp texts_sent texts_received instagram_sent discord_sent reels_scrolled call_min mail_received mail_sent web_visits youtube searches photos spend tasks_done watch_h ai_prompts floors active_kcal sleep_deep_min sleep_rem_min sleep_light_min sleep_awake_min avg_hr max_hr blood_oxygen_low weight_kg body_fat_pct instagram_received reels_dm_sent reels_dm_received ig_likes ig_story_likes ig_saves ig_posts ig_comments ig_follows ig_followers calls_n maps_lookups gemini_prompts spotify_plays purchases temp_low github_commits github_prs github_prs_merged github_issues github_reviews github_comments github_stars github_repos. Sum totals (texts, mail, spend, photos...), average the rest (sleep_h, steps are per-day values).';
comment on view ask.visits is 'Places you stayed at, from location history. hours = how long.';
comment on view ask.trips is 'Trips away from home: start_day, end_day, km_from_usual, towns named by photos.';
comment on view ask.watched is 'Films and episodes watched on Jellyfin.';
comment on view ask.github is 'Your GitHub activity. kind: commit (count = commits that day in that repo) | pr_opened | pr_merged | issue_opened | review | comment | star | repo_created. repo is owner/name; title is that of the pull request or issue.';
comment on view ask.web is 'Google activity: product = search | youtube | chrome | maps ...; title is the page, video or search words.';
comment on view ask.ai_messages is 'Your conversations with AI models (Open WebUI). role: user | assistant.';
comment on view ask.receipts is 'Purchases read out of receipt emails: merchant, total, items.';
comment on view ask.doc_fields is 'Fields read from Paperless documents; fields is JSON (use fields->>''name'').';
comment on view ask.health is 'Wearable samples. type e.g. heart_rate, sleep, blood_oxygen; sleep sessions run start_ts to end_ts.';
comment on view ask.screen is 'Screen time. kind: window | afk | web | phone; minutes per event.';
comment on view ask.weather is 'Daily weather where you were, Fahrenheit and inches.';
comment on view ask.notifications is 'Phone notifications that are not already a message, mail or call.';
comment on view ask.insights is 'Unusual things the nightly analysis noticed.';
comment on view ask.digests is 'Weekly written summaries.';
comment on column ask.messages.person_id is 'people.id of the other person; null for groups or unknown numbers';
comment on column ask.messages.local_date is 'Calendar day in the zone set by the database setting panopticon.tz (UTC if unset)';

revoke all on schema ask from public;
grant usage on schema ask to panopticon_ask;
grant select on all tables in schema ask to panopticon_ask;
commit;

-- ---------- Amazon orders (importers/amazon.py): one row per item bought ----------
create table if not exists purchases (
  id          bigserial primary key,
  ts          timestamptz not null,
  source      text not null,                -- amazon
  account     text not null default '',
  order_id    text not null,
  title       text not null,
  asin        text,
  qty         integer not null default 1,
  unit_price  numeric(12,2),
  total       numeric(12,2),
  currency    text not null default 'USD',
  category    text,
  status      text,
  dedupe      bytea not null,
  manifest_id bigint references manifest(id),
  unique (account, dedupe)
);
create index if not exists purchases_ts on purchases (ts);
create index if not exists purchases_order on purchases (order_id);
grant select, insert on purchases to collector;
grant select on purchases to portal;
grant usage on sequence purchases_id_seq to collector;

-- ---------- network sources (importers/netsources.py): Tailscale, gateway, Authentik, read only ----------
create table if not exists net_presence (
  id       bigserial primary key,
  source   text not null,                   -- tailscale | gateway
  key      text not null,                   -- Tailscale node id, or the MAC address on the gateway
  label    text,
  owner    text,                            -- Tailscale user; empty on the gateway until a person is linked
  os       text,
  start_ts timestamptz not null,
  end_ts   timestamptz not null,
  unique (source, key, start_ts)
);
create index if not exists net_presence_end on net_presence (end_ts);
grant select, insert, update on net_presence to collector;
grant select on net_presence to portal;
grant usage on sequence net_presence_id_seq to collector;
create table if not exists auth_events (
  id        bigserial primary key,
  uid       text not null unique,           -- Authentik event id
  ts        timestamptz not null,
  action    text not null,                  -- login | login_failed | logout | authorize_application
  username  text,
  email     text,
  app       text,
  client_ip text,
  ok        boolean not null default true
);
create index if not exists auth_events_ts on auth_events (ts);
grant select, insert on auth_events to collector;
grant select on auth_events to portal;
grant usage on sequence auth_events_id_seq to collector;

-- ---------- local sign-in (AUTH_MODE=local) ----------
create table if not exists local_users (
  username      text primary key,
  password_hash text not null,
  created       timestamptz not null default now(),
  last_login    timestamptz,
  disabled      boolean not null default false
);
create unique index if not exists local_users_lower on local_users (lower(username));
grant select, insert, update, delete on local_users to portal;

-- what the host knows about itself: the release the last deploy installed (written by panopticon-deploy)
create table if not exists panopticon_meta (
  key        text primary key,
  value      text not null,
  updated_at timestamptz not null default now()
);
grant select on panopticon_meta to portal;
