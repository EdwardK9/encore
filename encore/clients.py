"""Thin clients for Plex, Tautulli, Trakt and Spotify."""
import base64
import hashlib
import re
import secrets
import threading
import time
import uuid
from urllib.parse import parse_qs, quote, urlencode, urlparse

import requests

from . import __version__, db

UA = f"Encore/{__version__}"
TRAKT = "https://api.trakt.tv"
SPOTIFY = "https://api.spotify.com/v1"
SPOTIFY_ACCOUNTS = "https://accounts.spotify.com"
PLEX_TV = "https://plex.tv"
OOB = "urn:ietf:wg:oauth:2.0:oob"
_token_lock = threading.RLock()


class ServiceError(Exception):
    """A problem worth showing to the person, in plain words."""

    def __init__(self, service, message, status=None):
        super().__init__(message)
        self.service, self.status = service, status


def _call(service, method, url, retries=3, **kw):
    kw.setdefault("timeout", 30)
    headers = {"User-Agent": UA, "Accept": "application/json", **kw.pop("headers", {})}
    for attempt in range(retries):
        try:
            r = requests.request(method, url, headers=headers, **kw)
        except requests.RequestException as e:
            # Only a read is safe to repeat blindly: a write may have landed.
            if method == "GET" and attempt < retries - 1:
                time.sleep(1 + attempt)
                continue
            kind = "took too long to answer" if isinstance(e, requests.Timeout) else "could not be reached"
            raise ServiceError(service, f"{service} {kind} at {urlparse(url).netloc}.") from None
        if r.status_code == 429:
            try:
                wait = int(float(r.headers.get("Retry-After", 5)))
            except ValueError:
                wait = 5
            if attempt == retries - 1 or wait > 120:
                raise ServiceError(service, f"{service} asked us to slow down. Encore will try again later.", 429)
            time.sleep(wait + 0.5)
            continue
        if r.status_code >= 500 and method == "GET" and attempt < retries - 1:
            time.sleep(2 + attempt * 2)
            continue
        return r


def _json(service, r):
    try:
        return r.json()
    except ValueError:
        raise ServiceError(service, f"{service} sent back something that isn't data. Check its address.",
                           r.status_code) from None


# ---------------------------------------------------------------- Plex

def plex_client_id():
    cid = db.get("plex_client_id")
    if not cid:
        cid = str(uuid.uuid4())
        db.put(plex_client_id=cid)
    return cid


def _plex_headers():
    return {"X-Plex-Client-Identifier": plex_client_id(), "X-Plex-Product": "Encore",
            "X-Plex-Version": __version__}


def plex(method, path, params=None, headers=None, raw=False, ok404=False):
    url, token = db.get("plex_url"), db.get("plex_token")
    if not (url and token):
        raise ServiceError("Plex", "Plex isn't connected yet.")
    r = _call("Plex", method, url.rstrip("/") + path, params=params,
              headers={**_plex_headers(), "X-Plex-Token": token, **(headers or {})}, timeout=60)
    if r.status_code == 404 and ok404:
        return None
    if r.status_code in (401, 403):
        raise ServiceError("Plex", "Plex refused the sign-in. Connect it again in Setup.", r.status_code)
    if r.status_code >= 400:
        raise ServiceError("Plex", f"Plex answered with an error ({r.status_code}).", r.status_code)
    if raw:
        return r
    if not r.content:
        return {}
    return _json("Plex", r).get("MediaContainer", {})


def plex_pages(path, params=None, size=500):
    start = 0
    while True:
        mc = plex("GET", path, params, {"X-Plex-Container-Start": str(start), "X-Plex-Container-Size": str(size)})
        batch = mc.get("Metadata") or []
        if batch:
            yield batch
        start += size
        if len(batch) < size or start >= int(mc.get("totalSize", start + 1)):
            return


def plex_pin_start():
    r = _call("Plex", "POST", f"{PLEX_TV}/api/v2/pins", data={"strong": "true"}, headers=_plex_headers())
    d = _json("Plex", r)
    if "code" not in d:
        raise ServiceError("Plex", "Plex didn't start the sign-in. Try again.")
    db.put(plex_pin=d["id"])
    q = urlencode({"clientID": plex_client_id(), "code": d["code"], "context[device][product]": "Encore"})
    return f"https://app.plex.tv/auth#?{q}"


