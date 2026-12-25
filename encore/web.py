"""Web server: a small JSON API plus the single-page interface."""
import hashlib
import hmac
import json
import os
import re
import threading
from datetime import date

from flask import Flask, Response, jsonify, redirect, request, send_from_directory
from werkzeug.exceptions import HTTPException

from . import __version__, clients, db, stats, sync
from .clients import ServiceError

app = Flask(__name__, static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024
EDITABLE = {"plex_url", "plex_token", "plex_account", "tautulli_url", "tautulli_key", "tautulli_user",
            "trakt_client_id", "trakt_client_secret", "spotify_client_id", "spotify_redirect", "display_name"}
SECRET = {"plex_token", "tautulli_key", "trakt_client_secret"}


@app.before_request
def guard():
    password = os.environ.get("APP_PASSWORD")
    if password and request.path != "/health":
        given = (request.authorization.password if request.authorization else "") or ""
        if not hmac.compare_digest(given.encode(), password.encode()):
            return Response("Password needed", 401, {"WWW-Authenticate": 'Basic realm="Encore"'})
    # Other websites can't add this header, so they can't make your browser change things here.
    if request.method != "GET" and request.headers.get("X-Encore") != "1":
        return jsonify(error="Request refused."), 403


@app.after_request
def headers(r):
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data: blob: https://*.scdn.co "
                                            "https://*.spotifycdn.com; style-src 'self' 'unsafe-inline'; frame-ancestors 'self'")
    if request.path.startswith("/api"):
        r.headers["Cache-Control"] = "no-store"
    return r


@app.errorhandler(ServiceError)
def service_error(e):
    return jsonify(error=str(e), service=e.service), 502


@app.errorhandler(Exception)
def any_error(e):
    if isinstance(e, HTTPException):
        return jsonify(error=e.description), e.code
    app.logger.exception("Unhandled error")
    return jsonify(error="Something unexpected went wrong. The container log has the details."), 500


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/health")
def health():
    db.one("SELECT 1")
    return "ok"


def body():
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else {}


@app.get("/api/status")
def api_status():
    counts = {r["s"]: r["n"] for r in db.rows(
        "SELECT COALESCE(trakt_state,'waiting') s, COUNT(*) n FROM plays WHERE source='plex' AND type!='track' "
        "AND completed=1 GROUP BY 1")}
    return jsonify(
        version=__version__, running=sync.status["running"], errors=sync.status["errors"],
        last={n: int(db.get(f"last_{n}", 0)) for n in sync.JOBS},
        connected={"plex": bool(db.get("plex_url") and db.get("plex_token")), "tautulli": bool(db.get("tautulli_key") and db.get("tautulli_url")),
                   "trakt": bool(db.get("trakt_refresh")), "spotify": bool(db.get("spotify_refresh"))},
        settings={k: (bool(db.get(k)) if k in SECRET else db.get(k, "")) for k in EDITABLE},
        redirect=clients.spotify_redirect(), coverage=stats.coverage(), trakt_counts=counts,
        trakt_mode=db.get("trakt_mode", "off"), trakt_skip_known=db.get("trakt_skip_known", "1") == "1",
        music_indexed=int(db.get("music_indexed", 0)))


@app.post("/api/settings")
def api_settings():
    changes = {}
    for k, v in body().items():
        if k not in EDITABLE:
            continue
        v = str(v or "").strip()
        if k in SECRET and not v:
            continue  # an empty box means "leave it as it is"
        if k in ("plex_url", "tautulli_url", "spotify_redirect") and v:
            if not re.match(r"https?://[^\s/]+", v):
                v = "http://" + v
            v = v.rstrip("/")
        changes[k] = v or None
    if "tautulli_url" in changes or "tautulli_key" in changes:
        changes.setdefault("tautulli_user", None)
    db.put(**changes)
    return jsonify(ok=True)


@app.post("/api/test/<service>")
def api_test(service):
    if service == "plex":
        root = clients.plex("GET", "/")
        people = [{"id": a["id"], "name": a.get("name") or "Unnamed"} for a in
                  clients.plex("GET", "/accounts").get("Account") or [] if a.get("id")]
        return jsonify(name=root.get("friendlyName", "Plex"), people=people)
    if service == "tautulli":
        people = [{"id": u["user_id"], "name": u.get("friendly_name") or u.get("username"), "admin": bool(u.get("is_admin"))}
                  for u in clients.tautulli("get_users") or [] if u.get("user_id")]
        if not db.get("tautulli_user"):
            me = next((p for p in people if p["admin"]), None)
            if me:
                db.put(tautulli_user=me["id"])
        return jsonify(name="Tautulli", people=people)
    return jsonify(error="Unknown service"), 404


