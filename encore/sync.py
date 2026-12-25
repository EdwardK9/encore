"""Everything that moves data: importing plays, sending them to Trakt, building playlists."""
import csv
import io
import json
import logging
import re
import threading
import time
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from difflib import SequenceMatcher

from . import db
from .clients import (ServiceError, plex, plex_pages, spotify, spotify_pages, spotify_playlist_id, tautulli, trakt)
from .matching import Library, norm

log = logging.getLogger("encore")
WINDOW = 12 * 3600        # two reports of one film or episode this close together are the same watch
MIN_LISTEN = 30           # seconds before a song counts as played, same as Spotify
IDS = ("trakt", "imdb", "tmdb", "tvdb")
_run_lock = threading.Lock()
status = {"running": None, "errors": {}}


def as_int(v, default=None):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def iso_ts(s):
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return int((d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp())


def ts_iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def key_of(path):
    m = re.search(r"/library/metadata/(\d+)", path or "")
    return int(m.group(1)) if m else None


def insert(c, table, row):
    cols = list(row)
    return c.execute(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                     [row[k] for k in cols]).lastrowid


# ---------------------------------------------------------------- plays from Plex and Tautulli

def slack(kind):
    return 60 if kind == "track" else 600


def import_plex():
    account = as_int(db.get("plex_account"), 1)
    full = db.get("plex_full") == str(account)
    for batch in plex_pages("/status/sessions/history/all", {"sort": "viewedAt:desc", "accountID": account}):
        fresh = 0
        with db.tx() as c:
            for m in batch:
                kind, ts = m.get("type"), as_int(m.get("viewedAt"))
                if kind not in ("movie", "episode", "track") or not ts or as_int(m.get("accountID"), account) != account:
                    continue
                pk = m.get("historyKey") or f"{m.get('ratingKey')}@{ts}"
                if c.execute("SELECT 1 FROM plays WHERE plex_key=?", (pk,)).fetchone():
                    continue
                fresh += 1
                rk = as_int(m.get("ratingKey")) or key_of(m.get("key"))
                twin = c.execute(
                    "SELECT id FROM plays WHERE source='plex' AND rating_key=? AND tautulli_id IS NOT NULL "
                    "AND plex_key IS NULL AND ? BETWEEN ts-60 AND end_ts+? ORDER BY completed DESC, ABS(end_ts-?) LIMIT 1",
                    (rk, ts, slack(kind), ts)).fetchone() if rk else None
                if twin:
                    c.execute("UPDATE plays SET plex_key=?, completed=1 WHERE id=?", (pk, twin["id"]))
                    continue
                track, ep = kind == "track", kind == "episode"
                insert(c, "plays", {
                    "source": "plex", "type": kind, "ts": ts, "end_ts": ts, "completed": 1,
                    "title": m.get("title"), "album": m.get("parentTitle") if track else None,
                    "grand": artist_name(m.get("originalTitle"), m.get("grandparentTitle")) if track
                    else m.get("grandparentTitle"),
                    "season": as_int(m.get("parentIndex")) if ep else None,
                    "episode": as_int(m.get("index")) if ep else None,
                    "year": as_int((m.get("originallyAvailableAt") or "")[:4]) or as_int(m.get("year")),
                    "rating_key": rk, "parent_key": key_of(m.get("parentKey")),
                    "grand_key": key_of(m.get("grandparentKey")), "plex_key": pk})
        if full and not fresh:
            break
    db.put(plex_full=account)


def artist_name(track_artist, album_artist):
    """Prefer the album artist so 'A feat. B' counts towards A, except on compilations."""
    if album_artist and norm(album_artist) not in ("various artists", "various", "soundtrack"):
        return album_artist
    return track_artist or album_artist


def import_tautulli():
    if not db.get("tautulli_key"):
        return
    user = db.get("tautulli_user")
    if not user:
        users = tautulli("get_users") or []
        admin = next((u for u in users if as_int(u.get("is_admin")) == 1 and u.get("user_id")), None)
        if not admin:
            raise ServiceError("Tautulli", "Choose which Tautulli user is you in Setup.")
        user = str(admin["user_id"])
        db.put(tautulli_user=user)
    full, start, size = db.get("tautulli_full") == user, 0, 500
    while True:
        data = tautulli("get_history", user_id=user, grouping=0, include_activity=0, order_column="date",
                        order_dir="desc", start=start, length=size) or {}
        batch, fresh = data.get("data") or [], 0
        with db.tx() as c:
            for m in batch:
                fresh += add_tautulli(c, m)
        start += size
        if len(batch) < size or (full and not fresh):
            break
    db.put(tautulli_full=user)


def add_tautulli(c, m):
    tid = as_int(m.get("row_id")) or as_int(m.get("id"))
    kind, start, stop = m.get("media_type"), as_int(m.get("started")), as_int(m.get("stopped"))
    if not tid or kind not in ("movie", "episode", "track") or not start or not stop:
        return 0
    if c.execute("SELECT 1 FROM plays WHERE tautulli_id=?", (tid,)).fetchone():
        return 0
    secs = as_int(m.get("play_duration"))
    if secs is None:
        secs = as_int(m.get("duration"), stop - start)
    secs = max(0, min(secs, max(0, stop - start)))
    rk = as_int(m.get("rating_key"))
    if kind == "track":
        done = secs >= MIN_LISTEN
    elif m.get("watched_status") not in (None, ""):
        done = float(m["watched_status"]) >= 1
    else:
        done = (as_int(m.get("percent_complete"), 0) or 0) >= 85
    twin = c.execute(
        "SELECT id, completed FROM plays WHERE source='plex' AND rating_key=? AND tautulli_id IS NULL "
        "AND ts BETWEEN ? AND ? ORDER BY ABS(ts-?) LIMIT 1",
        (rk, start - 60, stop + slack(kind), stop)).fetchone() if rk else None
    if twin:
        c.execute("UPDATE plays SET tautulli_id=?, ts=?, end_ts=?, secs=?, exact=1 WHERE id=?",
                  (tid, start, stop, secs, twin["id"]))
        return 1
    track, ep = kind == "track", kind == "episode"
    insert(c, "plays", {
        "source": "plex", "type": kind, "ts": start, "end_ts": stop, "secs": secs, "completed": int(done), "exact": 1,
        "title": m.get("title") or m.get("full_title"), "album": m.get("parent_title") if track else None,
        "grand": artist_name(m.get("original_title"), m.get("grandparent_title")) if track
        else (m.get("grandparent_title") or None),
        "season": as_int(m.get("parent_media_index")) if ep else None,
        "episode": as_int(m.get("media_index")) if ep else None, "year": as_int(m.get("year")),
        "rating_key": rk, "parent_key": as_int(m.get("parent_rating_key")),
        "grand_key": as_int(m.get("grandparent_rating_key")), "tautulli_id": tid})
    return 1


def enrich():
    """Look up lengths, genres and database IDs for anything new."""
    want = [r["k"] for r in db.rows(
        "SELECT DISTINCT rating_key k FROM plays WHERE source='plex' AND rating_key IS NOT NULL "
        "AND (type!='track' OR secs IS NULL) AND rating_key NOT IN (SELECT rating_key FROM items)")]
    fetch_items(want)
    fetch_items([r["k"] for r in db.rows(
        "SELECT DISTINCT grand_key k FROM plays WHERE type='episode' AND grand_key IS NOT NULL "
        "AND grand_key NOT IN (SELECT rating_key FROM items)")])
    with db.tx() as c:
        c.execute("UPDATE plays SET secs=(SELECT secs FROM items i WHERE i.rating_key=plays.rating_key) "
                  "WHERE secs IS NULL AND source='plex'")
        # Coming back for the credits isn't a second watch: a short session soon after a finished one.
        c.execute("""UPDATE plays SET completed=0 WHERE source='plex' AND type!='track' AND completed=1 AND exact=1
            AND COALESCE(trakt_state,'')!='sent'
            AND secs < 0.5*(SELECT i.secs FROM items i WHERE i.rating_key=plays.rating_key)
            AND EXISTS (SELECT 1 FROM plays q WHERE q.rating_key=plays.rating_key AND q.completed=1 AND q.id!=plays.id
                        AND q.ts<plays.ts AND q.end_ts>plays.end_ts-14400)""")


def fetch_items(keys):
    for i in range(0, len(keys), 40):
        chunk = keys[i:i + 40]
        mc = plex("GET", "/library/metadata/" + ",".join(map(str, chunk)), {"includeGuids": 1}, ok404=True) or {}
        found = {}
        for m in mc.get("Metadata") or []:
            ids = dict(g["id"].split("://", 1) for g in m.get("Guid") or [] if "://" in g.get("id", ""))
            found[as_int(m["ratingKey"])] = (
                m.get("type"), m.get("title"), as_int(m.get("year")), (as_int(m.get("duration"), 0) or 0) // 1000 or None,
                "|".join(g["tag"] for g in m.get("Genre") or []), key_of(m.get("grandparentKey")),
                ids.get("imdb"), ids.get("tmdb"), ids.get("tvdb"), 0)
        with db.tx() as c:
            for k in chunk:
                v = found.get(k, (None,) * 9 + (1,))
                c.execute("INSERT OR REPLACE INTO items(rating_key,type,title,year,secs,genres,grand_key,imdb,tmdb,tvdb,"
                          "missing) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (k, *v))


# ---------------------------------------------------------------- Trakt

def pull_trakt():
    """Copy Trakt history here. A full copy once a day also notices things removed on Trakt."""
    full = db.now() - as_int(db.get("trakt_full"), 0) > 86400
    params = {"limit": 250, "extended": "full"}
    if not full:
        last = db.one("SELECT MAX(ts) t FROM trakt_history")["t"] or 0
        params["start_at"] = ts_iso(max(0, min(last, db.now()) - 3 * 86400))
    page, entries = 1, []
    while True:
        data, head = trakt("GET", "/sync/history", {**params, "page": page})
        entries += data
        if not data or page >= (as_int(head.get("X-Pagination-Page-Count"), page) or page):
            break
        page += 1
    # Only touch the stored copy once every page has arrived.
    seen = set()
    with db.tx() as c:
        for e in entries:
            kind = e.get("type")
            if kind not in ("movie", "episode") or not e.get("watched_at"):
                continue
            it, show = e[kind], e.get("show") or {}
            ids = it.get("ids") or {}
            genres = "|".join(g.replace("-", " ").title() for g in (show if kind == "episode" else it).get("genres") or [])
            seen.add(e["id"])
            c.execute(
                "INSERT INTO trakt_history(id,type,ts,title,show,season,episode,year,trakt,imdb,tmdb,tvdb,secs,genres) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET ts=excluded.ts",
                (e["id"], kind, iso_ts(e["watched_at"]), it.get("title"), show.get("title"), it.get("season"),
                 it.get("number"), it.get("year") or show.get("year"),
                 *(str(ids[k]) if ids.get(k) else None for k in IDS),
                 (as_int(it.get("runtime"), 0) or as_int(show.get("runtime"), 0) or 0) * 60, genres))
        if full:
            gone = [r["id"] for r in c.execute("SELECT id FROM trakt_history") if r["id"] not in seen]
            c.executemany("DELETE FROM trakt_history WHERE id=?", [(i,) for i in gone])
    if full:
        db.put(trakt_full=db.now())


def _index(items):
    idx = defaultdict(list)
    for r in items:
        for k in IDS:
            if r.get(k):
                idx[(r["type"], k, str(r[k]))].append(r)
    return idx


def _near(idx, play, window=WINDOW):
    hits = [h for k in IDS if play.get(k) for h in idx.get((play["type"], k, str(play[k])), [])]
    if window is None:
        return hits[0] if hits else None
    hits = [h for h in hits if min(abs(h["ts"] - play["ts"]), abs(h["ts"] - play["end_ts"])) <= window]
    return min(hits, key=lambda h: abs(h["ts"] - play["end_ts"]), default=None)


PLAY_IDS = ("SELECT p.id, p.type, p.ts, p.end_ts, p.title, p.grand, p.season, p.episode, p.year, p.rating_key, "
            "p.grand_key, p.trakt_state, i.trakt, i.imdb, i.tmdb, i.tvdb, i.searched FROM plays p "
            "LEFT JOIN items i ON i.rating_key=p.rating_key "
            "WHERE p.source='plex' AND p.type!='track' AND p.completed=1 ")


def link_trakt():
    """Tie Trakt entries to the Plex plays they describe, so the Wrapped never counts one twice."""
    plays = _index(db.rows(PLAY_IDS))
    links = []
    for h in db.rows("SELECT * FROM trakt_history"):
        hit = _near(plays, {**h, "end_ts": h["ts"]})
        if (hit["id"] if hit else None) != h["play_id"]:
            links.append((hit["id"] if hit else None, h["id"]))
    with db.tx() as c:
        c.executemany("UPDATE trakt_history SET play_id=? WHERE id=?", links)


def find_ids(play):
    """The file has left Plex, so look it up on Trakt. Only an exact, unambiguous match is used."""
    ids = None
    if play["type"] == "movie" and play["year"]:
        res, _ = trakt("GET", "/search/movie", {"query": play["title"], "fields": "title", "limit": 20})
        hits = [r["movie"] for r in res if norm(r["movie"]["title"]) == norm(play["title"])
                and r["movie"].get("year") == play["year"]]
        ids = hits[0]["ids"] if len(hits) == 1 else None
    elif play["type"] == "episode" and play["grand"] and play["season"] is not None and play["episode"] is not None:
        res, _ = trakt("GET", "/search/show", {"query": play["grand"], "fields": "title", "limit": 20})
        m = re.match(r"(.*?)\s*\((\d{4})\)$", play["grand"])
        title, year = (m.group(1), int(m.group(2))) if m else (play["grand"], None)
        hits = [r["show"] for r in res if norm(r["show"]["title"]) == norm(title)
                and (not year or r["show"].get("year") == year)]
        if len(hits) == 1:
            ep, _ = trakt("GET", f"/shows/{hits[0]['ids']['trakt']}/seasons/{play['season']}/episodes/{play['episode']}",
                          ok404=True)
            ids = ep and ep["ids"]
    if play["rating_key"]:
        with db.tx() as c:
            c.execute("INSERT OR IGNORE INTO items(rating_key,missing) VALUES(?,1)", (play["rating_key"],))
            c.execute("UPDATE items SET searched=?, trakt=?, imdb=?, tmdb=?, tvdb=? WHERE rating_key=?",
                      (db.now(), *(str(ids[k]) if ids and ids.get(k) else None for k in IDS), play["rating_key"]))
    return {k: str(ids[k]) for k in IDS if ids and ids.get(k)}


def plan_trakt(skip_known=None):
    """Decide what still needs sending. Returns the ready list; everything else is marked with a reason."""
    if skip_known is None:
        skip_known = db.get("trakt_skip_known", "1") == "1"
    since = as_int(db.get("trakt_enabled_at"), db.now())
    history = _index(db.rows("SELECT * FROM trakt_history"))
    for r in db.rows(PLAY_IDS + "AND p.trakt_state='sent'"):
        for k in IDS:
            if r.get(k):
                history[(r["type"], k, str(r[k]))].append({**r, "ts": r["end_ts"]})
    ready, marks, looked = [], [], {}
    for p in db.rows(PLAY_IDS + "AND p.trakt_state IS NULL ORDER BY p.ts"):
        if not any(p[k] for k in IDS):
            if not p["searched"]:
                if p["rating_key"] not in looked:
                    looked[p["rating_key"]] = find_ids(p)
                p.update(looked[p["rating_key"]])
            if not any(p[k] for k in IDS):
                marks.append(("unmatched", "Trakt has no certain match", p["id"]))
                continue
        if _near(history, p):
            marks.append(("have", "Already on Trakt", p["id"]))
            continue
        if skip_known and p["end_ts"] < since and _near(history, p, None):
            marks.append(("have", "Already watched on Trakt on another date", p["id"]))
            continue
        ready.append(p)
        for k in IDS:
            if p.get(k):
                history[(p["type"], k, str(p[k]))].append({**p, "ts": p["end_ts"]})
    with db.tx() as c:
        c.executemany("UPDATE plays SET trakt_state=?, trakt_note=? WHERE id=?", marks)
    return ready


def push_trakt():
    ready = plan_trakt()
    for i in range(0, len(ready), 100):
        chunk = ready[i:i + 100]
        body = {"movies": [], "episodes": []}
        for p in chunk:
            ids = {k: (p[k] if k == "imdb" else as_int(p[k])) for k in IDS if p.get(k)}
            body["movies" if p["type"] == "movie" else "episodes"].append(
                {"watched_at": ts_iso(p["end_ts"]), "ids": ids})
        res, _ = trakt("POST", "/sync/history", body=body)
        lost = set()
        for kind, name in (("movie", "movies"), ("episode", "episodes")):
            for n in (res.get("not_found") or {}).get(name) or []:
                lost |= {(kind, k, str(v)) for k, v in (n.get("ids") or {}).items() if v}
        with db.tx() as c:
            for p in chunk:
                bad = any((p["type"], k, str(p[k])) in lost for k in IDS if p.get(k))
                c.execute("UPDATE plays SET trakt_state=?, trakt_note=? WHERE id=?",
                          ("unmatched" if bad else "sent", "Trakt doesn't know this one" if bad else None, p["id"]))
        time.sleep(1.1)  # Trakt allows one write a second
    return len(ready)


def sync_trakt():
    if not db.get("trakt_refresh"):
        return
    pull_trakt()
    link_trakt()
    if db.get("trakt_mode") == "on" and push_trakt():
        pull_trakt()
        link_trakt()


# ---------------------------------------------------------------- Spotify listening

def import_spotify_recent():
    if not db.get("spotify_refresh"):
        return
    items = spotify("/me/player/recently-played", {"limit": 50}).get("items") or []
    with db.tx() as c:
        for it in items:
            t = it.get("track") or {}
            if not t.get("uri") or t.get("type", "track") != "track":
                continue
            arts, album = t.get("artists") or [{}], t.get("album") or {}
            images = album.get("images") or []
            add_spotify(c, iso_ts(it["played_at"]), (as_int(t.get("duration_ms"), 0) or 0) // 1000, t.get("name"),
                        arts[0].get("name"), album.get("name"), t["uri"], exact=0,
                        image=images[min(1, len(images) - 1)]["url"] if images else None)


def add_spotify(c, ts, secs, title, artist, album, uri, exact, image=None):
    """Add one listen. The live feed and the downloaded history describe the same listens, so pair them up."""
    col = "spotify_file_key" if exact else "spotify_key"
    key = f"{uri or norm(artist) + '|' + norm(title)}@{ts}"
    if c.execute(f"SELECT 1 FROM plays WHERE {col}=?", (key,)).fetchone():
        return 0
    # The feed doesn't say whether its time is the start or the end, so allow one song length either way.
    reach = (secs or 0) + 90
    twin = c.execute(
        f"SELECT id FROM plays WHERE source='spotify' AND end_ts BETWEEN ? AND ? AND {col} IS NULL "
        "AND (uri=? OR (title=? AND grand=?)) ORDER BY ABS(end_ts-?) LIMIT 1",
        (ts - reach, ts + reach, uri, title, artist, ts)).fetchone()
    if twin and exact:
        c.execute("UPDATE plays SET spotify_file_key=?, secs=?, completed=?, exact=1 WHERE id=?",
                  (key, secs, int(secs >= MIN_LISTEN), twin["id"]))
        return 0
    if twin:
        c.execute("UPDATE plays SET spotify_key=?, image=COALESCE(image,?) WHERE id=?", (key, image, twin["id"]))
        return 0
    if exact and c.execute(
            "SELECT 1 FROM plays WHERE source='spotify' AND end_ts BETWEEN ? AND ? AND title=? AND grand=? AND exact=1 "
            "AND ABS(secs-?)<=1 AND (uri IS NULL)!=?", (ts - 60, ts + 60, title, artist, secs, uri is None)).fetchone():
        return 0  # Spotify's one-year and lifetime downloads overlap
    insert(c, "plays", {"source": "spotify", "type": "track", "ts": ts - (secs if exact else 0), "end_ts": ts,
                        "secs": secs, "completed": int(secs >= MIN_LISTEN), "title": title, "album": album,
                        "grand": artist, "uri": uri, col: key, "exact": exact, "image": image})
    return 1


def import_spotify_files(files):
    """files: (name, bytes) pairs, zip or JSON, exactly as Spotify sends them."""
    added = seen = used = 0

    def docs():
        for name, blob in files:
            if name.lower().endswith(".zip"):
                try:
                    z = zipfile.ZipFile(io.BytesIO(blob))
                except zipfile.BadZipFile:
                    raise ServiceError("Spotify", f"{name} isn't a working zip file.") from None
                for info in z.infolist():
                    if wanted(info.filename) and info.file_size < 200 * 1024 * 1024:
                        yield z.read(info)
            else:
                yield blob

    def wanted(n):
        n = n.rsplit("/", 1)[-1].lower()
        return n.endswith(".json") and n.startswith(("streaming_history_audio", "streaminghistory", "endsong"))

    for blob in docs():
        try:
            data = json.loads(blob)
        except ValueError:
            raise ServiceError("Spotify", "One of those files isn't valid JSON.") from None
        if not isinstance(data, list):
            continue
        used += 1
        with db.tx() as c:
            for r in data:
                if not isinstance(r, dict):
                    continue
                if "ts" in r:
                    title, artist = r.get("master_metadata_track_name"), r.get("master_metadata_album_artist_name")
                    row = (r["ts"], r.get("ms_played"), title, artist, r.get("master_metadata_album_album_name"),
                           r.get("spotify_track_uri"))
                elif "endTime" in r:
                    row = (r["endTime"], r.get("msPlayed"), r.get("trackName"), r.get("artistName"), None, None)
                else:
                    continue
                if not row[2] or not row[3]:
                    continue
                seen += 1
                added += add_spotify(c, iso_ts(row[0]), (as_int(row[1], 0) or 0) // 1000, *row[2:], exact=1)
    if not used:
        raise ServiceError("Spotify", "No listening history in there. Look for files named Streaming_History_Audio.")
    return {"found": seen, "added": added}


# ---------------------------------------------------------------- Spotify playlists into Plex

LIKED = "liked"


def refresh_playlists():
    found = []
    for page in spotify_pages("/me/playlists"):
        for p in page.get("items") or []:
            if not p:
                continue
            count = (p.get("items") or p.get("tracks") or {})
            img = p.get("images") or []
            found.append((p["id"], p.get("name") or "Untitled", (p.get("owner") or {}).get("display_name"),
                          count.get("total") if isinstance(count, dict) else None, img[0]["url"] if img else None))
    liked = spotify("/me/tracks", {"limit": 1}).get("total", 0)
    found.insert(0, (LIKED, "Liked Songs", "You", liked, None))
    with db.tx() as c:
        for i, f in enumerate(found):
            c.execute("INSERT INTO playlists(spotify_id,name,owner,total,image,position) VALUES(?,?,?,?,?,?) "
                      "ON CONFLICT(spotify_id) DO UPDATE SET name=excluded.name, owner=excluded.owner, "
                      "total=COALESCE(excluded.total,total), image=excluded.image, position=excluded.position", (*f, i))
        ids = {f[0] for f in found}
        for r in c.execute("SELECT spotify_id, enabled FROM playlists").fetchall():
            if r["spotify_id"] not in ids:
                if r["enabled"]:
                    c.execute("UPDATE playlists SET enabled=0, error='No longer in your Spotify library. "
                              "The Plex copy was left alone.' WHERE spotify_id=?", (r["spotify_id"],))
                else:
                    c.execute("DELETE FROM playlists WHERE spotify_id=?", (r["spotify_id"],))
    db.put(playlists_listed=db.now())


def playlist_tracks(pid):
    path = "/me/tracks" if pid == LIKED else f"/playlists/{spotify_playlist_id(pid)}/items"
    out = []
    for page in spotify_pages(path):
        for it in page.get("items") or []:
            t = (it or {}).get("item") or (it or {}).get("track") or {}
            if not t.get("name") or t.get("type", "track") != "track":
                continue
            out.append({"uri": t.get("uri") or f"local:{norm(t['name'])}", "title": t["name"],
                        "artists": [a["name"] for a in t.get("artists") or [] if a.get("name")] or [""],
                        "album": (t.get("album") or {}).get("name"),
                        "secs": (as_int(t.get("duration_ms"), 0) or 0) // 1000})
    return out


def index_plex_music():
    tracks = []
    for d in plex("GET", "/library/sections").get("Directory") or []:
        if d.get("type") != "artist":
            continue
        for batch in plex_pages(f"/library/sections/{d['key']}/all", {"type": 10}, size=1000):
            tracks += [(as_int(t["ratingKey"]), t.get("title"), t.get("grandparentTitle"), t.get("originalTitle"),
                        t.get("parentTitle"), (as_int(t.get("duration"), 0) or 0) // 1000,
                        as_int(t.get("grandparentRatingKey"))) for t in batch]
    with db.tx() as c:
        c.execute("DELETE FROM plex_tracks")
        c.executemany("INSERT OR REPLACE INTO plex_tracks VALUES(?,?,?,?,?,?,?)", tracks)
    db.put(music_indexed=db.now())
    return len(tracks)


def uri_for(machine, keys):
    return f"server://{machine}/com.plexapp.plugins.library/library/metadata/" + ",".join(map(str, keys))


def plex_playlist_items(key):
    if plex("GET", f"/playlists/{key}", ok404=True) is None:
        return None
    out = []
    for batch in plex_pages(f"/playlists/{key}/items"):
        out += [(as_int(m["playlistItemID"]), as_int(m["ratingKey"])) for m in batch]
    return out


def write_playlist(key, name, target):
    """Make the Plex playlist hold exactly `target`, changing as little as possible. Returns its key."""
    machine = plex("GET", "/identity")["machineIdentifier"]
    current = plex_playlist_items(key) if key else None
    if current is None:
        mc = plex("POST", "/playlists", {"type": "audio", "title": name, "smart": 0, "uri": uri_for(machine, target[:100])})
        key = as_int(mc["Metadata"][0]["ratingKey"])
        for i in range(100, len(target), 100):
            plex("PUT", f"/playlists/{key}/items", {"uri": uri_for(machine, target[i:i + 100])})
        return key
    have = [rk for _, rk in current]
    if have == target:
        return key
    slots = [None] * len(target)  # playlist item id for each position we want
    kept = set()
    for a, b, n in SequenceMatcher(None, have, target, autojunk=False).get_matching_blocks():
        for j in range(n):
            slots[b + j] = current[a + j][0]
            kept.add(current[a + j][0])
    new = [i for i, s in enumerate(slots) if s is None]
    # Add first and remove second, so an interruption never leaves the playlist short.
    for i in range(0, len(new), 100):
        plex("PUT", f"/playlists/{key}/items", {"uri": uri_for(machine, [target[j] for j in new[i:i + 100]])})
    for item, _ in current:
        if item not in kept:
            plex("DELETE", f"/playlists/{key}/items/{item}", ok404=True)
    if new:
        added = [x for x in plex_playlist_items(key) or [] if x[0] not in kept]
        if [rk for _, rk in added] == [target[j] for j in new]:
            for j, (item, _) in zip(new, added):
                slots[j] = item
            if new != list(range(len(target) - len(new), len(target))):
                for j in new:
                    plex("PUT", f"/playlists/{key}/items/{slots[j]}/move", {"after": slots[j - 1]} if j else None)
    return key


def sync_playlist(p, lib, overrides):
    tracks = playlist_tracks(p["spotify_id"])
    target, missing = [], []
    for t in tracks:
        hit = overrides.get(t["uri"])
        if hit not in lib.by_key:
            found = lib.find(t)
            hit = found["rating_key"] if found else None
        if hit:
            target.append(hit)
        else:
            missing.append({"uri": t["uri"], "title": t["title"], "artist": ", ".join(t["artists"]), "album": t["album"]})
    key, error = p["plex_key"], None
    if target:
        key = write_playlist(key, p["name"], target)
    elif tracks:
        error = "None of these songs are in your Plex music library yet, so there's nothing to add."
    else:
        error = "Spotify returned no songs for this one, so nothing was changed."
    with db.tx() as c:
        c.execute("UPDATE playlists SET plex_key=?, matched=?, total=?, missing=?, last_sync=?, error=? WHERE spotify_id=?",
                  (key, len(target), len(tracks), json.dumps(missing), db.now(), error, p["spotify_id"]))


def sync_playlists(only=None):
    if not (db.get("spotify_refresh") and db.get("plex_token")):
        return
    refresh_playlists()
    todo = db.rows("SELECT * FROM playlists WHERE enabled=1" + (" AND spotify_id=?" if only else ""),
                   (only,) if only else ())
    if not todo:
        return
    index_plex_music()
    lib = Library(db.rows("SELECT * FROM plex_tracks"))
    overrides = {r["uri"]: r["rating_key"] for r in db.rows("SELECT * FROM overrides")}
    for p in todo:
        try:
            sync_playlist(p, lib, overrides)
        except ServiceError as e:
            if e.service != "Spotify" or e.status not in (403, 404):
                raise
            with db.tx() as c:
                c.execute("UPDATE playlists SET error=? WHERE spotify_id=?", (str(e), p["spotify_id"]))


def missing_csv():
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Playlist", "Artist", "Song", "Album"])
    for p in db.rows("SELECT name, missing FROM playlists WHERE enabled=1 AND missing IS NOT NULL ORDER BY position"):
        for m in json.loads(p["missing"]):
            # A leading = + - @ would be run as a formula by a spreadsheet.
            w.writerow([("'" + str(v)) if str(v or "")[:1] in "=+-@" and v else v or "" for v in
                        (p["name"], m["artist"], m["title"], m["album"])])
    return out.getvalue()


# ---------------------------------------------------------------- running it all

def plex_job():
    if db.get("plex_token") and db.get("plex_url"):
        import_plex()
    import_tautulli()
    if db.get("plex_token") and db.get("plex_url"):
        enrich()


JOBS = {  # name: (function, minutes between runs)
    "plays": (plex_job, 15),
    "listening": (import_spotify_recent, 15),
    "trakt": (sync_trakt, 15),
    "playlists": (sync_playlists, 360),
}


def run(name, fn=None, wait=False):
    """Run one job at a time. Returns False when another one is busy."""
    if not _run_lock.acquire(blocking=wait):
        return False
    status["running"] = name
    try:
        (fn or JOBS[name][0])()
        status["errors"].pop(name, None)
        db.put(**{f"last_{name}": db.now()})
    except ServiceError as e:
        log.warning("%s: %s", name, e)
        status["errors"][name] = str(e)
    except Exception:
        log.exception("%s failed", name)
        status["errors"][name] = "Something unexpected went wrong. The container log has the details."
    finally:
        status["running"] = None
        _run_lock.release()
    return True


def scheduler():
    due = {n: 0 for n in JOBS}
    while True:
        for name, (_, mins) in JOBS.items():
            if time.time() >= due[name]:
                run(name, wait=True)
                due[name] = time.time() + mins * 60
        time.sleep(20)


def start():
    threading.Thread(target=scheduler, daemon=True, name="scheduler").start()
