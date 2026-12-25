"""Find a Spotify track in the Plex music library."""
import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher

# Words that mark a genuinely different recording.
VERSION = {
    "live": r"\blive\b", "remix": r"\b(re)?mix(ed)?\b|\bvip\b", "acoustic": r"\bacoustic\b|\bunplugged\b",
    "instrumental": r"\binstrumental\b", "demo": r"\bdemo\b", "karaoke": r"\bkaraoke\b",
    "speed": r"\b(sped up|slowed|nightcore)\b", "cover": r"\bcover\b",
}
# Words that only describe a release of the same recording.
HARMLESS = (r"\b(remaster(ed)?|radio edit|edit|single|album|mono|stereo|version|deluxe|bonus|explicit|clean|original"
            r"|anniversary|edition|from|feat|ft|featuring|with|soundtrack|recorded at)\b")
FEAT = re.compile(r"\s+(feat\.?|ft\.?|featuring)\s+.*$", re.I)
BRACKET = re.compile(r"[(\[]([^)\]]*)[)\]]")
ORIGINAL_MIX = re.compile(r"\b(original mix|mono mix|stereo mix)\b", re.I)


def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower().replace("&", " and ")
    s = re.sub(r"['’`]", "", s)
    return " ".join(re.sub(r"[^\w]+", " ", s).replace("_", " ").split())


def norm_artist(s):
    s = norm(s)
    return s[4:] if s.startswith("the ") and len(s) > 4 else s


def split_title(title):
    """Return (plain title, set of version marks such as 'live' or 'remix')."""
    marks, base = set(), title or ""

    def scan(text):
        low = ORIGINAL_MIX.sub(" original ", text).lower()
        found = {k for k, rx in VERSION.items() if re.search(rx, low)}
        marks.update(found)
        return bool(found) or bool(re.search(HARMLESS, low))

    base = BRACKET.sub(lambda m: " " if scan(m.group(1)) else m.group(0), base)
    while " - " in base:
        head, tail = base.rsplit(" - ", 1)
        if not head.strip() or not scan(tail):
            break
        base = head
    base = FEAT.sub("", base)
    return norm(base) or norm(title), marks


def _split_artists(s):
    return [p for p in re.split(r"\s*(?:,|;|/|&| x | feat\.? | ft\.? | featuring | with | and )\s*", s or "", flags=re.I) if p]


def artist_score(wanted, track):
    have = {norm_artist(a) for f in ("artist", "track_artist") if track.get(f)
            for a in [track[f], *_split_artists(track[f])]}
    have.discard("")
    best = 0.0
    for w in {norm_artist(a) for a in wanted}:
        for h in have:
            best = max(best, 1.0 if w == h else SequenceMatcher(None, w, h).ratio())
    return best


class Library:
    def __init__(self, tracks):
        self.by_title, self.by_artist, self.by_key = defaultdict(list), defaultdict(list), {}
        for t in tracks:
            base, marks = split_title(t["title"])
            t = {**t, "_base": base, "_marks": marks}
            self.by_title[base].append(t)
            self.by_artist[norm_artist(t["artist"])].append(t)
            self.by_key[t["rating_key"]] = t

    def score(self, want, base, marks, t):
        a = artist_score(want["artists"], t)
        if a < 0.82:
            return 0
        s = 100 * a
        if marks != t["_marks"]:
            s -= 40
        if base != t["_base"]:
            s -= 8
        if want.get("secs") and t.get("secs"):
            d = abs(want["secs"] - t["secs"])
            s += 10 if d <= 3 else 5 if d <= 10 else 0 if d <= 30 else -25
        if want.get("album") and split_title(want["album"])[0] == split_title(t["album"])[0]:
            s += 8
        return s

    def find(self, want):
        """want: title, artists, album, secs. Returns a track, or None when nothing is close enough."""
        base, marks = split_title(want["title"])
        pool = self.by_title.get(base)
        if not pool:  # small spelling differences, only within the same artist
            pool = [t for a in want["artists"] for t in self.by_artist.get(norm_artist(a), [])
                    if len(base) > 4 and SequenceMatcher(None, base, t["_base"]).ratio() >= 0.9]
        best = max(((self.score(want, base, marks, t), -t["rating_key"], t) for t in pool or []),
                   key=lambda x: x[:2], default=None)
        return best[2] if best and best[0] >= 80 else None
