"""Stand-ins for Plex, Tautulli, Trakt and Spotify, close enough to test against."""
import io
import re
import threading

from flask import Flask, jsonify, request
from werkzeug.serving import make_server


class World:
    def __init__(self):
        self.plex_history, self.items, self.tracks = [], {}, []
        self.playlists, self.next_id = {}, 9000
        self.tautulli, self.trakt, self.trakt_unknown = [], [], set()
        self.trakt_posts, self.trakt_search, self.trakt_eps = [], [], {}
        self.trakt_down_on_page, self.refreshes, self.refresh_token = None, 0, "r0"
        self.sp_recent, self.sp_playlists, self.sp_tracks, self.sp_liked = [], [], {}, []
        self.calls = []


def build(w):
    app = Flask("fake")
    mc = lambda **k: jsonify(MediaContainer=k)

    @app.before_request
    def note():
        w.calls.append((request.method, request.path))

    def page(rows):
        a, n = int(request.headers.get("X-Plex-Container-Start", 0)), int(request.headers.get("X-Plex-Container-Size", 10**6))
        return mc(size=len(rows[a:a + n]), totalSize=len(rows), Metadata=rows[a:a + n])

    @app.get("/plex/")
    def root():
        return mc(friendlyName="Tower", machineIdentifier="M1")

    @app.get("/plex/identity")
    def identity():
        return mc(machineIdentifier="M1")

    @app.get("/plex/accounts")
    def accounts():
        return mc(Account=[{"id": 0, "name": ""}, {"id": 1, "name": "Ed"}, {"id": 7, "name": "Guest"}])

    @app.get("/plex/status/sessions/history/all")
    def hist():
        assert request.headers["X-Plex-Token"] == "tok"
        acc = int(request.args["accountID"])
        return page(sorted((h for h in w.plex_history if h["accountID"] == acc), key=lambda h: -h["viewedAt"]))

    @app.get("/plex/library/metadata/<keys>")
    def meta(keys):
        got = [w.items[int(k)] for k in keys.split(",") if int(k) in w.items]
        return mc(Metadata=got) if got else ("", 404)

    @app.get("/plex/library/sections")
    def sections():
        return mc(Directory=[{"key": "1", "type": "movie"}, {"key": "5", "type": "artist"}])

    @app.get("/plex/library/sections/5/all")
    def music():
        return page(w.tracks)

    @app.get("/plex/photo/:/transcode")
    def photo():
        from PIL import Image, ImageDraw
        k = int(re.search(r"metadata/(\d+)", request.args["url"]).group(1))
        im = Image.new("RGB", (360, 540), (60 + k * 53 % 160, 50 + k * 97 % 150, 70 + k * 31 % 160))
        ImageDraw.Draw(im).ellipse((60 + k % 80, 120, 300, 360 + k % 90), fill=(230 - k * 41 % 120, 190 - k * 17 % 120, 120 + k * 13 % 120))
        b = io.BytesIO()
        im.save(b, "JPEG")
        return b.getvalue(), 200, {"Content-Type": "image/jpeg"}

    def add(pl, uri):
        assert uri.startswith("server://M1/com.plexapp.plugins.library/library/metadata/")
        for k in uri.rsplit("/", 1)[1].split(","):
            w.next_id += 1
            pl["items"].append([w.next_id, int(k)])

    @app.post("/plex/playlists")
    def pl_new():
        w.next_id += 1
        w.playlists[w.next_id] = {"title": request.args["title"], "items": []}
        key = w.next_id
        add(w.playlists[key], request.args["uri"])
        return mc(Metadata=[{"ratingKey": str(key)}])

    @app.get("/plex/playlists/<int:k>")
    def pl_get(k):
        return mc(Metadata=[{"ratingKey": str(k)}]) if k in w.playlists else ("", 404)

    @app.route("/plex/playlists/<int:k>/items", methods=["GET", "PUT"])
    def pl_items(k):
        if request.method == "PUT":
            add(w.playlists[k], request.args["uri"])
            return mc()
        return page([{"playlistItemID": i, "ratingKey": str(r)} for i, r in w.playlists[k]["items"]])

    @app.delete("/plex/playlists/<int:k>/items/<int:i>")
    def pl_del(k, i):
        w.playlists[k]["items"] = [x for x in w.playlists[k]["items"] if x[0] != i]
        return mc()

    @app.put("/plex/playlists/<int:k>/items/<int:i>/move")
    def pl_move(k, i):
        its = w.playlists[k]["items"]
        it = next(x for x in its if x[0] == i)
        its.remove(it)
        after = request.args.get("after")
        its.insert(next(n for n, x in enumerate(its) if x[0] == int(after)) + 1 if after else 0, it)
        return mc()

    @app.get("/tautulli/api/v2")
    def taut():
        a = request.args
        if a["apikey"] != "tk":
            return jsonify(response={"result": "error", "message": "Invalid apikey"})
        if a["cmd"] == "get_users":
            d = [{"user_id": 0, "friendly_name": "Local", "is_admin": 0}, {"user_id": 55, "friendly_name": "Ed", "is_admin": 1}]
        else:
            r = sorted((x for x in w.tautulli if str(x["user_id"]) == a["user_id"]), key=lambda x: -x["started"])
            d = {"data": r[int(a["start"]):int(a["start"]) + int(a["length"])], "recordsFiltered": len(r)}
        return jsonify(response={"result": "success", "data": d})

    def authed():
        return request.headers.get("Authorization") == "Bearer good"

    @app.post("/trakt/oauth/token")
    def tr_token():
        if request.json["refresh_token"] != w.refresh_token:
            return jsonify(error="invalid_grant"), 400
        w.refreshes += 1
        w.refresh_token = f"r{w.refreshes}"
        import time
        return jsonify(access_token="good", refresh_token=w.refresh_token, expires_in=604800, created_at=int(time.time()))

    @app.route("/trakt/sync/history", methods=["GET", "POST"])
    def tr_hist():
        if not authed():
            return "", 401
        if request.method == "POST":
            w.trakt_posts.append(request.json)
            nf = {"movies": [], "episodes": []}
            for kind in ("movies", "episodes"):
                for x in request.json[kind]:
                    if str(x["ids"].get("tmdb")) in w.trakt_unknown:
                        nf[kind].append({"ids": x["ids"]})
                    else:
                        w.trakt.append(entry(len(w.trakt) + 1, kind[:-1], x["watched_at"], x["ids"]))
            return jsonify(added={}, not_found=nf), 201
        p, lim = int(request.args["page"]), min(int(request.args["limit"]), 2 if w.trakt_down_on_page else 250)
        if w.trakt_down_on_page == p:
            return "", 404
        r = [e for e in reversed(w.trakt) if e["watched_at"] >= request.args.get("start_at", "")]
        return jsonify(r[(p - 1) * lim:p * lim]), 200, {"X-Pagination-Page-Count": str(max(1, -(-len(r) // lim)))}

    @app.get("/trakt/search/<kind>")
    def tr_search(kind):
        return jsonify([{kind: x} for x in w.trakt_search if x["kind"] == kind])

    @app.get("/trakt/shows/<sid>/seasons/<int:s>/episodes/<int:e>")
    def tr_ep(sid, s, e):
        ids = w.trakt_eps.get((sid, s, e))
        return jsonify(ids=ids) if ids else ("", 404)

    @app.get("/spotify/me/player/recently-played")
    def sp_recent():
        return jsonify(items=w.sp_recent[:50])

    def sp_page(rows):
        o, n = int(request.args.get("offset", 0)), min(50, int(request.args.get("limit", 20)))
        nxt = f"{request.base_url}?offset={o + n}&limit={n}" if o + n < len(rows) else None
        return jsonify(items=rows[o:o + n], total=len(rows), next=nxt)

    @app.get("/spotify/me/playlists")
    def sp_pls():
        return sp_page(w.sp_playlists)

    @app.get("/spotify/me/tracks")
    def sp_liked():
        return sp_page([{"track": t} for t in w.sp_liked])

    @app.get("/spotify/playlists/<pid>/items")
    def sp_items(pid):
        return sp_page([{"item": t} for t in w.sp_tracks[pid]]) if pid in w.sp_tracks else ("", 403)

    return app


def entry(i, kind, at, ids, **kw):
    e = {"id": i, "type": kind, "watched_at": at, kind: {"title": kw.get("title", "X"), "ids": ids, "runtime": kw.get("runtime", 40),
         "season": kw.get("season"), "number": kw.get("number"), "genres": kw.get("genres", []), "year": kw.get("year")}}
    if kind == "episode":
        e["show"] = {"title": kw.get("show", "Show"), "ids": {}, "genres": kw.get("genres", [])}
    return e


def serve(w, port=0):
    s = make_server("127.0.0.1", port, build(w), threaded=True)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s
