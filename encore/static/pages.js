import {h, api, art, ago, when, plural, press, toast, reload, every} from "./util.js";

const errors = (s, ...names) => names.filter(n => s.errors[n]).map(n => h("p", {class: "note bad"}, s.errors[n]));
const list = items => h("ul", {class: "items"}, items.map(p => h("li", {},
  h("span", {}, h("b", {}, p.title), " ", h("span", {class: "soft"}, p.sub), p.note && h("div", {class: "small soft"}, p.note)),
  h("span", {class: "when"}, when(p.ts)))));

async function runJob(name, body = {}) {
  await api("run/" + name, body);
  toast("Started.");
  every(1500, async () => { if ((await api("status")).running) return; reload(); return false; });
}

/* ---------- Trakt */
export async function traktPage(s) {
  if (!s.connected.trakt || !s.connected.plex) return h("div", {class: "narrow"},
    h("h1", {}, "Send what you watch to Trakt"),
    h("p", {class: "lead soft"}, `Connect ${[!s.connected.plex && "Plex", !s.connected.trakt && "Trakt"].filter(Boolean).join(" and ")} first.`),
    h("a", {class: "btn sun", href: "#setup"}, "Open setup"));
  return s.trakt_mode === "on" ? traktOn(s) : traktReview(s);
}

async function traktOn(s) {
  const c = s.trakt_counts, box = h("div");
  const names = {sent: "Sent by Encore", have: "Already there", unmatched: "Couldn't match"};
  const show = async k => box.replaceChildren(...((await api("trakt/log?state=" + k)).length
    ? [list(await api("trakt/log?state=" + k))] : [h("p", {class: "soft lead"}, "Nothing here.")]));
  const sel = h("select", {"aria-label": "Show", onchange: e => show(e.target.value).catch(x => toast(x.message))},
    Object.entries(names).map(([k, v]) => h("option", {value: k}, `${v} (${c[k] || 0})`)));
  await show("sent");
  return h("div", {class: "narrow"}, h("h1", {}, "Plex is syncing to Trakt"),
    h("p", {class: "lead soft"}, `Checked ${ago(s.last.trakt)}. Encore looks for new plays every 15 minutes.`),
    errors(s, "plays", "trakt"),
    h("div", {class: "row"}, h("button", {class: "btn", onclick: press(async () => { await runJob("trakt"); })}, "Sync now"),
      h("button", {class: "btn plain", onclick: press(async () => { await api("trakt/mode", {mode: "off"}); reload(); })}, "Turn off")),
    h("div", {style: "margin-top:2rem"}, sel), box);
}

async function traktReview() {
  const out = h("div"), known = h("input", {type: "checkbox", checked: true, style: "width:20px;height:20px;flex:none"});
  const check = h("button", {class: "btn sun", onclick: press(async () => { await api("trakt/preview", {skip_known: known.checked}); watch(); })}, "Check my history");
  function paint(p) {
    check.disabled = p.state === "working";
    if (p.state === "working") out.replaceChildren(h("p", {class: "note"}, "Comparing Plex with Trakt. The first time can take several minutes, and you can leave this page."));
    else if (p.state === "failed") out.replaceChildren(h("p", {class: "note bad"}, p.error));
    else if (p.state === "ready") out.replaceChildren(h("div", {},
      h("h2", {style: "margin-top:2rem"}, p.total ? `${plural(p.total, "play")} ready to send` : "Trakt is already up to date"),
      h("div", {class: "row", style: "margin:1rem 0"},
        h("button", {class: "btn", onclick: press(async () => { await api("trakt/mode", {mode: "all"}); await api("run/trakt", {}).catch(() => {}); reload(); })},
          p.total ? "Send these and keep syncing" : "Keep it in sync"),
        p.total > 0 && h("button", {class: "btn plain", onclick: press(async () => { await api("trakt/mode", {mode: "new"}); reload(); })}, "Only sync from now on")),
      p.total > p.items.length && h("p", {class: "small soft"}, `Showing the latest ${p.items.length}.`), list(p.items)));
  }
  function watch() { every(1500, async () => { const p = await api("trakt/preview"); paint(p); return p.state === "working"; }); paint({state: "working"}); }
  const now = await api("trakt/preview");
  if (now.state === "working") watch(); else paint(now);
  return h("div", {class: "narrow"}, h("h1", {}, "See what's missing from Trakt"),
    h("p", {class: "lead soft"}, "Encore compares your Plex history with Trakt and shows you the difference. Nothing is sent until you say so."),
    h("label", {class: "row", style: "margin:1rem 0;flex-wrap:nowrap;align-items:flex-start"}, known,
      h("span", {}, "Skip old plays of anything Trakt already has as watched, even on a different date")), check, out);
}

