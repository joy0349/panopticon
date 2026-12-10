import { Button, ButtonGroup, InputGroup, Intent, Tag } from "@blueprintjs/core";
import { zone } from "../zone";
import { useEffect, useState } from "react";
import { api, isoDay, type MapData } from "../api";
import MapView from "../components/MapView";
import { dateTime, plural } from "../format";

const daysAgo = (n: number) => isoDay(new Date(Date.now() - n * 86_400_000));
const POLL_MS = 10_000;

function ago(ts: string): string {
  const s = Math.max(0, Math.round((Date.now() - Date.parse(ts)) / 1000));
  if (s < 90) return `${s} s ago`;
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 172_800) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86_400)} days ago`;
}

export default function MapPage() {
  // `days` is a window that ends today and moves with it; null once dates are typed in
  const [days, setDays] = useState<number | null>(30);
  const [fixed, setFixed] = useState({ start: daysAgo(29), end: daysAgo(0) });
  const [, setTick] = useState(0);
  const start = days ? daysAgo(days - 1) : fixed.start;
  const end = days ? daysAgo(0) : fixed.end;
  const live = end >= daysAgo(0);
  const range = `${start}|${end}`;
  const [follow, setFollow] = useState(false);
  const [loaded, setLoaded] = useState<{ range: string; data: MapData } | null>(null);
  const data = loaded?.data ?? null;
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!start || !end) return;
    let gone = false;
    let busy = false;
    let stamp: string | null | undefined; // undefined until the layers have loaded once
    const load = async () => {
      const d = await api<MapData>(`/api/map?start=${start}&end=${end}&tz=${encodeURIComponent(zone())}`);
      if (gone) return;
      stamp = d.stamp;
      setLoaded({ range: `${start}|${end}`, data: d });
    };
    const run = async () => {
      if (busy) return;
      busy = true;
      try {
        if (stamp === undefined) await load();
        else if ((await api<{ stamp: string | null }>("/api/map/stamp")).stamp !== stamp) await load();
        if (!gone) setError(null);
      } catch (e) {
        if (!gone) setError(String((e as Error).message ?? e));
      } finally {
        busy = false;
      }
    };
    setError(null);
    run();
    // a past range cannot change; a hidden tab catches up when it is shown again
    const poll = () => {
      if (!live || document.hidden) return;
      setTick((n) => n + 1); // keeps "ago" and the date window current
      run();
    };
    const timer = setInterval(poll, POLL_MS);
    document.addEventListener("visibilitychange", poll);
    return () => {
      gone = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", poll);
    };
  }, [start, end, live]);

  const pick = (which: "start" | "end") => (value: string) => {
    setFixed({ start, end, [which]: value });
    setDays(null);
  };

  return (
    <div className="pn-mappage">
      <div className="pn-toolbar">
        <h1 className="pn-title pn-title-inline">Map</h1>
        <InputGroup type="date" size="small" value={start} onValueChange={pick("start")} aria-label="From" />
        <InputGroup type="date" size="small" value={end} onValueChange={pick("end")} aria-label="To" />
        <ButtonGroup>
          <Button size="small" text="Today" active={days === 1} onClick={() => setDays(1)} />
          <Button size="small" text="30 days" active={days === 30} onClick={() => setDays(30)} />
          <Button size="small" text="Year" active={days === 365} onClick={() => setDays(365)} />
        </ButtonGroup>
        <Button size="small" icon="locate" text="Follow" active={follow} aria-pressed={follow} onClick={() => setFollow(!follow)} />
        {data && (
          <span className="pn-meta pn-maplegend">
            <span><i className="pn-swatch pn-swatch-track" />{plural(data.points.length, "location point")}</span>
            <span><i className="pn-swatch pn-swatch-visit" />{plural(data.visits.length, "visit")}</span>
            <span><i className="pn-swatch pn-swatch-photo" />{plural(data.photos?.length ?? 0, "photo")}</span>
            {data.latest && (
              <span title={dateTime(data.latest.ts)}>
                {data.latest.device} {ago(data.latest.ts)}{data.latest.battery_pct !== null && ` · ${data.latest.battery_pct}%`}
              </span>
            )}
            {live && <span className="pn-live">Live</span>}
          </span>
        )}
        {error && <Tag minimal intent={Intent.DANGER}>The map could not load: {error}</Tag>}
      </div>
      <MapView data={data} thumbnails={data?.thumbnails ?? false} range={loaded?.range ?? range} follow={follow} />
    </div>
  );
}
