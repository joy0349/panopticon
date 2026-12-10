"""Who an Instagram sender might be, from the faces in what they sent: if most of the pictures with
faces that one sender shared show one person named in the photo library, People proposes that the
two are the same. Only ever a proposal; a sender's pictures can just as well be of a friend."""

CLOSE = 0.5          # cosine distance: the same line face search calls "strong"
ENOUGH = 3           # pictures showing that face
SHARE = 0.6          # of the sender's pictures that have any face
BATCH = 4000         # faces looked up in one refresh

NEAREST = (
    'select f."personGroupId"::text as grp, s.embedding <=> %(probe)s::vector as distance from face_search s '
    'join asset_face f on f.id = s."faceId" and f."deletedAt" is null and f."isVisible" '
    "join person p on p.\"personGroupId\" = f.\"personGroupId\" and p.name <> '' "
    "order by distance limit 1"
)


def hints(rows: list[tuple]) -> list[tuple]:
    """`rows`: (sender, picture, face group or None), one per face. Returns (sender, group, with, of)."""
    pictures: dict = {}
    shown: dict = {}
    for sender, picture, group in rows:
        pictures.setdefault(sender, set()).add(picture)
        if group:
            shown.setdefault((sender, group), set()).add(picture)
    out = []
    for (sender, group), found in shown.items():
        n, of = len(found), len(pictures[sender])
        if n >= ENOUGH and n / of >= SHARE:
            out.append((sender, group, n, of))
    return sorted(out)


def look_up(conn, immich) -> int:
    """Finds the nearest named library face for export faces not yet looked at (again after a week
    if there was none: people get named). `conn` and `immich`: connections returning rows as dicts."""
    todo = conn.execute(
        "select f.id, f.embedding::text as probe from faces f join face_pictures p using (manifest_id, member) "
        "left join face_matches m on m.face_id = f.id where p.kind = 'message' and p.sender is not null "
        "and (m.face_id is null or (m.grp is null and m.looked < now() - interval '7 days')) limit %s", (BATCH,)).fetchall()
    for face in todo:
        best = immich.execute(NEAREST, {"probe": face["probe"]}).fetchone()
        group = best["grp"] if best and best["distance"] <= CLOSE else None
        conn.execute("insert into face_matches (face_id, grp) values (%s, %s) on conflict (face_id) do update "
                     "set grp = excluded.grp, looked = now()", (face["id"], group))
    return len(todo)


def pairs(conn) -> dict:
    """{(person, person): (score, reason)} for people.suggest(). `conn`: rows as dicts."""
    rows = conn.execute(
        "select p.sender, p.manifest_id || ':' || p.member as picture, m.grp from face_matches m "
        "join faces f on f.id = m.face_id join face_pictures p using (manifest_id, member) "
        "where p.kind = 'message' and p.sender is not null").fetchall()
    found = hints([(r["sender"], r["picture"], r["grp"]) for r in rows])
    if not found:
        return {}
    who = {(r["kind"], r["value"]): r["person_id"] for r in conn.execute(
        "select kind, value, person_id from person_identifiers where kind in ('ig_name', 'immich')")}
    out: dict = {}
    for sender, group, n, of in found:
        a, b = who.get(("ig_name", sender)), who.get(("immich", group))
        if a and b and a != b:
            out[(min(a, b), max(a, b))] = (3.0, f"their pictures show this face ({n} of {of})")
    return out