/* ---------- Playlists */
export async function playlistsPage(s) {
  if (!s.connected.spotify || !s.connected.plex) return h("div", {class: "narrow"},
    h("h1", {}, "Your Spotify playlists in Plexamp"),
    h("p", {class: "lead soft"}, `Connect ${[!s.connected.plex && "Plex", !s.connected.spotify && "Spotify"].filter(Boolean).join(" and ")} first.`),
    h("a", {class: "btn sun", href: "#setup"}, "Open setup"));
  let lists = await api("playlists");
  if (!lists.length) lists = await api("playlists/refresh", {});
  const on = lists.filter(p => p.enabled), missing = on.some(p => p.missing.length);
  return h("div", {class: "narrow"}, h("h1", {}, "Your Spotify playlists in Plexamp"),
    h("p", {class: "lead soft"}, "Switch on the ones you want. Encore builds them from songs already in your Plex library and updates them every six hours."),
    errors(s, "playlists"),
    h("div", {class: "row"},
      h("button", {class: "btn sun", disabled: !on.length || !!s.running, onclick: press(() => runJob("playlists"))}, "Sync now"),
      h("button", {class: "btn plain", onclick: press(async () => { await api("playlists/refresh", {}); reload(); })}, "Refresh list"),
      missing && h("a", {class: "btn plain", href: "/api/playlists/missing.csv"}, "Download missing songs")),
    h("div", {style: "margin-top:1.4rem"}, lists.map(playlist)));
}

function playlist(p) {
  const sw = h("input", {type: "checkbox", class: "switch", checked: !!p.enabled, "aria-label": `Sync ${p.name}`, onchange: async e => {
    try { await api("playlists/toggle", {id: p.spotify_id, on: e.target.checked}); toast(e.target.checked ? `${p.name} will sync.` : `${p.name} won't update any more. The Plex copy stays.`); }
    catch (x) { e.target.checked = !e.target.checked; toast(x.message); }
  }});
  const state = p.last_sync && p.enabled ? `${p.matched} of ${plural(p.total || 0, "song")} in Plex, updated ${ago(p.last_sync)}`
    : p.total != null ? plural(p.total, "song") : "";
  return h("div", {class: "pl"}, art(p.image, p.name), h("div", {}, h("h3", {}, p.name), h("div", {class: "small soft"}, state),
    p.error && h("div", {class: "small", style: "color:var(--bad)"}, p.error)), sw,
    !!p.enabled && p.missing.length > 0 && h("details", {}, h("summary", {}, `${plural(p.missing.length, "song")} not found in Plex`),
      h("ul", {class: "items"}, p.missing.map(m => h("li", {}, h("span", {}, m.title, " ", h("span", {class: "soft"}, m.artist)),
        h("button", {class: "link", onclick: () => finder(m)}, "Find it"))))));
}

function finder(m) {
  const hits = h("div"), q = h("input", {type: "search", value: `${m.artist.split(",")[0]} ${m.title.split(" - ")[0]}`, style: "width:100%", "aria-label": "Search your Plex music"});
  let t, turn = 0;
  const look = async () => {
    const mine = ++turn, r = await api("music/search?q=" + encodeURIComponent(q.value)).catch(e => (toast(e.message), []));
    if (mine !== turn) return;
    hits.replaceChildren(r.length ? h("ul", {class: "items"}, r.map(x => h("li", {}, h("span", {}, x.title, " ", h("span", {class: "small soft"}, `${x.artist}, ${x.album}`)),
      h("button", {class: "link", onclick: press(async () => {
        await api("music/match", {uri: m.uri, rating_key: x.rating_key, label: `${x.artist} ${x.title}`});
        box.close(); toast("Matched. It joins the playlist on the next sync.");
      })}, "Use this")))) : h("p", {class: "soft"}, "No songs match. Try fewer words."));
  };
  q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(look, 250); });
  const box = h("dialog", {onclose: () => box.remove()}, h("h2", {}, m.title), h("p", {class: "soft", style: "margin:.3rem 0 1rem"}, m.artist), q, hits,
    h("button", {class: "btn plain", style: "margin-top:1rem", onclick: () => box.close()}, "Close"));
  document.body.append(box);
  box.showModal();
  look();
}