def plex_pin_poll():
    pin = db.get("plex_pin")
    if not pin:
        return False
    d = _json("Plex", _call("Plex", "GET", f"{PLEX_TV}/api/v2/pins/{pin}", headers=_plex_headers()))
    if d.get("authToken"):
        db.put(plex_token=d["authToken"], plex_pin=None)
        return True
    return False


# ---------------------------------------------------------------- Tautulli

def tautulli(cmd, **params):
    url, key = db.get("tautulli_url"), db.get("tautulli_key")
    if not (url and key):
        raise ServiceError("Tautulli", "Tautulli isn't connected yet.")
    r = _call("Tautulli", "GET", url.rstrip("/") + "/api/v2",
              params={"apikey": key, "cmd": cmd, **params}, timeout=90)
    resp = _json("Tautulli", r).get("response", {})
    if resp.get("result") != "success":
        msg = str(resp.get("message") or "no reason given").replace(key, "…")
        raise ServiceError("Tautulli", f"Tautulli said no: {msg}")
    return resp.get("data")


# ---------------------------------------------------------------- Trakt

def _trakt_headers():
    return {"trakt-api-version": "2", "trakt-api-key": db.get("trakt_client_id", "")}


def trakt_device_start():
    if not (db.get("trakt_client_id") and db.get("trakt_client_secret")):
        raise ServiceError("Trakt", "Add your Trakt client ID and secret first.")
    r = _call("Trakt", "POST", f"{TRAKT}/oauth/device/code", json={"client_id": db.get("trakt_client_id")},
              headers=_trakt_headers())
    if r.status_code != 200:
        raise ServiceError("Trakt", "Trakt didn't accept that client ID. Check it and try again.", r.status_code)
    d = r.json()
    db.put(trakt_device=d["device_code"])
    return {"code": d["user_code"], "url": d["verification_url"], "interval": d.get("interval", 5),
            "expires": d.get("expires_in", 600)}


def _trakt_save(d):
    db.put(trakt_access=d["access_token"], trakt_refresh=d["refresh_token"],
           trakt_expires=int(d.get("created_at") or time.time()) + int(d["expires_in"]))


def trakt_device_poll():
    r = _call("Trakt", "POST", f"{TRAKT}/oauth/device/token", headers=_trakt_headers(), json={
        "code": db.get("trakt_device"), "client_id": db.get("trakt_client_id"),
        "client_secret": db.get("trakt_client_secret")})
    if r.status_code == 200:
        _trakt_save(r.json())
        db.put(trakt_device=None, trakt_full=None)
        return "connected"
    if r.status_code == 400:
        return "waiting"
    db.put(trakt_device=None)
    raise ServiceError("Trakt", {
        410: "That code ran out. Start again for a new one.", 418: "You pressed No on Trakt, so nothing was connected.",
        404: "Trakt didn't recognise the code. Start again."}.get(
            r.status_code, "Trakt refused. Check the client secret and start again."), r.status_code)


def _trakt_token():
    with _token_lock:  # refresh tokens are single use, so only one refresh may run at a time
        if not db.get("trakt_refresh"):
            raise ServiceError("Trakt", "Trakt isn't connected yet.")
        if int(db.get("trakt_expires", 0)) - 3600 > time.time():
            return db.get("trakt_access")
        r = _call("Trakt", "POST", f"{TRAKT}/oauth/token", headers=_trakt_headers(), json={
            "refresh_token": db.get("trakt_refresh"), "client_id": db.get("trakt_client_id"),
            "client_secret": db.get("trakt_client_secret"), "redirect_uri": OOB, "grant_type": "refresh_token"})
        if r.status_code in (400, 401):
            raise ServiceError("Trakt", "Trakt signed Encore out. Connect it again in Setup.", r.status_code)
        if r.status_code != 200:
            raise ServiceError("Trakt", f"Trakt couldn't renew the sign-in ({r.status_code}). It will retry.",
                               r.status_code)
        _trakt_save(r.json())
        return db.get("trakt_access")


def trakt(method, path, params=None, body=None, ok404=False):
    r = _call("Trakt", method, TRAKT + path, params=params, json=body, timeout=60,
              headers={**_trakt_headers(), "Authorization": f"Bearer {_trakt_token()}"})
    if r.status_code == 404 and ok404:
        return None, r.headers
    if r.status_code == 401:
        db.put(trakt_expires=0)
        raise ServiceError("Trakt", "Trakt didn't accept the sign-in. Encore will renew it on the next run.", 401)
    if r.status_code == 420:
        raise ServiceError("Trakt", "Your Trakt account has reached one of its limits.", 420)
    if r.status_code >= 400:
        raise ServiceError("Trakt", f"Trakt answered with an error ({r.status_code}).", r.status_code)
    return _json("Trakt", r), r.headers


