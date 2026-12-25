import {h, api, art, dur, hours, day, plural, showTip, hideTip, press, onLeave} from "./util.js";
import {openStory} from "./story.js";

const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

function periods(status) {
  const now = new Date(), y = now.getFullYear(), c = status.coverage;
  const first = Math.min(...[c.video.t, c.music.t, c.trakt.t].filter(Boolean), now / 1000);
  const from = new Date(first * 1000), out = [];
  for (let i = y; i >= Math.max(from.getFullYear(), y - 25); i--)
    out.push({id: String(i), label: String(i), start: `${i}-01-01`, end: `${i}-12-31`, title: `In ${i}`});
  const month = new Date(y, now.getMonth(), 1), prev = new Date(y, now.getMonth() - 1, 1);
  const name = d => d.toLocaleDateString("en-GB", {month: "long", year: "numeric"});
  return [...out,
    {id: "month", label: "This month", start: iso(month), end: iso(new Date(y, now.getMonth() + 1, 0)), title: `In ${name(month)}`},
    {id: "prev", label: "Last month", start: iso(prev), end: iso(new Date(y, now.getMonth(), 0)), title: `In ${name(prev)}`},
    {id: "30", label: "Last 30 days", start: iso(new Date(y, now.getMonth(), now.getDate() - 29)), end: iso(now), title: "In the last 30 days"},
    {id: "all", label: "All time", start: iso(from), end: iso(now), title: `Since ${name(from)}`},
    {id: "custom", label: "Choose dates"}];
}

export async function wrappedPage(status) {
  const list = periods(status);
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("period") || "{}"); } catch { /* storage is optional */ }
  const out = h("div");
  const pick = h("select", {"aria-label": "Time period"}, list.map(p => h("option", {value: p.id}, p.label)));
  pick.value = list.some(p => p.id === saved.id) ? saved.id : list[0].id;
  const a = h("input", {type: "date", "aria-label": "From", value: saved.start || list[0].start});
  const b = h("input", {type: "date", "aria-label": "To", value: saved.end || iso(new Date())});
  const custom = h("span", {class: "row"}, a, "to", b);

  let turn = 0;
  async function draw() {
    custom.hidden = pick.value !== "custom";
    custom.style.display = custom.hidden ? "none" : "";
    let p = list.find(x => x.id === pick.value);
    if (p.id === "custom") {
      if (!a.value || !b.value) return;
      const o = {day: "numeric", month: "long", year: "numeric"};
      p = {...p, start: a.value, end: b.value, title: `From ${day(a.value, o)} to ${day(b.value, o)}`};
    }
    try { localStorage.setItem("period", JSON.stringify({id: p.id, start: a.value, end: b.value})); } catch { /* fine */ }
    const mine = ++turn;
    let view;
    try { view = render(await api(`wrapped?start=${p.start}&end=${p.end}`), p.title, status); }
    catch (e) { view = h("p", {class: "note bad"}, e.message); }
    if (mine === turn) out.replaceChildren(view);
  }
  [pick, a, b].forEach(el => el.addEventListener("change", draw));
  await draw();
  return h("div", {}, h("div", {class: "row period"}, pick, custom), out);
}

function render(w, title, status) {
  if (!w.watch_secs && !w.listen_secs) return empty(w, status);
  const both = w.watch_secs && w.listen_secs;
  const change = (k, word) => {
    const before = w.previous?.[k + "_secs"], now = w[k + "_secs"];
    if (!before) return null;
    const pc = Math.round((now / before - 1) * 100);
    return pc ? `${Math.abs(pc)}% ${pc > 0 ? "more" : "less"} ${word}` : `the same amount of ${word}`;
  };
  const changes = [change("watch", "watching"), change("listen", "listening")].filter(Boolean);
  return h("div", {},
    h("h1", {class: "head"}, title, " you spent ",
      w.watch_secs > 0 && h("em", {class: "w"}, hours(w.watch_secs), " watching"), both ? " and " : "",
      w.listen_secs > 0 && h("em", {class: "l"}, hours(w.listen_secs), " listening"), "."),
    h("p", {class: "lead soft"}, summary(w), changes.length ? ` That's ${changes.join(" and ")} than the period before.` : ""),
    h("button", {class: "btn sun", onclick: () => onLeave(openStory(w, title))}, "Play it as a story"),
    wave(w),
    h("div", {class: "two"},
      ranked("Shows", w.top_shows, x => dur(x.secs), true), ranked("Artists", w.top_artists, x => plural(x.plays, "play")),
      ranked("Films", w.top_films, x => x.plays > 1 ? `${x.plays} times` : dur(x.secs), true),
      ranked("Songs", w.top_songs, x => plural(x.plays, "play")),
      ranked("Albums", w.top_albums, x => plural(x.plays, "play")), genres(w)),
    h("div", {class: "two"}, clock(w), week(w)),
    facts(w),
    w.bulk_ignored > 0 && h("p", {class: "small soft"},
      `${plural(w.bulk_ignored, "item was", "items were")} marked as watched in bulk, so they aren't counted here.`));
}

