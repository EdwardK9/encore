"""Runs Encore with a year of made-up plays, for working on the interface: python tests/demo.py [empty]"""
import os
import random
import sys
import tempfile
import time
from datetime import datetime

sys.path[:0] = [os.path.dirname(__file__), os.path.dirname(os.path.dirname(__file__))]
os.environ.update(DATA_DIR=tempfile.mkdtemp(), ENCORE_NO_SCHEDULER="1", TZ="Europe/London")
import fake  # noqa: E402
from encore import clients, db, sync  # noqa: E402

db.init()
w = fake.World()
s = fake.serve(w)
base = f"http://127.0.0.1:{s.port}"
clients.TRAKT, clients.SPOTIFY = base + "/trakt", base + "/spotify"
if "empty" not in sys.argv:
    r = random.Random(4)
    far = int(time.time()) + 10**6
    db.put(plex_url=base + "/plex", plex_token="tok", tautulli_url=base + "/tautulli", tautulli_key="tk", trakt_client_id="c",
           trakt_client_secret="s", trakt_refresh="r", trakt_access="good", trakt_expires=far, spotify_refresh="x",
           spotify_access="x", spotify_expires=far)
    shows = ["Harbour Lights", "The Night Desk", "Copper & Salt", "Second Shift", "Odd Jobs", "The Quiet Mile", "Bramble Lane"]
    films = ["The Long Tide", "Paper Moons Over Leeds", "Nine Lanterns", "Slow Train North", "The Clockmaker's Son", "Halfway Home"]
    artists = ["Velvet Pylon", "Marlowe Kay", "The Kettle Drums", "Sunday Drivers Club", "Ada Fenn", "Low Tide Radio"]
    words = "Bright Paper Winter Copper Slow Electric Morning Glass Hollow Golden".split()
    nouns = "Harbour Signal Weather Engine Letters Motorway Garden Static Avenue".split()
    genre = [["Drama"], ["Comedy", "Crime"], ["Drama", "History"], ["Comedy"], ["Reality"], ["Thriller", "Drama"], ["Animation"]]
    for i, name in enumerate(shows):
        w.items[100 + i] = {"ratingKey": str(100 + i), "type": "show", "title": name, "Genre": [{"tag": g} for g in genre[i]]}
    for i, name in enumerate(films):
        w.items[200 + i] = {"ratingKey": str(200 + i), "type": "movie", "title": name, "year": 2015 + i, "duration": 6600000,
                            "Genre": [{"tag": genre[i][0]}], "Guid": [{"id": f"tmdb://{200 + i}"}]}
    year, n, ep = datetime.now().year, 0, [0] * 7
    day0 = int(datetime(year - 1, 1, 1).timestamp())
    with db.tx() as c:
        for d in range((int(time.time()) - day0) // 86400):
            season = 1.5 if d % 365 < 60 or d % 365 > 320 else .7
            t = day0 + d * 86400 + 19 * 3600 + r.randrange(5400)
            for _ in range(min(12, int(r.expovariate(1 / (1.6 * season))) + (9 if r.random() < .012 else 0))):
                n += 1
                i = min(6, int(r.expovariate(.6)))
                ep[i] += 1
                k = 10000 + n
                w.items[k] = {"ratingKey": str(k), "type": "episode", "title": f"Part {ep[i]}", "duration": 2700000,
                              "grandparentKey": f"/library/metadata/{100 + i}", "Guid": [{"id": f"tmdb://{k}"}]}
                w.tautulli.append({"row_id": n, "user_id": 55, "media_type": "episode", "started": t, "stopped": t + 2600,
                                   "play_duration": 2600, "watched_status": 1, "title": f"Part {ep[i]}", "grandparent_title": shows[i],
                                   "parent_media_index": 1 + ep[i] // 10, "media_index": 1 + ep[i] % 10, "rating_key": k,
                                   "grandparent_rating_key": 100 + i, "year": year})
                if r.random() < .8:
                    w.trakt.append(fake.entry(n, "episode", sync.ts_iso(t + 2600), {"trakt": k, "tmdb": k}))
                t += 2700
            if r.random() < .13:
                n += 1
                i = min(5, int(r.expovariate(.5)))
                w.tautulli.append({"row_id": n, "user_id": 55, "media_type": "movie", "started": t, "stopped": t + 6500, "play_duration": 6500,
                                   "watched_status": 1, "title": films[i], "grandparent_title": "", "rating_key": 200 + i, "year": 2015 + i})
            t = day0 + d * 86400 + 7 * 3600
            for _ in range(int(r.expovariate(1 / 22))):
                i, j = min(5, int(r.expovariate(.55))), min(39, int(r.expovariate(.12)))
                title = f"{words[(j + i) % 10]} {nouns[(j * 3 + i) % 9]}"
                own = r.random() < .3
                sync.insert(c, "plays", {"source": "plex" if own else "spotify", "type": "track", "ts": t, "end_ts": t + 205, "secs": 205,
                                         "title": title, "grand": artists[i], "album": f"{nouns[(i + j // 8) % 9]}s",
                                         "grand_key": 300 + i if own else None, "parent_key": 400 + i * 5 + j // 8 if own else None})
                t += 215 + r.choice([0, 0, 0, 0, 5000])
    w.tracks = [{"ratingKey": str(5000 + i), "title": f"{words[i % 10]} {nouns[i % 9]}", "grandparentTitle": artists[i % 6], "parentTitle": "Static",
                 "duration": 205000, "grandparentRatingKey": str(300 + i % 6)} for i in range(90)]
    song = lambda i: {"uri": f"spotify:track:{i}", "name": f"{words[i % 10]} {nouns[i % 9]}", "type": "track", "duration_ms": 205000,
                      "artists": [{"name": artists[i % 6]}], "album": {"name": "Static"}}
    w.sp_liked = [song(i) for i in range(70)]
    for pid, name, a, b in (("p1", "Kitchen radio", 0, 40), ("p2", "Long drives", 30, 96), ("p3", "Running", 80, 95)):
        w.sp_playlists.append({"id": pid, "name": name, "owner": {"display_name": "Ed"}, "items": {"total": b - a}, "images": []})
        w.sp_tracks[pid] = [song(i) if i < 90 else {**song(i), "name": f"Only on Spotify {i}"} for i in range(a, b)]
    sync.run("plays")
    sync.run("trakt")
    sync.refresh_playlists()
    with db.tx() as c:
        c.execute("UPDATE playlists SET enabled=1 WHERE spotify_id IN ('p1','p2')")
    sync.run("playlists")
    print(sync.status, flush=True)
from waitress import serve  # noqa: E402

from encore.web import app  # noqa: E402

serve(app, host="127.0.0.1", port=int(os.environ.get("PORT", 8477)))