# ---------------------------------------------------------------- Spotify

SCOPES = "playlist-read-private playlist-read-collaborative user-library-read user-read-recently-played"
DEFAULT_REDIRECT = "http://127.0.0.1:8477/spotify/callback"


def spotify_redirect():
    return db.get("spotify_redirect") or DEFAULT_REDIRECT


def spotify_auth_url():
    cid = db.get("spotify_client_id")
    if not cid:
        raise ServiceError("Spotify", "Add your Spotify client ID first.")
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(16)
    db.put(spotify_verifier=verifier, spotify_state=state)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return f"{SPOTIFY_ACCOUNTS}/authorize?" + urlencode({
        "client_id": cid, "response_type": "code", "redirect_uri": spotify_redirect(), "scope": SCOPES,
        "code_challenge_method": "S256", "code_challenge": challenge, "state": state})


def spotify_finish(url):
    q = parse_qs(urlparse(url.strip()).query)
    if q.get("error"):
        raise ServiceError("Spotify", "Spotify said access was refused. Start again and press Agree.")
    if not q.get("code"):
        raise ServiceError("Spotify", "That address has no code in it. Copy the whole address, from http to the end.")
    if not db.get("spotify_state") or q.get("state", [""])[0] != db.get("spotify_state"):
        raise ServiceError("Spotify", "That address is from an older attempt. Press Connect and use the new one.")
    r = _call("Spotify", "POST", f"{SPOTIFY_ACCOUNTS}/api/token", data={
        "grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": spotify_redirect(),
        "client_id": db.get("spotify_client_id"), "code_verifier": db.get("spotify_verifier")})
    if r.status_code != 200:
        raise ServiceError("Spotify", "Spotify didn't accept the code. They only last a few minutes, so start again.")
    _spotify_save(r.json())
    db.put(spotify_state=None, spotify_verifier=None)


def _spotify_save(d):
    db.put(spotify_access=d["access_token"], spotify_expires=int(time.time()) + int(d["expires_in"]),
           spotify_refresh=d.get("refresh_token") or db.get("spotify_refresh"))


def _spotify_token():
    with _token_lock:
        if not db.get("spotify_refresh"):
            raise ServiceError("Spotify", "Spotify isn't connected yet.")
        if int(db.get("spotify_expires", 0)) - 120 > time.time():
            return db.get("spotify_access")
        r = _call("Spotify", "POST", f"{SPOTIFY_ACCOUNTS}/api/token", data={
            "grant_type": "refresh_token", "refresh_token": db.get("spotify_refresh"),
            "client_id": db.get("spotify_client_id")})
        if r.status_code in (400, 401):
            raise ServiceError("Spotify", "Spotify signed Encore out. Connect it again in Setup.", r.status_code)
        if r.status_code != 200:
            raise ServiceError("Spotify", "Spotify couldn't renew the sign-in. It will retry.", r.status_code)
        _spotify_save(r.json())
        return db.get("spotify_access")


def spotify(path, params=None):
    r = _call("Spotify", "GET", path if path.startswith("http") else SPOTIFY + path, params=params,
              headers={"Authorization": f"Bearer {_spotify_token()}"})
    if r.status_code == 403:
        raise ServiceError("Spotify", "Spotify won't share this. Your developer app needs an active Premium account, "
                           "and some playlists are closed to apps.", 403)
    if r.status_code == 404:
        raise ServiceError("Spotify", "Spotify doesn't make this playlist available to apps.", 404)
    if r.status_code >= 400:
        raise ServiceError("Spotify", f"Spotify answered with an error ({r.status_code}).", r.status_code)
    return _json("Spotify", r)


def spotify_pages(path, params=None):
    d = spotify(path, {"limit": 50, **(params or {})})
    while True:
        yield d
        nxt = d.get("next")
        # Only ever follow Spotify's own links: the request carries the access token.
        if not nxt or not nxt.startswith(SPOTIFY + "/"):
            return
        d = spotify(nxt)


def spotify_playlist_id(s):
    return quote(re.sub(r"[^A-Za-z0-9]", "", s))
