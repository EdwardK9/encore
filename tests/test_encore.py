import io
import json
import os
import sys
import time
import zipfile
from datetime import date

import pytest

sys.path[:0] = [os.path.dirname(__file__), os.path.dirname(os.path.dirname(__file__))]
import fake  # noqa: E402
from encore import clients, db, stats, sync  # noqa: E402
from encore.matching import Library  # noqa: E402
from encore.web import app  # noqa: E402

T0 = 1_780_000_000  # 28 May 2026
H = {"X-Encore": "1"}


@pytest.fixture
def w(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(sync.time, "sleep", lambda s: None)
    monkeypatch.setenv("TZ", "Europe/London")
    sync.status.update(running=None, errors={})
    db.init()
    world = fake.World()
    s = fake.serve(world)
    base = f"http://127.0.0.1:{s.port}"
    monkeypatch.setattr(clients, "TRAKT", base + "/trakt")
    monkeypatch.setattr(clients, "SPOTIFY", base + "/spotify")
    db.put(plex_url=base + "/plex", plex_token="tok", tautulli_url=base + "/tautulli", trakt_client_id="c",
           trakt_client_secret="s", trakt_refresh="r0", trakt_access="good", trakt_expires=int(time.time()) + 10**6,
           spotify_refresh="x", spotify_access="x", spotify_expires=int(time.time()) + 10**6)
    yield world
    s.shutdown()


def movie(w, k, ts, title="Film", tmdb=None, acc=1, year=2020):
    w.items[k] = {"ratingKey": str(k), "type": "movie", "title": title, "year": year, "duration": 6_000_000,
                  "Genre": [{"tag": "Drama"}], "Guid": [{"id": f"tmdb://{tmdb or k}"}, {"id": f"imdb://tt{k}"}]}
    w.plex_history.append({"historyKey": f"/h/{len(w.plex_history)}", "ratingKey": str(k), "type": "movie", "title": title,
                           "viewedAt": ts, "accountID": acc, "originallyAvailableAt": f"{year}-01-01"})


def taut(w, i, k, start, stop, kind="movie", status=1, **kw):
    w.tautulli.append({"row_id": i, "user_id": 55, "media_type": kind, "started": start, "stopped": stop, "rating_key": k,
                       "play_duration": stop - start, "watched_status": status, "title": "Film", "year": 2020,
                       "grandparent_title": "", "parent_title": "", **kw})


def plays(where="1"):
    return db.rows(f"SELECT * FROM plays WHERE {where} ORDER BY ts")


def test_plex_and_tautulli_are_one_play(w):
    movie(w, 10, T0 + 5400)
    movie(w, 11, T0, acc=7)  # someone else on the server
    sync.plex_job()
    db.put(tautulli_key="tk")
    taut(w, 1, 10, T0, T0 + 5800)
    sync.plex_job()
    sync.plex_job()
    p = plays()
    assert len(p) == 1 and p[0]["secs"] == 5800 and p[0]["tautulli_id"] == 1 and p[0]["plex_key"]


def test_tautulli_first_then_plex(w):
    db.put(tautulli_key="tk")
    taut(w, 1, 10, T0, T0 + 5800)
    sync.import_tautulli()
    movie(w, 10, T0 + 5400)
    sync.import_plex()
    assert len(plays()) == 1


def test_film_split_over_two_nights_counts_once(w):
    db.put(tautulli_key="tk")
    taut(w, 1, 10, T0, T0 + 3000, status=0)
    taut(w, 2, 10, T0 + 86400, T0 + 86400 + 3000, status=1)
    taut(w, 3, 10, T0 + 86400 + 3100, T0 + 86400 + 3200, status=1)  # back for the credits
    movie(w, 10, T0 + 86400 + 2700)
    sync.plex_job()
    assert [p["completed"] for p in plays()] == [0, 1, 0]
    assert sum(p["secs"] for p in plays()) == 6100


def test_same_song_on_repeat_is_kept(w):
    db.put(tautulli_key="tk")
    for i in range(3):
        a = T0 + i * 200
        taut(w, i + 1, 50, a, a + 195, kind="track", grandparent_title="Band", parent_title="Album")
        w.plex_history.append({"historyKey": f"/h/s{i}", "ratingKey": "50", "type": "track", "title": "Film",
                               "grandparentTitle": "Band", "viewedAt": a + 180, "accountID": 1})
    w.items[50] = {"ratingKey": "50", "type": "track", "title": "Film", "duration": 195000}
    sync.plex_job()
    assert len(plays()) == 3


def iso(ts):
    return sync.ts_iso(ts)


def test_trakt_never_duplicates(w):
    movie(w, 10, T0)                 # already scrobbled minutes earlier
    movie(w, 11, T0 + 100000)        # on Trakt, but dated years ago
    movie(w, 12, T0 + 200000)        # new
    movie(w, 13, T0 + 300000, tmdb=13)  # unknown to Trakt
    w.trakt_unknown.add("13")
    w.trakt += [fake.entry(1, "movie", iso(T0 - 600), {"trakt": 1, "tmdb": 10}),
                fake.entry(2, "movie", "2020-01-01T00:00:00.000Z", {"trakt": 2, "imdb": "tt11"})]
    db.put(trakt_mode="on", trakt_enabled_at=T0 + 10**6)
    sync.plex_job()
    sync.sync_trakt()
    sync.sync_trakt()
    assert len(w.trakt_posts) == 1
    assert [m["ids"]["tmdb"] for m in w.trakt_posts[0]["movies"]] == [12, 13]
    assert w.trakt_posts[0]["movies"][0]["watched_at"] == iso(T0 + 200000)
    assert [p["trakt_state"] for p in plays()] == ["have", "have", "sent", "unmatched"]
    # a rewatch after syncing was turned on is sent
    movie(w, 11, T0 + 2 * 10**6)
    sync.plex_job()
    sync.sync_trakt()
    assert len(w.trakt_posts) == 2


def test_nothing_sent_until_turned_on_or_if_history_incomplete(w):
    movie(w, 12, T0)
    sync.plex_job()
    sync.sync_trakt()
    assert not w.trakt_posts
    w.trakt += [fake.entry(i, "movie", iso(T0 - i * 86400), {"tmdb": 100 + i}) for i in range(1, 6)]
    w.trakt_down_on_page = 2
    db.put(trakt_mode="on", trakt_full=None)
    assert sync.run("trakt")
    assert "Trakt" in sync.status["errors"]["trakt"] and not w.trakt_posts


def test_deleted_film_is_found_by_exact_title_and_year(w):
    movie(w, 20, T0, title="The Long Tide", year=2019)
    movie(w, 21, T0 + 90000, title="Twice", year=2018)
    w.items.clear()
    w.trakt_search = [{"kind": "movie", "title": "The Long Tide", "year": 2019, "ids": {"trakt": 77, "tmdb": 770}},
                      {"kind": "movie", "title": "The Long Tide", "year": 1961, "ids": {"trakt": 78}},
                      {"kind": "movie", "title": "Twice", "year": 2018, "ids": {"trakt": 1}},
                      {"kind": "movie", "title": "Twice", "year": 2018, "ids": {"trakt": 2}}]
    db.put(trakt_mode="on")
    sync.plex_job()
    sync.sync_trakt()
    assert w.trakt_posts[0]["movies"][0]["ids"] == {"trakt": 77, "tmdb": 770}
    assert [p["trakt_state"] for p in plays()] == ["sent", "unmatched"]  # two films called Twice: don't guess


def test_trakt_token_renews_once_and_is_kept(w):
    db.put(trakt_expires=0)
    sync.pull_trakt()
    sync.pull_trakt()
    assert w.refreshes == 1 and db.get("trakt_refresh") == "r1"


def sp(i, name, artist="Band", album="Album", secs=200):
    return {"uri": f"spotify:track:{i}", "name": name, "type": "track", "duration_ms": secs * 1000,
            "artists": [{"name": artist}], "album": {"name": album, "images": []}}


def pt(k, title, artist="Band", album="Album", secs=200, ta=None):
    return {"ratingKey": str(k), "title": title, "grandparentTitle": artist, "parentTitle": album, "duration": secs * 1000,
            "originalTitle": ta, "grandparentRatingKey": "900"}


def in_plex(w, title="Mix"):
    return [[r for _, r in p["items"]] for p in w.playlists.values() if p["title"] == title]


def test_playlist_follows_spotify(w):
    w.tracks = [pt(i, f"Tune {i}") for i in range(1, 260)]
    w.sp_playlists = [{"id": "abc", "name": "Mix", "owner": {"display_name": "Ed"}, "items": {"total": 240}, "images": None}]
    w.sp_tracks["abc"] = [sp(i, f"Tune {i}") for i in range(1, 241)] + [sp(999, "Not Owned")]
    w.playlists[1] = {"title": "Mix", "items": [[1, 5]]}  # one Ed made himself
    sync.refresh_playlists()
    with db.tx() as c:
        c.execute("UPDATE playlists SET enabled=1 WHERE spotify_id='abc'")
    sync.sync_playlists()
    assert in_plex(w) == [[5], list(range(1, 241))]
    p = db.one("SELECT * FROM playlists WHERE spotify_id='abc'")
    assert p["matched"] == 240 and json.loads(p["missing"])[0]["title"] == "Not Owned"
    # reorder, remove, insert at the top and repeat a song
    order = [250, 3, 1, 2, *range(10, 200), 1]
    w.sp_tracks["abc"] = [sp(i, f"Tune {i}") for i in order]
    w.calls.clear()
    sync.sync_playlists()
    assert in_plex(w) == [[5], order]
    w.calls.clear()
    sync.sync_playlists()
    assert not [c for c in w.calls if c[0] != "GET"]  # nothing to change, nothing written
    # Spotify hiccup: an empty answer must not empty the Plex playlist
    w.sp_tracks["abc"] = []
    sync.sync_playlists()
    assert in_plex(w)[1] == order
    # closed playlist: explained, others carry on
    del w.sp_tracks["abc"]
    assert sync.run("playlists")
    assert "won't share" in db.one("SELECT error FROM playlists WHERE spotify_id='abc'")["error"]


@pytest.mark.parametrize("title,artist,expect", [
    ("Bright Lights - Remastered 2011", "Band", 1), ("Bright Lights (feat. Someone)", "Band", 1),
    ("Bright Lights - Live at Wembley", "Band", 2), ("Bright Lights - DJ Q Remix", "Band", None),
    ("Bright Lights", "Other People", None), ("Live Forever", "The Band", 3), ("(Hold On) Tight", "Band", 4),
    ("Café del Mar", "Band", 5), ("Brigth Lights", "Band", 1), ("Duet", "Guest", 6), ("Bright Lights", "Beyonce", 7)])
def test_matching(title, artist, expect):
    rows = [(1, "Bright Lights", "Band", None), (2, "Bright Lights (Live)", "Band", None), (3, "Live Forever", "Band", None),
            (4, "(Hold On) Tight", "Band", None), (5, "Cafe Del Mar", "Band", None), (6, "Duet", "Various Artists", "Band & Guest"),
            (7, "Bright Lights", "Beyoncé", None)]
    lib = Library([{"rating_key": k, "title": t, "artist": a, "track_artist": ta, "album": "A", "secs": 200} for k, t, a, ta in rows])
    hit = lib.find({"title": title, "artists": [artist], "album": "B", "secs": 201})
    assert (hit and hit["rating_key"]) == expect


def test_spotify_feed_and_downloads_overlap(w):
    w.sp_recent = [{"track": sp(1, "Song"), "played_at": "2026-06-01T10:03:20.123Z"},
                   {"track": sp(1, "Song"), "played_at": "2026-06-01T10:00:00.000Z"}]
    sync.import_spotify_recent()
    sync.import_spotify_recent()
    assert len(plays()) == 2
    row = lambda ts, ms, name="Song", uri="spotify:track:1": {
        "ts": ts, "ms_played": ms, "master_metadata_track_name": name, "master_metadata_album_artist_name": "Band",
        "master_metadata_album_album_name": "Album", "spotify_track_uri": uri}
    data = [row("2026-06-01T10:00:01Z", 199000), row("2026-06-01T10:03:21Z", 150000),
            row("2025-01-01T08:00:00Z", 200000), row("2025-01-01T09:00:00Z", 9000),
            {"ts": "2025-01-01T09:00:00Z", "ms_played": 9, "master_metadata_track_name": None}]
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("My Data/Streaming_History_Audio_2025.json", json.dumps(data))
        f.writestr("My Data/Userdata.json", "{}")
    assert sync.import_spotify_files([("a.zip", z.getvalue())]) == {"found": 4, "added": 2}
    assert sync.import_spotify_files([("a.zip", z.getvalue())])["added"] == 0
    short = [{"endTime": "2025-01-01 08:00", "artistName": "Band", "trackName": "Song", "msPlayed": 200000}]
    assert sync.import_spotify_files([("StreamingHistory_music_0.json", json.dumps(short).encode())])["added"] == 0
    sync.import_spotify_recent()
    assert len(plays()) == 4 and sum(p["completed"] for p in plays()) == 3
    assert sorted(p["secs"] for p in plays("ts>1700000000 AND spotify_key IS NOT NULL")) == [150, 199]


def test_wrapped(w):
    movie(w, 10, T0)
    movie(w, 10, T0 + 5 * 86400)
    # a whole season ticked off at once isn't watching
    w.trakt += [fake.entry(i, "episode", iso(T0), {"tmdb": 500 + i}, show="Bulk") for i in range(1, 9)]
    # seen at the cinema, and the Plex film that Trakt also has
    w.trakt += [fake.entry(20, "movie", iso(T0 + 86400), {"tmdb": 600}, title="Cinema", runtime=120),
                fake.entry(21, "movie", iso(T0 + 60), {"tmdb": 10})]
    sync.plex_job()
    sync.sync_trakt()
    r = stats.wrapped(date(2026, 1, 1), date(2026, 12, 31))
    assert r["films"] == 3 and r["watch_secs"] == 6000 * 2 + 7200 and r["bulk_ignored"] == 8
    assert r["top_films"][0]["name"] == "Film" and r["top_films"][0]["plays"] == 2
    assert r["genres"][0] == {"name": "Drama", "secs": 12000}
    assert sum(d[1] for d in r["days"]) == r["watch_secs"] == sum(h[0] for h in r["hours"])
    assert stats.wrapped(date(2019, 1, 1), date(2019, 12, 31))["films"] == 0


def test_days_follow_uk_time(w):
    with db.tx() as c:  # 23:30 UTC on 30 June is 00:30 on 1 July in the UK
        sync.insert(c, "plays", {"source": "spotify", "type": "track", "ts": sync.iso_ts("2026-06-30T23:30:00Z"),
                                 "end_ts": 1, "secs": 60, "title": "A", "grand": "B"})
    assert stats.wrapped(date(2026, 7, 1), date(2026, 7, 1))["listen_secs"] == 60
    assert stats.wrapped(date(2026, 6, 30), date(2026, 6, 30))["listen_secs"] == 0


def test_web(w, monkeypatch):
    c = app.test_client()
    assert c.post("/api/settings", json={}).status_code == 403
    assert c.post("/api/settings", json={"plex_token": "", "trakt_access": "evil"}, headers=H).status_code == 200
    assert db.get("plex_token") == "tok" and db.get("trakt_access") == "good"
    text = c.get("/api/status").text
    assert "tok" not in json.loads(text)["settings"].values() and "good" not in text
    assert c.get("/api/wrapped?start=2026-01-01&end=2026-12-31").status_code == 200
    assert c.get("/api/wrapped?start=2026-02-01&end=2026-01-01").status_code == 400
    assert c.post("/api/test/plex", headers=H).json["people"][0]["name"] == "Ed"
    db.put(tautulli_key="wrong")
    assert "wrong" not in c.post("/api/test/tautulli", headers=H).text
    # review, then choose "only from now on"
    db.put(tautulli_key=None)
    movie(w, 10, T0)
    c.post("/api/trakt/preview", json={"skip_known": True}, headers=H)
    for _ in range(100):
        p = c.get("/api/trakt/preview").json
        if p["state"] != "working":
            break
        import threading
        threading.Event().wait(0.05)
    assert p["total"] == 1 and p["items"][0]["title"] == "Film"
    c.post("/api/trakt/mode", json={"mode": "new"}, headers=H)
    sync.sync_trakt()
    assert not w.trakt_posts
    monkeypatch.setenv("APP_PASSWORD", "pw")
    assert c.get("/api/status").status_code == 401 and c.get("/health").status_code == 200
    assert c.get("/api/status", auth=("x", "pw")).status_code == 200


def test_missing_songs_csv_cannot_run_formulas(w):
    with db.tx() as c:
        c.execute("INSERT INTO playlists(spotify_id,name,enabled,missing,position) VALUES('a','Mix',1,?,0)",
                  (json.dumps([{"title": "=1+1", "artist": "B", "album": None}]),))
    assert "'=1+1" in sync.missing_csv()
