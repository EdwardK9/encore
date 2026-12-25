import {h, art, dur, hours, day, plural, toast} from "./util.js";
import {peak, hr, DAYS} from "./wrapped.js";

const five = (items, val, tall) => h("ol", {}, items.slice(0, 5).map((x, i) => h("li", {},
  h("b", {class: "num"}, i + 1), art(x.image, x.name, tall), h("span", {}, x.name), h("span", {class: "num soft"}, val(x)))));

function slides(w, title) {
  const s = [], add = (look, ...kids) => s.push({look, build: () => h("div", {class: "slide"}, kids.map(k => typeof k === "function" ? k() : k))});
  const total = w.watch_secs + w.listen_secs, show = w.top_shows[0], film = w.top_films[0], artist = w.top_artists[0], song = w.top_songs[0];
  add("night", h("h1", {}, `${title}, here's what you played.`), h("p", {class: "soft"}, "Tap to move on."));
  add("sun", h("div", {class: "big num"}, Math.round(total / 3600).toLocaleString("en-GB")),
    h("h1", {}, "hours, all told"), h("p", {}, `That's ${plural(Math.round(total / 8640) / 10, "full day")} of films, shows and music.`));
  if (w.watch_secs) add("watch", h("div", {class: "big num"}, Math.round(w.watch_secs / 3600).toLocaleString("en-GB")), h("h1", {}, "hours watching"),
    h("p", {}, `${plural(w.films, "film")} and ${plural(w.episodes, "episode")}.`));
  if (show) add("watch", () => h("div", {class: "hero"}, art(show.image, show.name, true)), h("h1", {}, show.name),
    h("p", {}, `Your top show. ${plural(show.plays, "episode")}, ${dur(show.secs)}.`));
  if (w.top_shows.length > 2) add("watch", h("h1", {}, "Top shows"), () => five(w.top_shows, x => dur(x.secs), true));
  if (film) add("watch", h("h1", {}, film.plays > 1 ? `You watched ${film.name} ${film.plays === 2 ? "twice" : film.plays + " times"}` : "Films you finished"),
    () => five(w.top_films, x => x.plays > 1 ? `${x.plays} times` : dur(x.secs), true));
  if (w.binge) add("sun", h("div", {class: "big num"}, w.binge.episodes), h("h1", {}, "episodes in one day"),
    h("p", {}, `${w.binge.show}, ${day(w.binge.day)}.`));
  if (w.listen_secs) add("listen", h("div", {class: "big num"}, Math.round(w.listen_secs / 60).toLocaleString("en-GB")), h("h1", {}, "minutes listening"),
    h("p", {}, `${plural(w.songs, "different song")} by ${plural(w.artists, "artist")}.`));
  if (artist) add("listen", () => h("div", {class: "hero"}, art(artist.image, artist.name)), h("h1", {}, artist.name),
    h("p", {}, `Your top artist. ${plural(artist.plays, "play")}, ${dur(artist.secs)}.`));
  if (w.top_artists.length > 2) add("listen", h("h1", {}, "Top artists"), () => five(w.top_artists, x => plural(x.plays, "play")));
  if (song) add("listen", h("h1", {}, "Top songs"), () => five(w.top_songs, x => plural(x.plays, "play")));
  const p = peak(w.hours), d = peak(w.weekdays);
  if (p != null) add("night", h("h1", {}, `${DAYS[d]}s around ${hr(p)} were your time`),
    h("p", {}, w.busiest ? `Your biggest day was ${day(w.busiest.day)}, with ${dur(w.busiest.watch + w.busiest.listen)}.` : ""),
    w.streak.days > 2 && h("p", {}, `You also had something playing ${w.streak.days} days in a row.`));
  add("night", () => card(w, title), () => h("div", {class: "row act"},
    h("button", {class: "btn sun", onclick: e => save(e.target.closest(".slide").querySelector("canvas"), title)}, "Save picture")));
  return s;
}