export function summary(w) {
  const bits = [w.films && plural(w.films, "film"), w.episodes && `${plural(w.episodes, "episode")} of ${plural(w.shows, "show")}`,
    w.song_plays && `${plural(w.song_plays, "song play")} from ${plural(w.artists, "artist")}`].filter(Boolean);
  return bits.length ? (bits.length > 1 ? bits.slice(0, -1).join(", ") + " and " + bits.at(-1) : bits[0]) + "." : "";
}

function empty(w, status) {
  const c = status.connected, any = c.plex || c.trakt || c.spotify;
  return h("div", {class: "narrow"},
    h("h1", {}, any ? "Nothing played in these dates" : "Your Wrapped starts here"),
    h("p", {class: "lead soft"}, any
      ? "Pick a different period, or wait a few minutes if you've only just connected something."
      : "Connect Plex, Trakt and Spotify and Encore will fill this in, including what you've already watched."),
    !any && h("a", {class: "btn sun", href: "#setup"}, "Set up Encore"));
}

/* The period as one mirrored waveform: watching above the line, listening below, on the same scale. */
function buckets(days) {
  const size = days.length > 2200 ? "month" : days.length > 400 ? "week" : "day";
  if (size === "day") return {size, data: days.map(d => ({from: d[0], w: d[1], l: d[2]}))};
  const map = new Map();
  days.forEach((d, i) => {
    const k = size === "month" ? d[0].slice(0, 7) : Math.floor(i / 7);
    const b = map.get(k) || {from: d[0], w: 0, l: 0};
    b.w += d[1]; b.l += d[2]; map.set(k, b);
  });
  return {size, data: [...map.values()]};
}

function wave(w) {
  const {size, data} = buckets(w.days), H = 300, mid = H / 2, n = data.length || 1;
  const max = Math.max(...data.map(d => Math.max(d.w, d.l)), 1);
  const y = v => Math.sqrt(v / max) * (mid - 6);  // square root keeps quiet days visible next to a binge
  const gap = n > 150 ? .15 : .22;
  const svg = h("svg", {viewBox: `0 0 ${n} ${H}`, preserveAspectRatio: "none", role: "img", style: "height:clamp(180px,34vw,300px)",
    "aria-label": `Time watching and listening for each ${size}. The table below has the figures.`},
    data.map((d, i) => [
      d.w > 0 && h("rect", {x: i + gap / 2, y: mid - 1 - y(d.w), width: 1 - gap, height: y(d.w), fill: "var(--watch)"}),
      d.l > 0 && h("rect", {x: i + gap / 2, y: mid + 1, width: 1 - gap, height: y(d.l), fill: "var(--listen)"})]));
  const cursor = h("rect", {y: 0, width: 1, height: H, fill: "var(--ink)", opacity: 0});
  svg.append(cursor);
  const name = d => (size === "week" ? "Week of " : "") + day(d.from, size === "month"
    ? {month: "long", year: "numeric"} : {weekday: size === "day" ? "short" : undefined, day: "numeric", month: "long", year: "numeric"});
  svg.addEventListener("pointermove", e => {
    const r = svg.getBoundingClientRect(), i = Math.max(0, Math.min(n - 1, Math.floor((e.clientX - r.left) / r.width * n)));
    cursor.setAttribute("x", i); cursor.setAttribute("opacity", .12);
    showTip(e, [name(data[i]), `Watching: ${dur(data[i].w)}`, `Listening: ${dur(data[i].l)}`]);
  });
  svg.addEventListener("pointerleave", () => { cursor.setAttribute("opacity", 0); hideTip(); });
  const short = {day: "numeric", month: "short", year: "numeric"};
  return h("section", {},
    h("div", {class: "wave"}, svg),
    h("div", {class: "axis"}, h("span", {}, day(w.days[0]?.[0] || w.start, short)), h("span", {}, day(w.days.at(-1)?.[0] || w.end, short))),
    h("div", {class: "key"}, h("span", {}, h("i"), "Watching, above the line"), h("span", {class: "kl"}, h("i"), "Listening, below")),
    h("details", {}, h("summary", {}, "Show as a table"), h("div", {class: "scroll"}, h("table", {class: "num"},
      h("thead", {}, h("tr", {}, ["When", "Watching", "Listening"].map(t => h("th", {}, t)))),
      h("tbody", {}, data.filter(d => d.w || d.l).map(d => h("tr", {}, h("td", {}, name(d)), h("td", {}, dur(d.w)), h("td", {}, dur(d.l)))))))));
}

