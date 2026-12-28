// App shell: header, status line, hash router.

import { api } from "./api.js";
import { clear, h } from "./dom.js";
import { language, setLanguage, t } from "./i18n.js";
import { gamesView } from "./views/games.js";
import { reviewView } from "./views/review.js";
import { settingsView } from "./views/settings.js";
import { drillsView } from "./views/drills.js";
import { freeView } from "./views/free.js";
import { appState, publishStatus } from "./state.js";

const ROUTES = [
  [/^#\/games\/(\d+)$/, (m) => reviewView(Number(m[1]))],
  [/^#\/games$/, () => gamesView()],
  [/^#\/drills$/, () => drillsView()],
  [/^#\/free$/, () => freeView()],
  [/^#\/settings$/, () => settingsView()],
];

const NAV = [
  ["#/games", "nav.games"],
  ["#/drills", "nav.drills"],
  ["#/free", "nav.free"],
  ["#/settings", "nav.settings"],
];

let current = null; // { el, destroy? }
const header = h("header", { class: "mm-header" });
const main = h("main", { class: "mm-main" });
document.getElementById("app").replaceChildren(header, main);

function renderHeader() {
  const hash = location.hash || "#/games";
  const due = appState.status?.drills?.due ?? 0;
  clear(header).append(
    h("span", { class: "mm-brand" }, "Matemortem"),
    h(
      "nav",
      { class: "mm-nav" },
      NAV.map(([href, key]) =>
        h(
          "a",
          { href, class: hash.startsWith(href) ? "active" : "" },
          t(key),
          key === "nav.drills" && due > 0 ? h("span", { class: "count" }, due) : null,
        ),
      ),
    ),
    h("span", { class: "mm-spacer" }),
    h("span", { class: "mm-status", id: "mm-status" }, statusText()),
  );
}

function statusText() {
  const s = appState.status;
  if (!s) return "";
  if (s.fetch.running) return t("status.fetching", { user: s.fetch.username });
  if (s.worker.error?.includes("another Matemortem worker")) return t("status.busy");
  if (s.worker.error) return t("status.no_engine");
  const p = s.worker.progress;
  const queued = s.queue.pending;
  const parts = [];
  if (p) parts.push(t("status.analyzing", { id: p.game_id, ply: p.ply + 1, total: p.total_plies }));
  if (queued) parts.push(t("status.queue", { n: queued }));
  return parts.length ? parts.join(" · ") : t("status.idle");
}

async function pollStatus() {
  try {
    const status = await api.get("/api/status");
    appState.status = status;
    renderHeader();
    publishStatus(status);
  } catch {
    // The server may be restarting; try again on the next tick.
  }
  setTimeout(pollStatus, 2000);
}

function route() {
  if (!location.hash) {
    location.replace("#/games");
    return;
  }
  current?.destroy?.();
  renderHeader();
  for (const [pattern, make] of ROUTES) {
    const m = location.hash.match(pattern);
    if (m) {
      current = make(m);
      clear(main).append(current.el);
      return;
    }
  }
  location.replace("#/games");
}

// Views call this after the language changes.
window.addEventListener("mm-rerender", () => route());

async function start() {
  try {
    const settings = await api.get("/api/settings");
    if (settings.language) setLanguage(settings.language);
    else setLanguage(language());
  } catch {
    setLanguage(language());
  }
  window.addEventListener("hashchange", route);
  route();
  pollStatus();
}

start();
