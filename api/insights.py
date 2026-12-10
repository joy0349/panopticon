"""Insights, the weekly summary and places, as written by importers/analyze.py.
No postponed annotations here: FastAPI must see the real `Request` type."""


def place_name(body: object) -> tuple[str | tuple[float, float], str]:
    """(a derived place's id, or (lat, lon) for any other visit; new name, empty removes it).
    Raises ValueError."""
    if not isinstance(body, dict) or not isinstance(body.get("name"), str):
        raise ValueError("place and name are needed")
    place, name = body.get("place"), " ".join(body["name"].replace("\x00", "").split())
    if isinstance(place, str):
        place = place.strip()
        if not place or len(place) > 40:
            raise ValueError("unknown place")
    elif place is None:
        spot = (body.get("lat"), body.get("lon"))
        if not all(type(v) in (int, float) for v in spot) or not (-90 <= spot[0] <= 90 and -180 <= spot[1] <= 180):
            raise ValueError("a place or a position is needed")
        place = (float(spot[0]), float(spot[1]))
    else:
        raise ValueError("unknown place")
    if len(name) > 60:
        raise ValueError("too long")
    return place, name


def register(app, pg_dsn: str) -> None:
    import psycopg
    from fastapi import HTTPException, Request
    from psycopg.rows import dict_row

    def pg():
        return psycopg.connect(pg_dsn, row_factory=dict_row)

    async def body_of(request: Request):
        try:
            return await request.json()
        except ValueError:
            raise HTTPException(400, "not JSON")

    @app.get("/api/insights")
    def insights():
        with pg() as conn:
            state = conn.execute("select ran, detail from analysis_state").fetchone()
            found = conn.execute(
                "select key, kind, day, title, body from insights i where not exists "
                "(select from insight_dismissed d where d.key = i.key) "
                "order by array_position(array['stale','unusual','link','thisday'], kind), "
                "case when kind = 'unusual' then day end desc nulls last, score desc").fetchall()
            week = conn.execute("select week, items, narrative from digests order by week desc limit 1").fetchone()
            month = conn.execute("select month, items, narrative from months order by month desc limit 1").fetchone()
            trips = conn.execute("select start_day, end_day, seen, km, lat, lon, places, ongoing from trips "
                                 "order by start_day desc limit 100").fetchall()
            places = conn.execute(
                "select place_id as place, max(label) as label, count(*) as visits, "
                "round((sum(extract(epoch from end_ts - start_ts)) / 3600)::numeric, 1)::float8 as hours, max(end_ts) as last, "
                "avg(ST_Y(geom::geometry)) as lat, avg(ST_X(geom::geometry)) as lon "
                "from visits where source = 'derived' group by place_id order by 4 desc limit 15").fetchall()
        return {"ran": state["ran"] if state else None, "problems": state["detail"].get("problems", []) if state else [],
                "insights": found, "recent": state["detail"].get("recent") if state else None, "week": week, "month": month, "trips": trips, "places": places}

    @app.get("/api/patterns")
    def patterns():
        """Day shape, sleep regularity and interests, as the hourly analysis last worked them out."""
        with pg() as conn:
            row = conn.execute("select ran, detail -> 'patterns' as found from analysis_state").fetchone()
        return {"ran": row["ran"] if row else None, "patterns": row["found"] if row else None}

    @app.post("/api/insights/dismiss")
    async def dismiss(request: Request):
        body = await body_of(request)
        key = body.get("key") if isinstance(body, dict) else None
        if not isinstance(key, str) or not 0 < len(key) <= 200:
            raise HTTPException(400, "key is needed")
        with pg() as conn:
            conn.execute("insert into insight_dismissed (key) values (%s) on conflict do nothing", (key,))
        return {}

    @app.post("/api/places/name")
    async def name_place(request: Request):
        try:
            place, name = place_name(await body_of(request))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        with pg() as conn:
            if isinstance(place, str):
                at = conn.execute(
                    "select avg(ST_X(geom::geometry)) as lon, avg(ST_Y(geom::geometry)) as lat from visits "
                    "where source = 'derived' and place_id = %s", (place,)).fetchone()
                if at["lon"] is None:
                    raise HTTPException(404, "unknown place: it may have been recalculated, reload the page")
            else:
                at = {"lat": place[0], "lon": place[1]}
            point = "ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography"
            conn.execute(f"delete from place_names where ST_DWithin(geom, {point}, 200)", at)
            if name:
                conn.execute(f"insert into place_names (geom, name) values ({point}, %(name)s)", {**at, "name": name})
            # shown at once; the hourly run applies it again (and brings back a guessed name if removed)
            if isinstance(place, str):  # imported visits keep their own label: the name is applied when read
                conn.execute("update visits set label = %s where source = 'derived' and place_id = %s",
                             (name or None, place))
        return {}