@app.post("/api/disconnect/<service>")
def api_disconnect(service):
    keys = {"plex": ["plex_token"], "tautulli": ["tautulli_key"],
            "trakt": ["trakt_access", "trakt_refresh", "trakt_expires", "trakt_full"],
            "spotify": ["spotify_access", "spotify_refresh", "spotify_expires"]}.get(service)
    if not keys:
        return jsonify(error="Unknown service"), 404
    db.put(**{k: None for k in keys})
    if service == "trakt":
        db.put(trakt_mode="off")
    return jsonify(ok=True)


@app.post("/api/plex/login")
def plex_login():
    return jsonify(url=clients.plex_pin_start())


@app.post("/api/plex/poll")
def plex_poll():
    return jsonify(connected=clients.plex_pin_poll())


@app.post("/api/trakt/login")
def trakt_login():
    return jsonify(clients.trakt_device_start())


@app.post("/api/trakt/poll")
def trakt_poll():
    return jsonify(state=clients.trakt_device_poll())


@app.post("/api/spotify/login")
def spotify_login():
    return jsonify(url=clients.spotify_auth_url())


@app.post("/api/spotify/finish")
def spotify_finish():
    clients.spotify_finish(str(body().get("url", "")))
    return jsonify(ok=True)


@app.get("/spotify/callback")
def spotify_callback():
    try:
        clients.spotify_finish(request.url)
    except ServiceError as e:
        return Response(str(e), 400, mimetype="text/plain")
    return redirect("/#setup")


@app.post("/api/spotify/import")
def spotify_import():
    files = [(f.filename or "", f.read()) for f in request.files.getlist("files")]
    if not files:
        return jsonify(error="Choose the zip file Spotify sent you."), 400
    out = {}
    sync.run("import", lambda: out.update(sync.import_spotify_files(files)), wait=True)
    err = sync.status["errors"].pop("import", None)
    return (jsonify(error=err), 400) if err else jsonify(out)


@app.post("/api/run/<name>")
def api_run(name):
    if name not in sync.JOBS:
        return jsonify(error="Unknown job"), 404
    if sync.status["running"]:
        return jsonify(error="Another sync is running. Try again when it finishes."), 409
    only = body().get("playlist")
    fn = (lambda: sync.sync_playlists(only)) if name == "playlists" and only else None
    threading.Thread(target=sync.run, args=(name, fn), daemon=True).start()
    return jsonify(ok=True)


# ---------------------------------------------------------------- Trakt review

preview = {"state": "none"}


@app.post("/api/trakt/preview")
def trakt_preview():
    """Work out what would be sent, without sending it. Runs in the background; GET returns the result."""
    if db.get("trakt_mode") == "on":
        return jsonify(error="Turn syncing off before reviewing again."), 409
    if preview["state"] == "working":
        return jsonify(ok=True)
    skip = bool(body().get("skip_known", True))
    db.put(trakt_skip_known=int(skip), trakt_enabled_at=db.now())
    preview.clear()
    preview["state"] = "working"

    def work():
        with db.tx() as c:
            c.execute("UPDATE plays SET trakt_state=NULL, trakt_note=NULL "
                      "WHERE trakt_state IN ('have','unmatched','skip')")
        sync.plex_job()
        sync.pull_trakt()
        sync.link_trakt()
        ready = sync.plan_trakt(skip)
        preview.update(total=len(ready), items=[describe(p) for p in reversed(ready[-300:])])

    def go():
        sync.run("preview", work, wait=True)
        err = sync.status["errors"].pop("preview", None)
        preview.update(state="failed", error=err) if err else preview.update(state="ready")

    threading.Thread(target=go, daemon=True).start()
    return jsonify(ok=True)


@app.get("/api/trakt/preview")
def trakt_preview_result():
    return jsonify(preview)


