[← README](../README.md)

# Device ingest API

Four routes accept data from the author's own devices. They have no browser session; every call carries a
**per-device token** instead. Everything else under `/api/` needs a signed-in session (default deny, see
[AGENTS.md](../AGENTS.md)). The full route list is pinned in [api-routes.txt](api-routes.txt); a test fails when
a route is added or removed without updating it.

The shapes below are pinned by `tests/test_ingest_contract.py`, using fixtures that mirror the Android app,
the Windows script and OwnTracks. Change a client and this document together.

## Authentication

> [!NOTE]
> The token is shown **once**; only its SHA-256 is stored.

Create a device on the **Devices** page (or `POST /api/devices`, session required). The token is shown once; only
its SHA-256 is stored. Send it as HTTP Basic auth: the user name is free text (the device name is conventional),
the **password is the token**.

```
Authorization: Basic base64("<device name>:<token>")
```

A missing or wrong token gets `401` with `WWW-Authenticate: Basic realm="panopticon"`. Deleting the device
revokes its token. Always use HTTPS.

A token can be limited to what it may send: `location`, `phone`, `health` and `activity` (one per ingest route).
Pass `"scopes": [...]` when creating the device. A token used on a route outside its scopes gets the same `401`
as a wrong one. Tokens created before scopes existed have no limit.

## Routes

| Route | Sender | Body limit | Item limit | Success body |
|---|---|---|---|---|
| `POST /api/ingest/owntracks` | OwnTracks (HTTP mode) | 64 KB | one message | `[]` |
| `POST /api/ingest/phone` | Android app: notifications and phone state | 4 MB | 2000 events | `{"stored": n}` |
| `POST /api/ingest/activity` | `panopticon-aw-sync.ps1`, Android app, Tasker | 8 MB | 5000 events | `{"stored": n}` |
| `POST /api/ingest/health` | Android app (Samsung Health) | 8 MB | 5000 items in total | `{"samples": n, "deleted": n, "daily": n}` |

Bodies are JSON (`Content-Type: application/json`). Errors: `400` for a body that fails validation (the message
says why, 300 characters at most), `401` for the token, `413` for a body over the limit. A batch is one database
transaction: it is stored whole or not at all. Every accepted call updates the device's `last_seen`.

**Re-sending is safe.** Each route deduplicates, so a client can retry or overlap batches.

## OwnTracks

The standard OwnTracks HTTP message. Only `_type: "location"` is stored; other message types are acknowledged and
ignored. Needs `lat`, `lon` (valid coordinates) and `tst` (Unix seconds); `acc`, `alt`, `vel` (km/h) and `batt`
(0 to 100) are optional. Payload encryption is not supported.

## Phone events

```json
{"events": [{"kind": "notification", "ts": "2026-12-05T12:00:00Z", "app": "Messages", "package": "com.example.sms",
             "title": "Alice", "text": "See you at 6", "data": {}}]}
```

`kind` is one of `notification`, `notification_end`, `power`, `screen`, `audio`, `bluetooth`, `wifi`, `ringer`,
`airplane`, `boot`, `app`, `media`, `hinge`, `data_use`. (`hinge` is the fold angle of a foldable phone, from its hinge-angle sensor; it has nothing to do with the dating app, which is an uploaded export, see [SOURCES.md](SOURCES.md).) `ts` must carry a time zone and be in 2000 to 2100.
`title` is cut at 600 characters, `text` at 4000, `package` and `app` at 200. One-time codes, sign-in links and
the text of password or authenticator apps are removed before storing. A repeat of the same event is stored once;
`data_use` is one row per app per day and is updated as the day's totals grow.

## Activity (screen time)

```json
{"events": [{"kind": "window", "bucket": "aw-watcher-window_PC", "start": "2026-12-05T12:00:00+00:00",
             "duration": 42.5, "app": "firefox.exe", "title": "Docs"}]}
```

`kind` is one of `window`, `afk`, `web`, `phone`, `unlock`. `start` must carry a time zone; `duration` is seconds.
Events with no length are dropped, except `unlock` (always stored with length 0); a duration over 24 hours is
dropped. The row key is `(device, bucket, start)`; a repeat keeps the longer duration, because ActivityWatch
lengthens its newest event.

## Health

```json
{"samples": [{"type": "sleep", "uid": "record-id", "start": "2026-12-05T01:00:00Z", "end": "2026-12-05T08:00:00Z",
              "value": null, "unit": null, "device": "watch", "data": {}}],
 "deleted": [{"type": "sleep", "uid": "record-id"}],
 "daily": [{"date": "2026-12-05", "metric": "steps", "value": 8123}]}
```

All three lists are optional. `type` matches `^[a-z][a-z0-9_]{0,59}$`. A sample is keyed by `(type, uid)`: a repeat
updates it in place. `deleted` removes samples the phone no longer has. `daily` is keyed by `(metric, date)`.