export function openStory(w, title) {
  const list = slides(w, title), box = h("div", {tabindex: "-1", class: "story", role: "dialog", "aria-modal": "true", "aria-label": "Your Wrapped"});
  const before = document.activeElement;
  let at = 0;
  const close = () => { box.remove(); removeEventListener("keydown", keys); document.body.style.overflow = ""; before?.focus?.(); };
  const move = n => { if (at + n >= list.length) return; at = Math.max(0, at + n); draw(); };
  const keys = e => {
    if (e.key === "Escape") close();
    else if (e.key === "ArrowRight") move(1);
    else if (e.key === "ArrowLeft") move(-1);
    else if (e.key === "Tab") {  // keep the keyboard inside the story
      const b = [...box.querySelectorAll("button")], i = b.indexOf(document.activeElement);
      e.preventDefault(); b[(i + (e.shiftKey ? -1 : 1) + b.length) % b.length].focus();
    }
  };
  function draw() {
    box.className = "story " + list[at].look;
    box.replaceChildren(h("div", {class: "ticks", "aria-hidden": "true"}, list.map((_, i) => h("i", {class: i <= at ? "on" : ""}))),
      h("div", {class: "top"}, h("b", {}, "Encore"), h("button", {onclick: close}, "Close")), list[at].build(),
      h("div", {class: "tap"}, h("button", {"aria-label": "Back", onclick: () => move(-1)}),
        h("button", {"aria-label": "Next", disabled: at === list.length - 1, onclick: () => move(1)})));
    box.focus({preventScroll: true});
  }
  addEventListener("keydown", keys);
  document.body.style.overflow = "hidden";
  document.body.append(box);
  draw();
  return close;
}

function card(w, title) {
  const W = 1080, H = 1350, c = h("canvas", {width: W, height: H, role: "img", "aria-label": "A summary picture you can save"}), x = c.getContext("2d");
  const font = (size, weight = 700) => x.font = `${weight} ${size}px Bricolage, system-ui, sans-serif`;
  const fit = (t, max) => { t = String(t || ""); if (x.measureText(t).width <= max) return t;
    while (t.length > 1 && x.measureText(t + "…").width > max) t = t.slice(0, -1); return t.trimEnd() + "…"; };
  x.fillStyle = "#22264F"; x.fillRect(0, 0, W, H);
  x.fillStyle = "#fff"; font(64, 750); x.fillText(fit(title.replace(/^In (the )?/, m => m === "In " ? "" : "The ").replace(/^./, m => m.toUpperCase()), W - 330), 70, 128);
  font(40, 800); x.textAlign = "right"; x.fillText("Encore", W - 70, 124); x.textAlign = "left";
  // the waveform, squeezed into as many bars as fit
  const n = Math.min(188, w.days.length), bars = Array.from({length: n}, () => [0, 0]);
  w.days.forEach((d, i) => { const b = bars[Math.floor(i * n / w.days.length)]; b[0] += d[1]; b[1] += d[2]; });
  const max = Math.max(...bars.flat(), 1), bw = (W - 140) / n;
  bars.forEach((b, i) => {
    const a = Math.sqrt(b[0] / max) * 130, l = Math.sqrt(b[1] / max) * 130;
    x.fillStyle = "#6C84FF"; x.fillRect(70 + i * bw, 328 - a, Math.max(1, bw * .8), a);
    x.fillStyle = "#E8558F"; x.fillRect(70 + i * bw, 332, Math.max(1, bw * .8), l);
  });
  const col = (left, colour, big, unit, heads) => {
    x.fillStyle = colour; font(120, 800); x.fillText(big, left, 610);
    x.fillStyle = "#fff"; font(36, 600); x.fillText(unit, left, 662);
    let y = 750;
    heads.filter(q => q[1].length).forEach(([name, items]) => {
      x.fillStyle = "#B0B4DA"; font(30, 550); x.fillText(name, left, y); y += 48;
      x.fillStyle = "#fff"; font(36, 650);
      items.slice(0, 5).forEach(it => { x.fillText(fit(it.name, 440), left, y); y += 46; });
      y += 34;
    });
  };
  const n0 = s => Math.round(s / 3600).toLocaleString("en-GB");
  const cols = [];
  if (w.watch_secs) cols.push(["#8B9EFF", n0(w.watch_secs), "hours watching", [["Shows", w.top_shows], ["Films", w.top_films]]]);
  if (w.listen_secs) cols.push(["#FF86B2", n0(w.listen_secs), "hours listening", [["Artists", w.top_artists], ["Songs", w.top_songs]]]);
  cols.forEach((k, i) => col(i ? 560 : 70, ...k));
  return c;
}

async function save(canvas, title) {
  const blob = await new Promise(r => canvas.toBlob(r, "image/png"));
  const file = new File([blob], `Encore ${title.replace(/[^\w ]/g, "")}.png`, {type: "image/png"});
  if (navigator.canShare?.({files: [file]})) {
    try { return await navigator.share({files: [file]}); } catch (e) { if (e.name === "AbortError") return; }
  }
  const a = h("a", {href: URL.createObjectURL(blob), download: file.name});
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  toast("Picture saved.");
}