/* ---------- Setup */
export async function setupPage(s) {
  return h("div", {}, h("h1", {class: "narrow", style: "margin-bottom:2rem"}, "Setup"), errors(s, "plays", "listening", "trakt", "playlists"),
    plex(s), tautulli(s), trakt(s), spotify(s), history(s));
}

const field = (label, props) => { const i = h("input", {type: "text", autocomplete: "off", spellcheck: false, autocapitalize: "off", ...props});
  return {el: h("label", {class: "field"}, label, i), get value() { return i.value; }}; };
const secret = (label, saved) => field(label, {type: "password", autocomplete: "new-password", placeholder: saved ? "Saved. Leave empty to keep it." : ""});
const out = (url, text) => h("a", {href: url, target: "_blank", rel: "noopener"}, text);
const section = (name, on, ...kids) => h("section", {class: "svc"}, h("header", {}, h("h2", {}, name),
  h("span", {class: "state" + (on ? " on" : "")}, on ? "Connected" : "Not connected")), kids);
const disconnect = (name, id) => h("button", {class: "link", onclick: press(async () => { await api("disconnect/" + id, {}); reload(); })}, `Disconnect ${name}`);
function people(box, list, current, key, label) {
  const sel = h("select", {onchange: async e => { try { await api("settings", {[key]: e.target.value}); toast("Saved."); } catch (x) { toast(x.message); } }},
    list.map(p => h("option", {value: p.id}, p.name)));
  sel.value = String(current || list.find(p => p.admin)?.id || list[0]?.id || "");
  box.replaceChildren(h("label", {class: "field"}, label, sel));
}

function plex(s) {
  const url = field("Server address", {value: s.settings.plex_url || "http://192.168.1.6:32400"}), who = h("div");
  const test = async () => { const r = await api("test/plex", {}); people(who, r.people, s.settings.plex_account || 1, "plex_account", "Which of these is you?"); return r.name; };
  if (s.connected.plex) test().catch(e => who.replaceChildren(h("p", {class: "note bad"}, e.message)));
  return section("Plex", s.connected.plex, h("p", {class: "soft"}, "Your server, watch history and music library."), url.el, who,
    h("div", {class: "row", style: "margin-top:1rem"},
      h("button", {class: "btn" + (s.connected.plex ? " plain" : ""), onclick: press(async () => {
        await api("settings", {plex_url: url.value});
        if (s.connected.plex) { toast(`${await test()} is working.`); return; }
        const tab = open("about:blank", "_blank");
        let r;
        try { r = await api("plex/login", {}); } catch (e) { tab?.close(); throw e; }
        if (tab) { tab.opener = null; tab.location = r.url; } else location.href = r.url;
        toast("Sign in to Plex in the new tab, then come back.");
        every(2500, async () => { if (!(await api("plex/poll", {})).connected) return; toast("Plex is connected."); reload(); return false; });
      })}, s.connected.plex ? "Save and test" : "Sign in with Plex"), s.connected.plex && disconnect("Plex", "plex")));
}

function tautulli(s) {
  const url = field("Address", {value: s.settings.tautulli_url || "http://192.168.1.6:8181"}), key = secret("API key", s.settings.tautulli_key), who = h("div");
  const test = async () => { const r = await api("test/tautulli", {}); people(who, r.people, s.settings.tautulli_user, "tautulli_user", "Which of these is you?"); };
  if (s.connected.tautulli) test().catch(e => who.replaceChildren(h("p", {class: "note bad"}, e.message)));
  return section("Tautulli", s.connected.tautulli,
    h("p", {class: "soft"}, "Optional, but worth it. Tautulli knows how long you really watched, and may remember things Plex has forgotten."),
    h("p", {class: "small soft"}, "The API key is in Tautulli under Settings, Web Interface."), url.el, key.el, who,
    h("div", {class: "row", style: "margin-top:1rem"}, h("button", {class: "btn" + (s.connected.tautulli ? " plain" : ""), onclick: press(async () => {
      await api("settings", {tautulli_url: url.value, tautulli_key: key.value}); await test(); toast("Tautulli is connected."); if (!s.connected.tautulli) reload();
    })}, s.connected.tautulli ? "Save and test" : "Connect"), s.connected.tautulli && disconnect("Tautulli", "tautulli")));
}