def describe(p):
    ep = p["type"] == "episode"
    return {"id": p["id"], "title": p["grand"] if ep else p["title"], "ts": p["end_ts"],
            "sub": f"S{p['season'] or 0:02d}E{p['episode'] or 0:02d} {p['title'] or ''}".strip() if ep else str(p["year"] or "")}


@app.post("/api/trakt/mode")
def trakt_mode():
    mode = body().get("mode")
    if mode not in ("all", "new", "off"):
        return jsonify(error="Unknown choice"), 400
    if mode == "new":
        with db.tx() as c:
            c.execute("UPDATE plays SET trakt_state='skip', trakt_note='Before you turned syncing on' "
                      "WHERE source='plex' AND type!='track' AND trakt_state IS NULL")
    db.put(trakt_mode="off" if mode == "off" else "on")
    preview.clear()
    preview["state"] = "none"
    return jsonify(ok=True)


@app.get("/api/trakt/log")
def trakt_log():
    state = request.args.get("state", "sent")
    return jsonify([{**describe(p), "note": p["trakt_note"]} for p in db.rows(
        "SELECT * FROM plays WHERE source='plex' AND type!='track' AND completed=1 AND trakt_state=? "
        "ORDER BY end_ts DESC LIMIT 200", (state,))])


# ---------------------------------------------------------------- playlists

@app.get("/api/playlists")
def api_playlists():
    out = db.rows("SELECT * FROM playlists ORDER BY position")
    for p in out:
        p["missing"] = json.loads(p["missing"] or "[]")
    return jsonify(out)


@app.post("/api/playlists/refresh")
def playlists_refresh():
    sync.refresh_playlists()
    return api_playlists()


@app.post("/api/playlists/toggle")
def playlists_toggle():
    d = body()
    with db.tx() as c:
        c.execute("UPDATE playlists SET enabled=? WHERE spotify_id=?", (int(bool(d.get("on"))), str(d.get("id"))))
    return jsonify(ok=True)


@app.get("/api/music/search")
def music_search():
    words = [w for w in request.args.get("q", "").split() if w][:6]
    if not words:
        return jsonify([])
    esc = [w.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") for w in words]
    where = " AND ".join("(title || ' ' || artist || ' ' || COALESCE(album,'')) LIKE ? ESCAPE '\\'" for _ in esc)
    return jsonify(db.rows(f"SELECT rating_key, title, artist, album FROM plex_tracks WHERE {where} LIMIT 25",
                           [f"%{w}%" for w in esc]))


@app.post("/api/music/match")
def music_match():
    d = body()
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO overrides VALUES(?,?,?)",
                  (str(d["uri"]), int(d["rating_key"]), str(d.get("label", ""))))
    return jsonify(ok=True)


@app.get("/api/playlists/missing.csv")
def playlists_missing():
    return Response("\ufeff" + sync.missing_csv(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=missing-from-plex.csv"})


# ---------------------------------------------------------------- wrapped

@app.get("/api/wrapped")
def api_wrapped():
    try:
        a, b = date.fromisoformat(request.args["start"]), date.fromisoformat(request.args["end"])
    except (KeyError, ValueError):
        return jsonify(error="Choose a start and end date."), 400
    if b < a:
        return jsonify(error="The end date is before the start date."), 400
    if a.year < 1971 or b.year > 2200:
        return jsonify(error="Choose dates after 1970."), 400
    return jsonify(stats.wrapped(a, b))


@app.get("/img/<int:key>")
def image(key):
    folder = os.path.join(db.DATA_DIR, "img")
    path = os.path.join(folder, f"{key}.jpg")
    if not os.path.exists(path):
        try:
            r = clients.plex("GET", "/photo/:/transcode", {
                "url": f"/library/metadata/{key}/thumb/1", "width": 360, "height": 540, "minSize": 1, "upscale": 1,
                "format": "jpeg"}, raw=True, ok404=True, headers={"Accept": "image/*"})
        except ServiceError:
            return "", 404
        if r is None or not r.headers.get("Content-Type", "").startswith("image/"):
            return "", 404
        os.makedirs(folder, exist_ok=True)
        tmp = f"{path}.{hashlib.md5(os.urandom(8)).hexdigest()}"
        with open(tmp, "wb") as f:
            f.write(r.content)
        os.replace(tmp, path)
    return send_from_directory(folder, f"{key}.jpg", max_age=604800)
