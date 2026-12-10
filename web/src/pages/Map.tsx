import { Button, ButtonGroup, InputGroup, Intent, Tag } from "@blueprintjs/core";
import { zone } from "../zone";
import { useEffect, useState } from "react";
import { api, isoDay, send, type MapData, type MapPlace } from "../api";
import MapView from "../components/MapView";
import { dateTime, plural } from "../format";
import { failed } from "../components/ui";

const daysAgo = (n: number) => isoDay(new Date(Date.now() - n * 86_400_000));
const POLL_MS = 10_000;

function ago(ts: string): string {
  const s = Math.max(0, Math.round((Date.now() - Date.parse(ts)) / 1000));
  if (s < 90) return `${s} s ago`;
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 172_800) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86_400)} days ago`;
}

const keyOf = (p: MapPlace) => p.place ?? `${p.lat},${p.lon}`;

/** Every place, named or not, listed beside the map so the unnamed ones can be found and named. */
function PlacesPanel({ places, shown, picked, onPick, onSaved, filter, setFilter, text, setText }: {
  places: MapPlace[]; shown: MapPlace[]; picked: MapPlace | null; onPick: (p: MapPlace | null) => void; onSaved: () => void;
  filter: "all" | "named" | "unnamed"; setFilter: (f: "all" | "named" | "unnamed") => void; text: string; setText: (t: string) => void;
}) {
  const [name, setName] = useState("");
  useEffect(() => setName(picked?.label ?? ""), [picked]);
  const save = () => {
    if (!picked) return;
    send("POST", "/api/places/name", picked.place ? { place: picked.place, name } : { lat: picked.lat, lon: picked.lon, name })
      .then(onSaved)
      .catch(failed("Could not save the name"));
  };
  const unnamed = places.filter((p) => !p.label).length;
  return (
    <aside className="pn-placepanel" aria-label="Places">
      <div className="pn-placehead">
        <ButtonGroup fill>
          <Button size="small" text={`All ${places.length}`} active={filter === "all"} onClick={() => setFilter("all")} />
          <Button size="small" text={`Named ${places.length - unnamed}`} active={filter === "named"} onClick={() => setFilter("named")} />
          <Button size="small" text={`Unnamed ${unnamed}`} active={filter === "unnamed"} onClick={() => setFilter("unnamed")} />
        </ButtonGroup>
        <InputGroup size="small" leftIcon="search" placeholder="Find a name" value={text} onValueChange={setText} />
      </div>
      {picked && (
        <form className="pn-placeedit" onSubmit={(e) => { e.preventDefault(); save(); }}>
          <InputGroup size="small" autoFocus value={name} onValueChange={setName} placeholder="Name (empty to remove)" aria-label="Place name" />
          <Button size="small" type="submit" intent={Intent.PRIMARY} text="Save" />
          <Button size="small" variant="minimal" icon="cross" aria-label="Close" onClick={() => onPick(null)} />
        </form>
      )}
      <ul className="pn-placelist">
        {shown.map((p) => (
          <li key={keyOf(p)}>
            <button type="button" className={picked && keyOf(picked) === keyOf(p) ? "pn-on" : ""} onClick={() => onPick(p)}>
              <i className={`pn-swatch ${p.label ? "pn-swatch-visit" : "pn-swatch-unnamed"}`} />
              <span className="pn-placename">{p.label ?? <span className="pn-muted pn-mono">{p.lat.toFixed(4)}, {p.lon.toFixed(4)}</span>}</span>
              <span className="pn-meta">{plural(p.visits, "visit")} · {p.hours} h</span>
            </button>
          </li>
        ))}
        {!shown.length && <li className="pn-meta pn-placeempty">No places match.</li>}
      </ul>
    </aside>
  );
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
  const [review, setReview] = useState(false);
  const [places, setPlaces] = useState<MapPlace[]>([]);
  const [filter, setFilter] = useState<"all" | "named" | "unnamed">("all");
  const [text, setText] = useState("");
  const [picked, setPicked] = useState<MapPlace | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    if (!review) return;
    let gone = false;
    api<{ places: MapPlace[] }>("/api/map/places")
      .then((d) => !gone && setPlaces(d.places))
      .catch((e) => !gone && setError(String((e as Error).message ?? e)));
    return () => { gone = true; };
  }, [review, reload]);
  const needle = text.trim().toLowerCase();
  const shown = places.filter((p) => (filter === "all" || (filter === "named") === !!p.label) && (!needle || (p.label ?? "").toLowerCase().includes(needle)));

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
        <Button size="small" icon="map-marker" text="Review places" active={review} aria-pressed={review} onClick={() => { setReview(!review); setPicked(null); }} />
        {data && (
          <span className="pn-meta pn-maplegend">
            <span><i className="pn-swatch pn-swatch-track" />{plural(data.points.length, "location point")}</span>
            {!review && <span><i className="pn-swatch pn-swatch-visit" />{plural(data.visits.length, "visit")}</span>}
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
      <div className={review ? "pn-mapwrap pn-review" : "pn-mapwrap"}>
        <MapView
          data={data}
          thumbnails={data?.thumbnails ?? false}
          range={loaded?.range ?? range}
          follow={follow}
          placeLayer={review ? { places: shown, selected: picked, onPick: setPicked } : undefined}
        />
        {review && (
          <PlacesPanel places={places} shown={shown} picked={picked} onPick={setPicked} filter={filter} setFilter={setFilter}
            text={text} setText={setText} onSaved={() => { setPicked(null); setReload((n) => n + 1); }} />
        )}
      </div>
    </div>
  );
}
