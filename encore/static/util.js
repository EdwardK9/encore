export const page = document.getElementById("page");
const tip = document.getElementById("tip"), toastBox = document.getElementById("toast");

export function h(tag, props = {}, ...kids) {
  const svg = ["svg", "rect", "g", "line", "path", "text"].includes(tag);
  const el = svg ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && !svg && !["list", "class", "style"].includes(k)) el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids.flat(9).filter(k => k != null && k !== false));
  return el;
}

export async function api(path, body, method) {
  const opt = {method: method || (body !== undefined ? "POST" : "GET"), headers: {"X-Encore": "1"}};
  if (body instanceof FormData) opt.body = body;
  else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers["Content-Type"] = "application/json"; }
  let r;
  try { r = await fetch("/api/" + path, opt); }
  catch { throw new Error("Encore isn't answering. Check that its container is running."); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `Encore answered with an error (${r.status}).`);
  return d;
}

let toastTimer;
export function toast(msg) {
  toastBox.textContent = msg;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastBox.textContent = "", 5000);
}
export const reload = () => dispatchEvent(new Event("encore:reload"));

/* Run an action from a button: block double presses and show what went wrong. */
export function press(fn) {
  return async e => {
    const b = e.currentTarget;
    b.disabled = true;
    try { await fn(e); } catch (err) { toast(err.message); }
    b.disabled = false;
  };
}

let stops = [];
export function every(ms, fn) {
  let live = true;
  const loop = async () => {
    if (!live) return;
    try { if (await fn() === false) live = false; } catch (e) { live = false; toast(e.message); }
    if (live) setTimeout(loop, ms);
  };
  setTimeout(loop, ms);
  const stop = () => { live = false; };
  stops.push(stop);
  return stop;
}
export function onLeave(fn) { stops.push(fn); }
export function cleanup() { stops.forEach(s => s()); stops = []; hideTip(); }

export function showTip(e, lines) {
  tip.replaceChildren(...lines.map(l => h("div", {}, l)));
  tip.hidden = false;
  const r = tip.getBoundingClientRect();
  tip.style.left = Math.max(8, Math.min(innerWidth - r.width - 8, e.clientX - r.width / 2)) + "px";
  tip.style.top = Math.max(8, e.clientY - r.height - 16) + "px";
}
export function hideTip() { tip.hidden = true; }

export const plural = (n, one, many = one + "s") => `${n.toLocaleString("en-GB")} ${n === 1 ? one : many}`;
export function dur(secs) {
  const m = Math.round(secs / 60);
  if (m < 60) return `${m} min`;
  const hrs = secs / 3600;
  return hrs < 10 ? `${Math.floor(m / 60)} hr ${m % 60} min` : `${Math.round(hrs).toLocaleString("en-GB")} hr`;
}
export const hours = secs => secs < 3600 ? plural(Math.round(secs / 60), "minute") : plural(Math.round(secs / 3600), "hour");
export const day = (iso, opt = {day: "numeric", month: "long"}) =>
  new Date(iso + "T12:00").toLocaleDateString("en-GB", opt);
export const when = ts => new Date(ts * 1000).toLocaleDateString("en-GB", {day: "numeric", month: "short", year: "numeric"});
export function ago(ts) {
  if (!ts) return "not yet";
  const m = Math.round((Date.now() / 1000 - ts) / 60);
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} hr ago` : when(ts);
}
export function art(src, name, tall) {
  const cls = "art" + (tall ? " tall" : "");
  const blank = () => h("span", {class: cls + " none", "aria-hidden": "true"}, (name || "?").trim()[0]?.toUpperCase());
  if (!src) return blank();
  const i = h("img", {class: cls, src, alt: "", loading: "lazy", referrerPolicy: "no-referrer"});
  i.onerror = () => i.replaceWith(blank());
  return i;
}
