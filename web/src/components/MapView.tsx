import "maplibre-gl/dist/maplibre-gl.css";

import { layers, namedFlavor } from "@protomaps/basemaps";
import maplibregl from "maplibre-gl";
import { Protocol } from "pmtiles";
import { useEffect, useRef } from "react";
import type { MapData, MapPlace } from "../api";
import { inImmich } from "../immich";
import { useTheme, type Theme } from "../theme";

const protocol = new Protocol();
maplibregl.addProtocol("pmtiles", protocol.tile);

// self-hosted extracts: nothing about the viewed area leaves the cluster
const origin = window.location.origin;
const WORLD = `pmtiles://${origin}/tiles/world-z10.pmtiles`;
const US = `pmtiles://${origin}/tiles/us-z15.pmtiles`;

function inUs(lng: number, lat: number): boolean {
  return lng > -125 && lng < -66.8 && lat > 24.3 && lat < 49.5;
}

type FC = GeoJSON.FeatureCollection;
const fc = (features: GeoJSON.Feature[]): FC => ({ type: "FeatureCollection", features });
const point = (lon: number, lat: number, properties: object = {}): GeoJSON.Feature => ({
  type: "Feature",
  geometry: { type: "Point", coordinates: [lon, lat] },
  properties,
});

function shapes(data: MapData) {
  const tracks = new Map<string, [number, number][]>();
  let prev: { key: string; t: number } | null = null;
  let segment = 0;
  for (const p of data.points) {
    const key = `${p.source}|${p.device}`;
    const t = Date.parse(p.ts);
    // break the line across gaps of more than an hour instead of drawing a false straight path
    if (!prev || prev.key !== key || t - prev.t > 3_600_000) segment++;
    prev = { key, t };
    const id = `${key}|${segment}`;
    if (!tracks.has(id)) tracks.set(id, []);
    tracks.get(id)!.push([p.lon, p.lat]);
  }
  return {
    tracks: fc(
      [...tracks.values()]
        .filter((c) => c.length > 1)
        .map((c) => ({ type: "Feature", geometry: { type: "LineString", coordinates: c }, properties: {} })),
    ),
    points: fc(data.points.map((p) => point(p.lon, p.lat))),
    visits: fc(data.visits.filter((v) => v.lat !== null).map((v) => point(v.lon!, v.lat!, { label: v.label }))),
    photos: fc((data.photos ?? []).map((p) => point(p.longitude, p.latitude, { id: p.asset_id, date: p.local_date }))),
    latest: fc(data.latest ? [point(data.latest.lon, data.latest.lat)] : []),
  };
}

/** The replay on a day's map: how far the day has played, and where the things in it happened. */
export interface Marker {
  key: string;
  at: [number, number]; // lon, lat
  color: string;
  t: number; // when it started, ms
}

export interface Overlay {
  cursor: number | null; // ms, or null for the whole day
  here: [number, number] | null; // where the phone was at the cursor
  trail: [number, number][][]; // the path up to the cursor
  markers: Marker[]; // what has happened by the cursor
  selected: Marker | null;
  pin: { at: [number, number]; label: string } | null; // where the person was: the one thing to find at a glance
  focus: number; // changes on every click on an event, so the map moves there again even if it was left
  onPick: (key: string) => void;
}

/** Every place for review: named ones carry their name on the map, unnamed ones are hollow rings. */
export interface PlaceLayer {
  places: MapPlace[]; // already filtered
  selected: MapPlace | null;
  onPick: (p: MapPlace) => void;
}

interface Props {
  data: MapData | null;
  placeLayer?: PlaceLayer;
  thumbnails: boolean;
  /** the map zooms to fit when this changes, and otherwise stays where the viewer left it */
  range: string;
  follow: boolean;
  overlay?: Overlay;
}

/** A pin that stands above the map's own dots, with a ring that beats and a word on when. */
function pinElement(): HTMLElement {
  const box = document.createElement("div");
  box.className = "pn-pin";
  box.innerHTML = '<span class="pn-pin-label"></span><svg width="30" height="40" viewBox="0 0 30 40" aria-hidden="true">'
    + '<path d="M15 39C15 39 2 23.5 2 14.5a13 13 0 0 1 26 0C28 23.5 15 39 15 39Z" fill="#cd4246" stroke="#fff" stroke-width="2.5"/>'
    + '<circle cx="15" cy="14.5" r="5" fill="#fff"/></svg><i class="pn-pin-pulse"></i>';
  return box;
}

