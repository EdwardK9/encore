import {wrappedPage} from "./wrapped.js";
import {traktPage, playlistsPage, setupPage} from "./pages.js";
import {h, page, api, cleanup} from "./util.js";

const routes = {wrapped: wrappedPage, trakt: traktPage, playlists: playlistsPage, setup: setupPage};
let turn = 0;

async function go() {
  const name = routes[location.hash.slice(1)] ? location.hash.slice(1) : "wrapped";
  const mine = ++turn;
  cleanup();
  document.querySelectorAll("nav a").forEach(a =>
    a.hash === "#" + name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  try {
    const status = await api("status");
    const view = await routes[name](status);
    if (mine === turn) page.replaceChildren(view);
  } catch (e) {
    if (mine === turn) page.replaceChildren(h("p", {class: "note bad"}, e.message));
  }
}
addEventListener("hashchange", () => { go(); scrollTo(0, 0); });
addEventListener("encore:reload", go);
go();
