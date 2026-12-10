[← README](../../README.md)

# Panopticon Link (Android)

The phone companion to Panopticon: reads Samsung Health (Samsung Health Data SDK) and sends it to
`POST /api/ingest/health`, by button and every 6 hours.

> [!NOTE]
> Needs `app/libs/samsung-health-data-api-1.1.0.aar` from
> https://developer.samsung.com/health/data/process.html#SDK-download (not redistributable, not kept here).

## Set up

On the phone: Samsung Health > Settings > About Samsung Health, tap the version line 10 times, then enable
"Developer Mode for Data Read". Open the app, **Choose Samsung Health access**, then **Save and sync now**.
The first sync reads everything back to 2015; if it stops, the next one carries on.

Set the server address (your Panopticon URL, `https://...`) in the app before the first sync; there is no default.

## Optional features

**App use.** From [ActivityWatch](https://activitywatch.net/) on the same phone. In ActivityWatch,
grant usage access and copy the key from **API Authentication**; in this app tick **Also send app use**,
paste the key and sync. It is read from `127.0.0.1` and sent to `POST /api/ingest/activity`. Web pages
are off by default: ActivityWatch's Android browser watcher cannot tell private tabs apart.

**Monitor this phone.** Sends notifications (one-time codes, sign-in links and the text of
password and authenticator apps hidden), what plays, power, screen, headphones, Bluetooth, Wi-Fi,
ringer, airplane mode, app installs, the fold angle of a foldable phone and per-app data use to `POST /api/ingest/phone`, every
15 minutes. Grant notification access (for a hand-installed app first allow **restricted settings** in
App info) and, if wanted, usage access and the location and Bluetooth permissions for names.

## Build

With JDK 21, the Android SDK and Gradle installed:

```bash
gradle assembleDebug
```

The APK is `app/build/outputs/apk/debug/app-debug.apk`.
