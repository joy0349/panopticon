"""What the Timeline shows from the collectors of the user's own accounts (importers/jellyfin.py,
importers/openwebui.py). Read only; `conn` must give rows as dicts."""


def watched(conn, window: dict) -> list[dict]:
    return conn.execute(
        "select item_id, played_at, kind, title, series, season, episode, watched_s, finished from watched "
        "where played_at >= %(a)s and played_at < %(b)s order by played_at limit 300", window).fetchall()


def chats(conn, window: dict) -> list[dict]:
    """One line per chat that the user wrote in that day: what they asked first."""
    return conn.execute(
        "select c.id, c.title, min(m.ts) as first, count(*) filter (where m.role = 'user') as prompts, "
        "array_remove(array_agg(distinct m.model), null) as models, "
        "left((array_agg(m.content order by m.ts) filter (where m.role = 'user'))[1], 300) as asked "
        "from ai_messages m join ai_chats c on c.id = m.chat_id "
        "where c.gone_at is null and m.ts >= %(a)s and m.ts < %(b)s "
        "group by c.id, c.title having count(*) filter (where m.role = 'user') > 0 order by first limit 200", window).fetchall()


def music(conn, window: dict) -> list[dict]:
    """Plays from Spotify (importers/spotify.py). They live in `activity`, but not on the Web lane."""
    return conn.execute(
        "select ts, title, url, detail from activity where source = 'spotify' and ts >= %(a)s and ts < %(b)s "
        "order by ts limit 1500", window).fetchall()
