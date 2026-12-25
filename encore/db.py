"""SQLite storage. One small file in DATA_DIR holds settings, plays and sync state."""
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

DATA_DIR = os.environ.get("DATA_DIR", "/data")
_write_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);

-- One row per thing watched or heard. Plex and Tautulli reports of the same play share a row.
CREATE TABLE IF NOT EXISTS plays (
  id INTEGER PRIMARY KEY,
  source TEXT NOT NULL,            -- plex | spotify
  type TEXT NOT NULL,              -- movie | episode | track
  ts INTEGER NOT NULL,             -- when it started (or was reported), unix seconds UTC
  end_ts INTEGER NOT NULL,
  secs INTEGER,                    -- time actually spent; NULL until we know the length
  completed INTEGER NOT NULL DEFAULT 1,
  title TEXT, album TEXT, grand TEXT,   -- grand = show or artist
  season INTEGER, episode INTEGER, year INTEGER,
  rating_key INTEGER, parent_key INTEGER, grand_key INTEGER,
  image TEXT, uri TEXT,
  tautulli_id INTEGER UNIQUE, plex_key TEXT UNIQUE, spotify_key TEXT UNIQUE, spotify_file_key TEXT UNIQUE,
  exact INTEGER NOT NULL DEFAULT 0,     -- 1 when secs was measured rather than assumed
  trakt_state TEXT, trakt_note TEXT     -- NULL | sent | have | skip | unmatched
);
CREATE INDEX IF NOT EXISTS plays_ts ON plays(ts);
CREATE INDEX IF NOT EXISTS plays_key ON plays(rating_key, ts);
CREATE INDEX IF NOT EXISTS plays_end ON plays(source, end_ts);
CREATE INDEX IF NOT EXISTS plays_trakt ON plays(trakt_state, type);

-- A copy of your Trakt history, used to avoid duplicates and to fill in the Wrapped.
CREATE TABLE IF NOT EXISTS trakt_history (
  id INTEGER PRIMARY KEY, type TEXT, ts INTEGER, title TEXT, show TEXT,
  season INTEGER, episode INTEGER, year INTEGER,
  trakt TEXT, imdb TEXT, tmdb TEXT, tvdb TEXT,
  secs INTEGER, genres TEXT, play_id INTEGER
);
CREATE INDEX IF NOT EXISTS trakt_ts ON trakt_history(ts);

CREATE TABLE IF NOT EXISTS items (
  rating_key INTEGER PRIMARY KEY, type TEXT, title TEXT, year INTEGER, secs INTEGER,
  genres TEXT, grand_key INTEGER, trakt TEXT, imdb TEXT, tmdb TEXT, tvdb TEXT,
  missing INTEGER DEFAULT 0, searched INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS plex_tracks (
  rating_key INTEGER PRIMARY KEY, title TEXT, artist TEXT, track_artist TEXT,
  album TEXT, secs INTEGER, artist_key INTEGER
);
CREATE TABLE IF NOT EXISTS playlists (
  spotify_id TEXT PRIMARY KEY, name TEXT, owner TEXT, total INTEGER, image TEXT,
  position INTEGER, enabled INTEGER DEFAULT 0, plex_key INTEGER, last_sync INTEGER,
  matched INTEGER, missing TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS overrides (uri TEXT PRIMARY KEY, rating_key INTEGER, label TEXT);
"""


def connect():
    c = sqlite3.connect(os.path.join(DATA_DIR, "encore.db"), timeout=30)
    c.row_factory = sqlite3.Row
    return c


@contextmanager
def tx():
    """Write transaction. Never make a network call inside one."""
    with _write_lock:
        c = connect()
        try:
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()


def rows(sql, args=()):
    c = connect()
    try:
        return [dict(r) for r in c.execute(sql, args)]
    finally:
        c.close()


def one(sql, args=()):
    r = rows(sql, args)
    return r[0] if r else None


def init():
    os.makedirs(DATA_DIR, exist_ok=True)
    with tx() as c:
        c.executescript(SCHEMA)
    try:
        os.chmod(os.path.join(DATA_DIR, "encore.db"), 0o600)  # holds access tokens
    except OSError:
        pass


def get(key, default=None):
    r = one("SELECT value FROM settings WHERE key=?", (key,))
    if r and r["value"] not in (None, ""):
        return r["value"]
    return os.environ.get("ENCORE_" + key.upper()) or default


def put(**kv):
    with tx() as c:
        for k, v in kv.items():
            if v is None:
                c.execute("DELETE FROM settings WHERE key=?", (k,))
            else:
                c.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                          (k, str(v)))


def now():
    return int(time.time())
