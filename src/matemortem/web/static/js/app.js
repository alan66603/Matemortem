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
import { toast } from "./ui.js";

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

function svgEl(tag, attrs) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

// A gear whose hole holds a pawn. Only the teeth turn on hover, so the pawn
// stays upright. Drawn here so no icon font is needed.
function gearIcon() {
  const svg = svgEl("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" });
  const at = (a, r) => `${(12 + r * Math.cos(a)).toFixed(2)} ${(12 + r * Math.sin(a)).toFixed(2)}`;
  const teeth = [];
  for (let i = 0; i < 8; i += 1) {
    const a = (i * Math.PI) / 4;
    teeth.push(`${i === 0 ? "M" : "L"}${at(a - 0.38, 8.9)} L${at(a - 0.23, 11.6)} L${at(a + 0.23, 11.6)} L${at(a + 0.38, 8.9)}`);
  }
  const ring = `${teeth.join(" ")} Z M18.7 12 A6.7 6.7 0 1 0 5.3 12 A6.7 6.7 0 1 0 18.7 12 Z`;
  svg.append(
    svgEl("path", { class: "mm-gear-teeth", d: ring, "fill-rule": "evenodd" }),
    // Pawn: head, a body that widens downwards, and a base.
    svgEl("path", {
      d:
        "M14.1 8.6 A2.1 2.1 0 1 0 9.9 8.6 A2.1 2.1 0 1 0 14.1 8.6 Z " +
        "M10.5 11.1 H13.5 L14.8 15 H9.2 Z " +
        "M8.7 15.3 H15.3 V17 H8.7 Z",
    }),
  );
  return svg;
}

// Two arrows chasing each other round a circle.
function syncIcon() {
  const svg = svgEl("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" });
  svg.append(
    svgEl("path", {
      d: "M19.5 12 A7.5 7.5 0 0 0 6.2 7.2 M4.5 12 A7.5 7.5 0 0 0 17.8 16.8",
      fill: "none",
      stroke: "currentColor",
      "stroke-width": "2.2",
      "stroke-linecap": "round",
    }),
    svgEl("path", { d: "M3.6 4.4 L9.2 5 L5.2 9.4 Z M20.4 19.6 L14.8 19 L18.8 14.6 Z" }),
  );
  return svg;
}

let fetchWasRunning = false;

async function startFetch() {
  try {
    await api.post("/api/fetch", { everything: false });
    fetchWasRunning = true;
    if (appState.status) appState.status.fetch.running = true;
    renderHeader();
  } catch (e) {
    if (e.status === 400) {
      location.hash = "#/settings";
      toast(t("games.need_username"), "danger");
    } else if (e.status === 409) {
      renderHeader(); // already running
    } else {
      toast(e.message, "danger");
    }
  }
}

function watchFetch(status) {
  const f = status.fetch;
  if (fetchWasRunning && !f.running) {
    if (f.error) toast(f.error, "danger");
    else if (f.report) toast(t("games.fetch_done", { added: f.report.added, dupes: f.report.duplicates }), "success");
  }
  fetchWasRunning = f.running;
}

let current = null; // { el, destroy? }
const main = h("main", { class: "mm-main" });

// Built once and updated in place: re-creating the icons every poll would
// restart their animations.
const nav = h("ul", { class: "navbar-nav gap-1" });
const statusSlot = h("span", { class: "mm-status ms-md-auto", id: "mm-status" });
const fetchBtn = h("button", { type: "button", class: "mm-icon-btn mm-fetch", onclick: startFetch }, syncIcon());
const gearLink = h("a", { href: "#/settings", class: "mm-icon-btn mm-gear" }, gearIcon());
const collapse = h("div", { class: "collapse navbar-collapse order-md-2 gap-3", id: "mm-nav" }, nav, statusSlot);
const toggler = h(
  "button",
  {
    type: "button",
    class: "navbar-toggler ms-1",
    "data-bs-toggle": "collapse",
    "data-bs-target": "#mm-nav",
    "aria-controls": "mm-nav",
    "aria-expanded": "false",
  },
  h("span", { class: "navbar-toggler-icon" }),
);
const header = h(
  "nav",
  { class: "navbar navbar-expand-md mm-navbar sticky-top" },
  h(
    "div",
    { class: "container-fluid" },
    h("a", { class: "navbar-brand", href: "#/games" }, "Matemortem"),
    h("div", { class: "d-flex align-items-center gap-1 order-md-3" }, fetchBtn, gearLink, toggler),
    collapse,
  ),
);
document.getElementById("app").replaceChildren(header, main);

// On a narrow screen, choosing a page closes the menu.
function closeMenu() {
  if (collapse.classList.contains("show")) window.bootstrap.Collapse.getOrCreateInstance(collapse).hide();
}

function renderHeader() {
  const hash = location.hash || "#/games";
  const due = appState.status?.drills?.due ?? 0;
  const fetching = Boolean(appState.status?.fetch?.running);
  clear(nav).append(
    ...NAV.map(([href, key]) =>
      h(
        "li",
        { class: "nav-item" },
        h(
          "a",
          {
            href,
            class: `nav-link ${hash.startsWith(href) ? "active" : ""}`,
            "aria-current": hash.startsWith(href) ? "page" : null,
            onclick: closeMenu,
          },
          t(key),
          key === "nav.drills" && due > 0 ? h("span", { class: "badge rounded-pill text-bg-danger" }, due) : null,
        ),
      ),
    ),
  );
  toggler.setAttribute("aria-label", t("nav.menu"));
  updateStatusLine();
  fetchBtn.classList.toggle("busy", fetching);
  fetchBtn.disabled = fetching;
  fetchBtn.title = fetching ? t("status.fetching", { user: appState.status.fetch.username }) : t("games.fetch");
  fetchBtn.setAttribute("aria-label", t("games.fetch"));
  gearLink.classList.toggle("active", hash.startsWith("#/settings"));
  gearLink.title = t("nav.settings");
  gearLink.setAttribute("aria-label", t("nav.settings"));
}

function updateStatusLine() {
  const text = statusText();
  statusSlot.textContent = text;
  statusSlot.title = text;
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
    watchFetch(status);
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