function trakt(s) {
  if (s.connected.trakt) return section("Trakt", true, h("p", {class: "soft"}, "Choose what gets sent on the ", h("a", {href: "#trakt"}, "Trakt page"), "."), disconnect("Trakt", "trakt"));
  const id = field("Client ID", {value: s.settings.trakt_client_id || ""}), sec = secret("Client secret", s.settings.trakt_client_secret), step = h("div");
  return section("Trakt", false, h("ol", {},
    h("li", {}, "Make an app at ", out("https://trakt.tv/oauth/applications/new", "trakt.tv/oauth/applications/new"), ". Call it Encore."),
    h("li", {}, "For the redirect address, paste ", h("code", {}, "urn:ietf:wg:oauth:2.0:oob")),
    h("li", {}, "Save it, then copy its client ID and secret into these boxes.")), id.el, sec.el, step,
    h("button", {class: "btn", style: "margin-top:1rem", onclick: press(async () => {
      await api("settings", {trakt_client_id: id.value, trakt_client_secret: sec.value});
      const d = await api("trakt/login", {});
      step.replaceChildren(h("div", {class: "note"}, h("p", {}, "Enter this code at ", out(d.url, d.url.replace("https://", "")), ":"), h("p", {class: "code"}, d.code), h("p", {class: "small soft"}, "This page updates by itself once you've approved it.")));
      every((d.interval + 1) * 1000, async () => { if ((await api("trakt/poll", {})).state !== "connected") return; toast("Trakt is connected."); reload(); return false; });
    })}, "Connect Trakt"));
}

function spotify(s) {
  if (s.connected.spotify) return section("Spotify", true, h("p", {class: "soft"}, "Choose what to copy on the ", h("a", {href: "#playlists"}, "Playlists page"), "."), disconnect("Spotify", "spotify"));
  const id = field("Client ID", {value: s.settings.spotify_client_id || ""}), step = h("div");
  const auto = s.redirect.startsWith("https://");
  return section("Spotify", false, h("p", {class: "soft"}, "Spotify only allows this for accounts with Premium."), h("ol", {},
    h("li", {}, "Create an app at ", out("https://developer.spotify.com/dashboard", "developer.spotify.com/dashboard"), ". Tick Web API."),
    h("li", {}, "For the redirect address, paste ", h("code", {}, s.redirect)),
    h("li", {}, "Copy its client ID here. You don't need the secret.")), id.el, step,
    h("button", {class: "btn", style: "margin-top:1rem", onclick: press(async () => {
      await api("settings", {spotify_client_id: id.value});
      const d = await api("spotify/login", {});
      if (auto) { location.href = d.url; return; }
      const back = field("Address of the page that didn't load", {placeholder: "http://127.0.0.1:8477/spotify/callback?code=…"});
      step.replaceChildren(h("div", {class: "note"}, h("ol", {}, h("li", {}, out(d.url, "Open Spotify"), " and press Agree."),
        h("li", {}, "You'll land on a page that won't load. That's expected."), h("li", {}, "Copy that page's whole address and paste it here.")), back.el,
        h("button", {class: "btn sun", style: "margin-top:.8rem", onclick: press(async () => { await api("spotify/finish", {url: back.value}); toast("Spotify is connected."); reload(); })}, "Finish")));
    })}, "Connect Spotify"));
}

function history(s) {
  const c = s.coverage, line = (name, x) => h("li", {}, h("span", {}, name), h("span", {class: "when"}, x.n ? `${x.n.toLocaleString("en-GB")} since ${when(x.t)}` : "Nothing yet"));
  const files = h("input", {type: "file", multiple: true, accept: ".zip,.json"});
  return h("section", {class: "svc"}, h("h2", {}, "Your history"),
    h("ul", {class: "items"}, line("Films and episodes from Plex", c.video), line("Trakt history", c.trakt), line("Songs in Plexamp", c.plexamp), line("Songs on Spotify", c.spotify)),
    h("h3", {style: "margin-top:1.4rem"}, "Add your older Spotify listening"),
    h("p", {class: "soft"}, "Spotify only tells apps about your last 50 songs, so Encore collects from today onwards. To fill in the past, request your extended streaming history at ",
      out("https://www.spotify.com/account/privacy/", "spotify.com/account/privacy"), ". Spotify emails you a zip, which can take up to 30 days."),
    h("div", {class: "row", style: "margin-top:.8rem"}, files, h("button", {class: "btn", onclick: press(async () => {
      if (!files.files.length) throw new Error("Choose the zip file Spotify sent you.");
      const f = new FormData(); [...files.files].forEach(x => f.append("files", x));
      toast("Reading your history. A large one takes a minute or so.");
      const r = await api("spotify/import", f);
      toast(`Added ${plural(r.added, "listen")}. ${plural(r.found - r.added, "was", "were")} already here.`);
      reload();
    })}, "Add to Encore")));
}