function ranked(title, items, val, tall) {
  if (!items.length) return null;
  return h("section", {}, h("h2", {}, title), h("ol", {class: "list"}, items.map((x, i) => h("li", {},
    h("span", {class: "rank num"}, i + 1), art(x.image, x.name, tall),
    h("span", {class: "name"}, x.name || "Unknown", x.sub && h("div", {class: "small soft"}, x.sub)),
    h("span", {class: "val num"}, val(x))))));
}

function genres(w) {
  if (!w.genres.length) return null;
  const max = w.genres[0].secs || 1;
  return h("section", {}, h("h2", {}, "What you watched"), h("ul", {class: "bars"}, w.genres.map(g => h("li", {},
    h("span", {}, g.name), h("i", {style: `width:${g.secs / max * 100}%`}), h("span", {class: "val num"}, dur(g.secs))))),
    h("p", {class: "small soft"}, "Most titles have more than one genre, so these overlap."));
}

const hr = i => new Date(2020, 0, 1, i).toLocaleTimeString("en-GB", {hour: "numeric", hour12: true}).replace(" ", "");
function mirrored(title, rows, label, ticks) {
  const n = rows.length, H = 160, mid = H / 2, max = Math.max(...rows.flat(), 1), y = v => v / max * (mid - 4);
  const svg = h("svg", {viewBox: `0 0 ${n} ${H}`, preserveAspectRatio: "none", style: "height:160px", role: "img",
    "aria-label": title + ". " + rows.map((r, i) => `${label(i)}: ${dur(r[0])} watching, ${dur(r[1])} listening`).join("; ")},
    rows.map((r, i) => [h("rect", {x: i + .1, width: .8, y: mid - 1 - y(r[0]), height: y(r[0]), fill: "var(--watch)"}),
      h("rect", {x: i + .1, width: .8, y: mid + 1, height: y(r[1]), fill: "var(--listen)"})]),
    rows.map((r, i) => h("rect", {x: i, width: 1, y: 0, height: H, fill: "transparent",
      onpointermove: e => showTip(e, [label(i), `Watching: ${dur(r[0])}`, `Listening: ${dur(r[1])}`]), onpointerleave: hideTip})));
  return h("section", {class: "clock"}, h("h2", {}, title), h("div", {style: "margin-top:1rem"}, svg),
    h("div", {class: "axis", style: ticks.length === n ? `display:grid;grid-template-columns:repeat(${n},1fr);text-align:center` : ""},
      ticks.map(t => h("span", {}, t))));
}
const clock = w => mirrored("Time of day", w.hours, i => `${hr(i)} to ${hr((i + 1) % 24)}`, ["12am", "6am", "12pm", "6pm", "12am"]);
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const week = w => mirrored("Day of the week", w.weekdays, i => DAYS[i], DAYS.map(d => d.slice(0, 3)));

export function peak(rows, i) {
  const v = rows.map(r => i == null ? r[0] + r[1] : r[i]), m = Math.max(...v);
  return m > 0 ? v.indexOf(m) : null;
}
export {hr, DAYS};

function facts(w) {
  const f = [
    w.busiest && ["Biggest day", `${day(w.busiest.day)}, ${dur(w.busiest.watch + w.busiest.listen)}`],
    w.binge && ["Longest binge", `${plural(w.binge.episodes, "episode")} of ${w.binge.show} on ${day(w.binge.day)}`],
    w.streak.days > 1 && ["Longest run without a day off", `${plural(w.streak.days, "day")}, from ${day(w.streak.from)}`],
    ["Days with something playing", `${w.active_days} of ${w.span_days}`],
    w.new_artists?.count && ["Artists you hadn't played before", w.new_artists.count.toLocaleString("en-GB")],
    w.first_watch && ["First thing you watched", w.first_watch.name + (w.first_watch.sub ? `, ${w.first_watch.sub}` : "")],
    w.first_song && ["First song", `${w.first_song.name} by ${w.first_song.sub}`],
    w.sources.spotify && w.sources.plexamp && ["Spotify against Plexamp", `${dur(w.sources.spotify)} and ${dur(w.sources.plexamp)}`],
    w.sources.trakt && ["Watched away from Plex", `${dur(w.sources.trakt)}, from Trakt`],
  ].filter(Boolean);
  return h("dl", {class: "facts"}, f.map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v))));
}
