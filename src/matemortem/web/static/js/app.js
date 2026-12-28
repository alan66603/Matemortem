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
];

const SVG_NS = "http://www.w3.org/2000/svg";

// Gear outline: a ring with eight teeth, drawn here so no icon font is needed.
function gearIcon() {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(SVG_NS, "path");
  const teeth = [];
  for (let i = 0; i < 8; i += 1) {
    const a = (i * Math.PI) / 4;
    const at = (r, da) => `${(12 + r * Math.cos(a + da)).toFixed(2)} ${(12 + r * Math.sin(a + da)).toFixed(2)}`;
    teeth.push(`${i === 0 ? "M" : "L"}${at(7.6, -0.42)} L${at(10.6, -0.24)} L${at(10.6, 0.24)} L${at(7.6, 0.42)}`);
  }
  path.setAttribute("d", `${teeth.join(" ")} Z M15.2 12 A3.2 3.2 0 1 0 8.8 12 A3.2 3.2 0 1 0 15.2 12 Z`);
  path.setAttribute("fill-rule", "evenodd");
  svg.append(path);
  return svg;
}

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
    h("span", { class: "mm-status", id: "mm-status", title: statusText() }, statusText()),
    h(
      "a",
      {
        href: "#/settings",
        class: `mm-gear ${hash.startsWith("#/settings") ? "active" : ""}`,
        title: t("nav.settings"),
        "aria-label": t("nav.settings"),
      },
      gearIcon(),
    ),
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