const RECENT = 30 * 60_000; // events this close to the cursor are drawn larger

// the map draws on a canvas and cannot read CSS variables, so its colours are spelled out per theme
const INK: Record<Theme, { track: string; point: string; visit: string; photo: string; latest: string; edge: string; ring: string; unnamed: string; text: string }> = {
  dark: { unnamed: "#fbd065", text: "#f6f7f9", track: "#4c90f0", point: "#8abbff", visit: "#ec9a3c", photo: "#32a467", latest: "#e76a6e", edge: "#1c2127", ring: "#ffffff" },
  light: { unnamed: "#c99765", text: "#1c2127", track: "#2d72d2", point: "#215db0", visit: "#c87619", photo: "#238551", latest: "#cd4246", edge: "#ffffff", ring: "#ffffff" },
};

export default function MapView({ data, placeLayer, thumbnails, range, follow, overlay }: Props) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const ready = useRef(false);
  const latestData = useRef(data);
  latestData.current = data;
  const wanted = useRef({ range, follow });
  wanted.current = { range, follow };
  const fitted = useRef("");
  const showThumbs = useRef(thumbnails);
  showThumbs.current = thumbnails;

  const over = useRef(overlay);
  over.current = overlay;
  const focused = useRef(0);
  const pin = useRef<maplibregl.Marker | null>(null);
  const theme = useTheme();
  // where the viewer left the map, kept when a change of theme draws it again
  const camera = useRef<{ center: maplibregl.LngLatLike; zoom: number } | null>(null);

  const shown = useRef<MapPlace | null>(null);
  const pl = useRef(placeLayer);
  pl.current = placeLayer;

  const drawPlaces = () => {
    const m = map.current;
    const l = pl.current;
    if (!m || !ready.current) return;
    const set = (name: string, value: FC) => (m.getSource(name) as maplibregl.GeoJSONSource).setData(value);
    const on = !!l;
    const mark = (p: MapPlace) => point(p.lon, p.lat, { i: p.place ?? `${p.lat},${p.lon}`, name: p.label ?? "", visits: p.visits });
    set("places-named", fc(on ? l.places.filter((p) => p.label).map(mark) : []));
    set("places-unnamed", fc(on ? l.places.filter((p) => !p.label).map(mark) : []));
    set("places-picked", fc(l?.selected ? [point(l.selected.lon, l.selected.lat)] : []));
    // the day's own visit dots would double every place
    m.setLayoutProperty("visits", "visibility", on ? "none" : "visible");
    const was = shown.current;
    shown.current = l?.selected ?? null;
    if (l?.selected && l.selected !== was) m.easeTo({ center: [l.selected.lon, l.selected.lat], zoom: Math.max(m.getZoom(), 15), duration: 500 });
  };

  const drawOverlay = () => {
    const m = map.current;
    const o = over.current;
    if (!m || !ready.current || !o) return;
    const replay = o.cursor !== null;
    const set = (name: string, value: FC) => (m.getSource(name) as maplibregl.GeoJSONSource).setData(value);
    set("played", fc(replay ? o.trail.map((c) => ({ type: "Feature", geometry: { type: "LineString", coordinates: c }, properties: {} })) : []));
    set("events", fc(replay ? o.markers.map((k) => point(k.at[0], k.at[1], { key: k.key, color: k.color, recent: o.cursor! - k.t <= RECENT ? 1 : 0 })) : []));
    if (o.pin) {
      const mark = (pin.current ??= new maplibregl.Marker({ element: pinElement(), anchor: "bottom" }));
      mark.setLngLat(o.pin.at).addTo(m);
      mark.getElement().querySelector(".pn-pin-label")!.textContent = o.pin.label;
      mark.getElement().setAttribute("aria-label", `Location, ${o.pin.label}`);
    } else pin.current?.remove();
    // while replaying, the markers stand for visits and photos, and the whole track fades behind the played part
    m.setLayoutProperty("visits", "visibility", replay || pl.current ? "none" : "visible");
    m.setLayoutProperty("photos", "visibility", replay ? "none" : "visible");
    m.setPaintProperty("tracks", "line-opacity", replay ? 0.3 : 1);
    if (o.selected && focused.current !== o.focus) {
      focused.current = o.focus;
      const b = m.getBounds();
      const inside = b.contains(o.selected.at);
      m.easeTo({ center: o.selected.at, zoom: inside ? Math.max(m.getZoom(), 12) : Math.max(m.getZoom(), 13), duration: 500 });
    }
  };

  const draw = () => {
    const m = map.current;
    const d = latestData.current;
    if (!m || !ready.current || !d) return;
    const s = shapes(d);
    for (const [name, value] of Object.entries(s)) (m.getSource(name) as maplibregl.GeoJSONSource).setData(value);
    if (over.current) (m.getSource("latest") as maplibregl.GeoJSONSource).setData(fc([])); // a day's page is about that day, not about now
    drawOverlay();
    const all = [...s.points.features, ...s.visits.features, ...s.photos.features];
    const { range, follow } = wanted.current;
    if (all.length && fitted.current !== range) {
      fitted.current = range;
      const bounds = new maplibregl.LngLatBounds();
      for (const f of all) bounds.extend((f.geometry as GeoJSON.Point).coordinates as [number, number]);
      m.fitBounds(bounds, { padding: 40, maxZoom: 14, duration: 0 });
    }
    if (follow && d.latest && !over.current) m.easeTo({ center: [d.latest.lon, d.latest.lat], zoom: Math.max(m.getZoom(), 14) });
  };

  useEffect(() => {
    let source = US;
    const ink = INK[theme];
    const kept = camera.current;
    const m = new maplibregl.Map({
      container: el.current!,
      center: kept?.center ?? [-98, 39],
      zoom: kept?.zoom ?? 9,
      attributionControl: { compact: true },
      style: {
        version: 8,
        glyphs: `${origin}/tiles/assets/fonts/{fontstack}/{range}.pbf`,
        sprite: `${origin}/tiles/assets/sprites/v4/${theme}`,
        sources: {
          protomaps: { type: "vector", url: source, attribution: "© OpenStreetMap, Protomaps" },
        },
        layers: layers("protomaps", namedFlavor(theme), { lang: "en" }),
      },
    });
    map.current = m;
    // the box it sits in changes with the page, not only with the window
    const resized = new ResizeObserver(() => m.resize());
    resized.observe(el.current!);
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }));

    // street detail only exists for the US; elsewhere (and zoomed far out) use the world map
    m.on("moveend", () => {
      const c = m.getCenter();
      camera.current = { center: c, zoom: m.getZoom() };
      const want = m.getZoom() >= 8 && inUs(c.lng, c.lat) ? US : WORLD;
      if (want !== source && m.getSource("protomaps")) {
        source = want;
        (m.getSource("protomaps") as maplibregl.VectorTileSource).setUrl(want);
      }
    });

    m.on("load", () => {
      for (const name of ["tracks", "points", "visits", "photos", "latest", "played", "events", "places-named", "places-unnamed", "places-picked"]) {
        m.addSource(name, { type: "geojson", data: fc([]) });
      }
      m.addLayer({ id: "tracks", type: "line", source: "tracks", paint: { "line-color": ink.track, "line-width": 2.5 } });
      m.addLayer({ id: "points", type: "circle", source: "points", minzoom: 12, paint: { "circle-radius": 2.5, "circle-color": ink.point } });
      m.addLayer({ id: "visits", type: "circle", source: "visits", paint: { "circle-radius": 6, "circle-color": ink.visit, "circle-stroke-width": 1, "circle-stroke-color": ink.edge } });
      m.addLayer({ id: "photos", type: "circle", source: "photos", paint: { "circle-radius": 5, "circle-color": ink.photo, "circle-stroke-width": 1, "circle-stroke-color": ink.edge } });
      m.addLayer({ id: "latest", type: "circle", source: "latest", paint: { "circle-radius": 8, "circle-color": ink.latest, "circle-stroke-width": 2, "circle-stroke-color": ink.ring } });
      m.addLayer({ id: "played", type: "line", source: "played", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": ink.point, "line-width": 3.5 } });
      m.addLayer({ id: "events", type: "circle", source: "events", paint: {
        "circle-radius": ["case", ["==", ["get", "recent"], 1], 8, 5],
        "circle-color": ["get", "color"],
        "circle-opacity": ["case", ["==", ["get", "recent"], 1], 1, 0.6],
        "circle-stroke-width": 1, "circle-stroke-color": ink.edge } });
      m.addLayer({ id: "places-unnamed", type: "circle", source: "places-unnamed", paint: {
        "circle-radius": 7, "circle-color": ink.unnamed, "circle-opacity": 0.15, "circle-stroke-width": 2, "circle-stroke-color": ink.unnamed } });
      m.addLayer({ id: "places-named", type: "circle", source: "places-named", paint: {
        "circle-radius": 7, "circle-color": ink.visit, "circle-stroke-width": 1.5, "circle-stroke-color": ink.edge } });
      m.addLayer({ id: "places-names", type: "symbol", source: "places-named", layout: {
        "text-field": ["get", "name"], "text-font": ["Noto Sans Regular"], "text-size": 12, "text-offset": [0, 1.1], "text-anchor": "top", "text-optional": true },
        paint: { "text-color": ink.text, "text-halo-color": ink.edge, "text-halo-width": 1.5 } });
      m.addLayer({ id: "places-picked", type: "circle", source: "places-picked", paint: {
        "circle-radius": 13, "circle-color": ink.latest, "circle-opacity": 0, "circle-stroke-width": 3, "circle-stroke-color": ink.latest } });
      for (const id of ["places-named", "places-unnamed"]) {
        m.on("click", id, (e) => {
          const key = e.features?.[0]?.properties?.i;
          const hit = pl.current?.places.find((p) => (p.place ?? `${p.lat},${p.lon}`) === key);
          if (hit) pl.current?.onPick(hit);
        });
        m.on("mouseenter", id, () => (m.getCanvas().style.cursor = "pointer"));
        m.on("mouseleave", id, () => (m.getCanvas().style.cursor = ""));
      }
      m.on("click", "events", (e) => {
        const key = e.features?.[0]?.properties?.key;
        if (key) over.current?.onPick(String(key));
      });
      m.on("mouseenter", "events", () => (m.getCanvas().style.cursor = "pointer"));
      m.on("mouseleave", "events", () => (m.getCanvas().style.cursor = ""));
      m.on("click", "photos", (e) => {
        const f = e.features?.[0];
        if (!f) return;
        const box = document.createElement("a");
        box.href = inImmich(String(f.properties.id));
        box.target = "_blank";
        box.rel = "noreferrer";
        box.title = "Open in Immich";
        box.style.display = "block";
        if (showThumbs.current) {
          const img = document.createElement("img");
          img.src = `/api/photos/${encodeURIComponent(String(f.properties.id))}/thumb`;
          img.width = 160;
          img.alt = "";
          box.appendChild(img);
        }
        const caption = document.createElement("div");
        caption.style.color = "#1c2127";
        caption.textContent = `Photo, ${String(f.properties.date).slice(0, 10)}, open in Immich`;
        box.appendChild(caption);
        new maplibregl.Popup().setLngLat(e.lngLat).setDOMContent(box).addTo(m);
      });
      ready.current = true;
      draw();
      drawPlaces();
    });
    return () => {
      // drawn again for a new theme: stay where the viewer was instead of fitting the data again
      fitted.current = camera.current ? wanted.current.range : "";
      ready.current = false;
      resized.disconnect();
      pin.current = null;
      m.remove();
    };
    // the map is created once per theme; data changes are pushed by the effects below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [theme]);

  useEffect(draw, [data, follow]);
  useEffect(drawOverlay, [overlay]);
  useEffect(drawPlaces, [placeLayer]);

  return <div ref={el} className="pn-map" />;
}
