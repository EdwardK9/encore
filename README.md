# Encore

A small self-hosted app that ties Plex, Trakt and Spotify together.

- **Plex to Trakt.** Sends the films and episodes you watch in Plex to Trakt, every 15 minutes, without creating duplicates.
- **Spotify to Plexamp.** Rebuilds your Spotify playlists in Plex, using songs already in your library, and keeps them up to date. Songs you don't have are listed so you can find them.
- **Wrapped, whenever you like.** Keeps every play from Plex, Plexamp, Spotify and Trakt, and turns any period into a Wrapped, with a story to tap through and a picture to save.

## Install with Portainer

1. Go to **Stacks**, **Add stack**, and choose **Repository**.
2. Name it `encore`. Repository URL: `https://github.com/EdwardK9/encore`. Reference: `refs/heads/main`. Compose path: `docker-compose.yml`. Newer versions of Portainer ask for a **Source** instead of a URL: press **Create new source** and enter the URL there.
3. If the repository is private, turn on **Authentication** and use a GitHub token that can read it.
4. Press **Deploy the stack**, then open `http://<your server>:8477` and go to **Setup**.

Everything is stored in `/mnt/user/appdata/encore`. To update, open the stack and press **Pull and redeploy**.

Without Portainer: `docker compose up -d --build`.

## Connecting things

**Plex.** Enter your server's address and press **Sign in with Plex**.

**Tautulli** (optional, recommended). Encore works from Plex alone, but Plex only records that something was finished. Tautulli records how long you really spent, including things you didn't finish. The API key is in Tautulli under Settings, Web Interface.

**Trakt.** Create an app at <https://trakt.tv/oauth/applications/new> with the redirect address `urn:ietf:wg:oauth:2.0:oob`, then put its client ID and secret into Setup. Nothing is sent until you open the Trakt page, review the list and choose to send it.

**Spotify.** Needs Premium, because Spotify requires it for personal apps. Create an app at <https://developer.spotify.com/dashboard> with the redirect address `http://127.0.0.1:8477/spotify/callback`. After you press Agree, the browser lands on a page that won't load. Copy that page's address back into Encore. This is because Spotify only accepts HTTPS or the computer's own address. If Encore has an HTTPS address, set `ENCORE_SPOTIFY_REDIRECT=https://your.address/spotify/callback`, use the same address in the Spotify app, and the copying step goes away.

## Filling in the past

| Source | What you get |
| --- | --- |
| Plex | Everything still in the server's watch history |
| Tautulli | Everything since you installed it |
| Trakt | Your whole history, including things watched away from Plex |
| Spotify | The last 50 songs, then everything from now on. For older listening, request your *extended streaming history* at <https://www.spotify.com/account/privacy/> and add the zip in Setup |

## Good to know

- **Playlists only include songs you own in Plex.** Encore doesn't download music. It never changes a playlist it didn't create, and it won't empty one because Spotify returned nothing.
- **Spotify's own playlists** (Discover Weekly and similar) may not be available to apps. Encore says so if that happens.
- **Duplicates.** A play is skipped if Trakt has the same title within 12 hours. When you first turn syncing on, older plays of anything Trakt already has can be skipped whatever the date.
- **Bulk "mark as watched"** entries are left out of the Wrapped. More than three in the same minute counts as bulk.
- **Turn off other Plex to Trakt syncing** once this one works. The duplicate check copes with both, but one is simpler.
- **Outside your network.** Set `APP_PASSWORD` in the compose file first. Encore has no password by default.
- **Backups.** Copy `encore.db`. It contains your sign-in tokens, so keep it private.

## Options

| Variable | Use |
| --- | --- |
| `TZ` | Time zone for days and hours. Default `Europe/London` |
| `APP_PASSWORD` | Asks for a password. Any username works |
| `ENCORE_SPOTIFY_REDIRECT` | HTTPS callback address, described above |

## Working on it

```
pip install -r requirements.txt pytest pillow
python -m pytest
python tests/demo.py          # a year of made-up plays at http://127.0.0.1:8477
```

| File | Job |
| --- | --- |
| `encore/clients.py` | Talking to each service |
| `encore/sync.py` | Importing plays, Trakt, playlists, the schedule |
| `encore/matching.py` | Finding a Spotify song in Plex |
| `encore/stats.py` | The numbers behind the Wrapped |
| `encore/web.py`, `encore/static/` | The interface |

The typeface is Bricolage Grotesque, under the SIL Open Font License (`encore/static/bricolage-LICENSE.txt`).
