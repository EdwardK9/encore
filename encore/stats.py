"""Turns stored plays into a Wrapped for any stretch of time."""
import os
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import db
from .matching import norm, norm_artist, split_title

BULK = 3  # more than this many films or episodes in one minute means "marked as watched", not watched


def zone():
    try:
        return ZoneInfo(os.environ.get("TZ") or "Europe/London")
    except Exception:
        return ZoneInfo("UTC")


def bounds(start, end):
    tz = zone()
    a = datetime(start.year, start.month, start.day, tzinfo=tz)
    e = end + timedelta(days=1)
    return int(a.timestamp()), int(datetime(e.year, e.month, e.day, tzinfo=tz).timestamp())


def load(a, b):
    video = db.rows(
        "SELECT p.ts, p.type, p.secs, p.completed, p.title, p.grand, p.season, p.episode, COALESCE(i.year,p.year) year, "
        "p.rating_key, p.grand_key, p.tautulli_id measured, COALESCE(NULLIF(g.genres,''),i.genres) genres, 'plex' source "
        "FROM plays p LEFT JOIN items i ON i.rating_key=p.rating_key LEFT JOIN items g ON g.rating_key=p.grand_key "
        "WHERE p.type!='track' AND p.ts>=? AND p.ts<?", (a, b))
    video += db.rows(
        "SELECT ts, type, secs, 1 completed, title, show grand, season, episode, year, NULL rating_key, NULL grand_key, "
        "NULL measured, genres, 'trakt' source FROM trakt_history WHERE play_id IS NULL AND ts>=? AND ts<?", (a, b))
    per_minute = Counter((v["source"], v["ts"] // 60) for v in video if not v["measured"])
    kept = [v for v in video if v["measured"] or per_minute[v["source"], v["ts"] // 60] <= BULK]
    music = db.rows("SELECT ts, secs, completed, title, album, grand, grand_key, parent_key, rating_key, image, source "
                    "FROM plays WHERE type='track' AND ts>=? AND ts<?", (a, b))
    return kept, music, len(video) - len(kept)


def img(key):
    return f"/img/{key}" if key else None


def top(groups, n=10, by="secs"):
    other = "plays" if by == "secs" else "secs"
    return sorted(groups.values(), key=lambda g: (-g[by], -g[other], g["name"] or ""))[:n]


def group(table, key, secs, plays, **info):
    g = table.get(key)
    if g is None:
        g = table[key] = {"secs": 0, "plays": 0, **info}
    g["secs"] += secs
    g["plays"] += plays
    for k, v in info.items():
        if g.get(k) is None:
            g[k] = v
    return g


def wrapped(start: date, end: date):
    tz = zone()
    a, b = bounds(start, end)
    video, music, bulk = load(a, b)
    local = lambda ts: datetime.fromtimestamp(ts, tz)

    days = defaultdict(lambda: [0, 0])
    hours, weekdays = [[0, 0] for _ in range(24)], [[0, 0] for _ in range(7)]
    films, shows, genres, day_eps = {}, {}, Counter(), Counter()
    artists, songs, albums = {}, {}, {}
    sources = Counter()

    for v in video:
        t, s = local(v["ts"]), v["secs"] or 0
        days[t.date()][0] += s
        hours[t.hour][0] += s
        weekdays[t.weekday()][0] += s
        sources[v["source"]] += s
        for g in (v["genres"] or "").split("|"):
            if g:
                genres[g] += s
        if v["type"] == "movie":
            group(films, (norm(v["title"]), v["year"]), s, v["completed"], name=v["title"], sub=v["year"],
                  image=img(v["rating_key"]))
        else:
            g = group(shows, norm(v["grand"]), s, v["completed"], name=v["grand"], sub=None, image=img(v["grand_key"]))
            if v["completed"]:
                day_eps[(t.date(), g["name"])] += 1

    artist_keys = {norm_artist(r["artist"]): r["artist_key"] for r in
                   db.rows("SELECT DISTINCT artist, artist_key FROM plex_tracks WHERE artist_key IS NOT NULL")}
    for m in music:
        t, s = local(m["ts"]), m["secs"] or 0
        days[t.date()][1] += s
        hours[t.hour][1] += s
        weekdays[t.weekday()][1] += s
        sources["plexamp" if m["source"] == "plex" else "spotify"] += s
        a_key, song = norm_artist(m["grand"]), split_title(m["title"])
        group(artists, a_key, s, m["completed"], name=m["grand"], image=img(m["grand_key"] or artist_keys.get(a_key)) or m["image"])
        group(songs, (a_key, song[0], tuple(sorted(song[1]))), s, m["completed"], name=m["title"], sub=m["grand"],
              image=m["image"] or img(m["parent_key"] or m["rating_key"]))
        if m["album"]:
            group(albums, (a_key, split_title(m["album"])[0]), s, m["completed"], name=m["album"], sub=m["grand"],
                  image=m["image"] or img(m["parent_key"]))

    last = min(end, datetime.now(tz).date())
    span = [start + timedelta(days=i) for i in range(max(0, (last - start).days + 1))]
    streak, best_streak, run_start = 0, {"days": 0}, None
    for d in span:
        if sum(days.get(d, (0, 0))) > 0:
            run_start = run_start or d
            streak += 1
            if streak > best_streak["days"]:
                best_streak = {"days": streak, "from": run_start.isoformat(), "to": d.isoformat()}
        else:
            streak, run_start = 0, None

    watch, listen = sum(v["secs"] or 0 for v in video), sum(m["secs"] or 0 for m in music)
    busiest = max(days.items(), key=lambda kv: sum(kv[1]), default=None)
    binge = max(day_eps.items(), key=lambda kv: kv[1], default=None)

    new_artists = None
    first = db.one("SELECT MIN(ts) t FROM plays WHERE type='track'")["t"]
    if first and first < a and artists:
        known = {norm_artist(r["grand"]) for r in
                 db.rows("SELECT DISTINCT grand FROM plays WHERE type='track' AND ts<?", (a,))}
        fresh = {k: g for k, g in artists.items() if k not in known and g["plays"]}
        new_artists = {"count": len(fresh), "top": top(fresh, 3, "plays")}

    done = [v for v in video if v["completed"]]
    firsts = sorted(done, key=lambda v: v["ts"])
    label = lambda v: {"name": v["title"] if v["type"] == "movie" else v["grand"],
                       "sub": None if v["type"] == "movie" else f"S{v['season'] or 0:02d}E{v['episode'] or 0:02d} {v['title'] or ''}".strip(),
                       "ts": v["ts"], "image": img(v["rating_key"] if v["type"] == "movie" else v["grand_key"])}
    plays = sorted((m for m in music if m["completed"]), key=lambda m: m["ts"])

    return {
        "start": start.isoformat(), "end": end.isoformat(),
        "watch_secs": watch, "listen_secs": listen, "previous": previous(start, end),
        "films": sum(1 for v in done if v["type"] == "movie"), "episodes": sum(1 for v in done if v["type"] == "episode"),
        "shows": len(shows), "songs": len(songs), "song_plays": len(plays), "artists": len(artists),
        "top_films": top(films, by="plays"), "top_shows": top(shows), "top_artists": top(artists, by="plays"),
        "top_songs": top(songs, by="plays"), "top_albums": top(albums, by="plays"),
        "genres": [{"name": k, "secs": v} for k, v in genres.most_common(8)],
        "days": [[d.isoformat(), *days.get(d, (0, 0))] for d in span], "hours": hours, "weekdays": weekdays,
        "busiest": busiest and {"day": busiest[0].isoformat(), "watch": busiest[1][0], "listen": busiest[1][1]},
        "binge": binge and binge[1] > 1 and {"day": binge[0][0].isoformat(), "show": binge[0][1], "episodes": binge[1]} or None,
        "streak": best_streak, "active_days": sum(1 for d in span if sum(days.get(d, (0, 0)))), "span_days": len(span),
        "new_artists": new_artists, "sources": dict(sources), "bulk_ignored": bulk,
        "first_watch": label(firsts[0]) if firsts else None, "last_watch": label(firsts[-1]) if firsts else None,
        "first_song": plays and {"name": plays[0]["title"], "sub": plays[0]["grand"], "ts": plays[0]["ts"]} or None,
    }


def previous(start, end):
    """The same length of time just before, but only for a type of activity recorded all the way through it."""
    if end >= datetime.now(zone()).date():
        return None  # an unfinished period would always look like a drop
    if start.day == 1 and start.month == 1 and end.month == 12 and end.day == 31:
        p_start = date(start.year - (end.year - start.year + 1), 1, 1)
    else:
        p_start = start - ((end - start) + timedelta(days=1))
    a, b = bounds(p_start, start - timedelta(days=1))
    out = {}
    first_v = db.one("SELECT MIN(t) t FROM (SELECT MIN(ts) t FROM plays WHERE type!='track' UNION ALL "
                     "SELECT MIN(ts) FROM trakt_history WHERE ts>86400)")["t"]
    first_m = db.one("SELECT MIN(ts) t FROM plays WHERE type='track'")["t"]
    video, music, _ = load(a, b)
    if first_v and first_v < a + 7 * 86400:
        out["watch_secs"] = sum(v["secs"] or 0 for v in video)
    if first_m and first_m < a + 7 * 86400:
        out["listen_secs"] = sum(m["secs"] or 0 for m in music)
    return out or None


def coverage():
    v = db.one("SELECT MIN(ts) t, COUNT(*) n FROM plays WHERE type!='track'")
    m = db.one("SELECT MIN(ts) t, COUNT(*) n FROM plays WHERE type='track'")
    t = db.one("SELECT MIN(ts) t, COUNT(*) n FROM trakt_history WHERE ts>86400")
    return {"video": v, "music": m, "trakt": t,
            "spotify": db.one("SELECT MIN(ts) t, COUNT(*) n FROM plays WHERE source='spotify'"),
            "plexamp": db.one("SELECT MIN(ts) t, COUNT(*) n FROM plays WHERE source='plex' AND type='track'")}
