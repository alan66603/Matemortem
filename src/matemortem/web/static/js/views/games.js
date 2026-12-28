// Game list with Chess.com fetch and PGN paste.

import { api } from "../api.js";
import { clear, h, icon } from "../dom.js";
import { t } from "../i18n.js";
import { onStatus } from "../state.js";
import { confirmDialog, toast } from "../ui.js";

export function formatDate(iso) {
  return iso ? iso.slice(0, 10) : "";
}

const FILTER_KEY = "mm-games-filter";
const GROUPS = ["online", "local", "favorites"];
const STATE_BADGE = { pending: "text-bg-secondary", running: "text-bg-primary", done: "text-bg-success", failed: "text-bg-danger" };
const OUTCOME_BADGE = { win: "text-bg-success", loss: "text-bg-danger", draw: "text-bg-secondary" };

/** The result as a badge from your side (won, lost, ...), with the score. */
export function outcomeBadge(g) {
  const cls = OUTCOME_BADGE[g.outcome] || "bg-body-secondary text-body-secondary border";
  const score = g.result && g.result !== "*" ? g.result : null;
  return h(
    "span",
    { class: "d-inline-flex align-items-center gap-2" },
    h("span", { class: `badge rounded-pill ${cls} outcome-${g.outcome}` }, t(`games.outcome.${g.outcome}`)),
    score ? h("small", { class: "text-body-secondary" }, score) : null,
  );
}

function loadFilter() {
  const base = { group: "online", result: "", sort: "date", q: "" };
  try {
    const saved = JSON.parse(localStorage.getItem(FILTER_KEY)) || {};
    if (GROUPS.includes(saved.group)) base.group = saved.group;
    if (["win", "loss", "draw", "unfinished", "decided"].includes(saved.result)) base.result = saved.result;
    if (["date", "mistakes_desc", "mistakes_asc"].includes(saved.sort)) base.sort = saved.sort;
    if (typeof saved.q === "string") base.q = saved.q;
  } catch {
    // Start from the defaults.
  }
  return base;
}

export function isLocal(g) {
  return g.source === "local" || g.source === "engine";
}

/** "Stockfish level 4" from the database, in the interface language. */
function displayName(name) {
  const m = /^Stockfish level (\d+)$/.exec(name);
  return m ? t("games.engine_name", { level: m[1] }) : name;
}

/** Who played: you in bold, or "you against yourself". */
export function playersLabel(g) {
  if (g.user_color === "both") return h("strong", {}, t("games.self_play"));
  const you = (name, color) =>
    g.user_color === color ? h("strong", {}, displayName(name), t("review.yours")) : displayName(name);
  return h("span", {}, you(g.white, "white"), " – ", you(g.black, "black"));
}

/** Mistake count; games against yourself count each side apart. */
export function mistakesLabel(g) {
  if (g.user_color === "both") {
    return t("games.mistakes_both", { white: g.mistakes_white, black: g.mistakes_black });
  }
  return String(g.mistakes);
}

export function paintStar(button, on) {
  button.replaceChildren(icon(on ? "star-fill" : "star"));
  button.classList.toggle("on", on);
  button.setAttribute("aria-pressed", String(on));
  button.title = t(on ? "games.unfavorite" : "games.favorite");
  button.setAttribute("aria-label", button.title);
}

/** Ask, then delete a local game. Resolves true if it was deleted. */
export async function confirmDelete(g) {
  const ok = await confirmDialog({
    title: t("games.delete_title"),
    body: t("games.delete_confirm", { id: g.id }),
    ok: t("games.delete"),
    danger: true,
  });
  if (!ok) return false;
  await api.delete(`/api/games/${g.id}`);
  return true;
}

export function starButton(on, onclick) {
  const b = h("button", { type: "button", class: "mm-star", onclick });
  paintStar(b, on);
  return b;
}

export function gamesView() {
  const list = h("div", { class: "mm-games card" }, h("div", { class: "card-body text-body-secondary" }, t("common.loading")));
  const fetchMsg = h("span", { class: "text-body-secondary small" });
  const importMsg = h("div", { class: "text-body-secondary small" });
  const pgnBox = h("textarea", {
    class: "form-control mm-pgn mb-2",
    rows: 6,
    placeholder: '[Event "..."]\n1. e4 e5 2. Nf3 ...',
    spellcheck: "false",
  });
  const colorSel = h(
    "select",
    { class: "form-select w-auto" },
    h("option", { value: "" }, t("games.color_auto")),
    h("option", { value: "white" }, t("games.color_white")),
    h("option", { value: "black" }, t("games.color_black")),
  );
  let fetchWasRunning = false;
  let lastSignature = "";
  const filter = loadFilter();

  const tabs = h("ul", { class: "nav nav-pills mm-tabs" });
  const resultSel = h("select", { class: "form-select", "aria-label": t("games.filter.result"), onchange: (e) => setFilter({ result: e.target.value }) });
  const sortSel = h(
    "select",
    { class: "form-select", "aria-label": t("games.filter.sort"), onchange: (e) => setFilter({ sort: e.target.value }) },
    ["date", "mistakes_desc", "mistakes_asc"].map((v) =>
      h("option", { value: v, selected: filter.sort === v }, t(`games.sort.${v}`)),
    ),
  );
  let searchTimer = null;
  const search = h("input", {
    type: "search",
    class: "form-control mm-search",
    value: filter.q,
    placeholder: t("games.search"),
    "aria-label": t("games.search"),
    oninput: (e) => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => setFilter({ q: e.target.value }), 200);
    },
  });
  const onlineTools = h("div", { class: "d-flex flex-column gap-2" });

  function setFilter(change) {
    Object.assign(filter, change);
    if (change.group && filter.result === "decided" && filter.group !== "local") filter.result = "";
    localStorage.setItem(FILTER_KEY, JSON.stringify(filter));
    lastSignature = "";
    renderControls();
    load();
  }

  function renderControls() {
    clear(tabs).append(
      ...GROUPS.map((g) =>
        h(
          "li",
          { class: "nav-item" },
          h(
            "button",
            {
              type: "button",
              class: `nav-link ${filter.group === g ? "active" : ""}`,
              "aria-current": filter.group === g ? "page" : null,
              onclick: () => setFilter({ group: g }),
            },
            g === "favorites" ? icon("star-fill", "me-1") : null,
            t(`games.group.${g}`),
          ),
        ),
      ),
    );
    const results = ["", "win", "loss", "draw", "unfinished"];
    if (filter.group !== "online") results.push("decided");
    clear(resultSel).append(
      ...results.map((v) => h("option", { value: v, selected: filter.result === v }, t(`games.result.${v || "all"}`))),
    );
    onlineTools.hidden = filter.group !== "online";
  }

  async function load() {
    try {
      const params = new URLSearchParams({ group: filter.group, sort: filter.sort, q: filter.q });
      if (filter.result) params.set("result", filter.result);
      const games = await api.get(`/api/games?${params}`);
      const signature = JSON.stringify([filter, games.map((g) => [g.id, g.status, g.mistakes, g.favorite])]);
      if (signature === lastSignature) return;
      lastSignature = signature;
      renderList(games);
    } catch (e) {
      clear(list).append(h("div", { class: "card-body text-danger" }, t("common.error", { msg: e.message })));
    }
  }

  async function toggleFavorite(g, star) {
    g.favorite = !g.favorite;
    paintStar(star, g.favorite);
    try {
      await api.put(`/api/games/${g.id}/favorite`, { favorite: g.favorite });
    } catch (e) {
      g.favorite = !g.favorite;
      paintStar(star, g.favorite);
    }
    lastSignature = "";
    load();
  }

  function renderList(games) {
    if (!games.length) {
      const filtered = filter.q.trim() || filter.result;
      clear(list).append(
        h("div", { class: "card-body text-body-secondary" }, t(filtered ? "games.no_match" : `games.empty.${filter.group}`)),
      );
      return;
    }
    const rows = games.map((g) => {
      const star = starButton(g.favorite, (e) => {
        e.stopPropagation();
        toggleFavorite(g, star);
      });
      return h(
        "tr",
        { class: `status-${g.status}`, onclick: () => (location.hash = `#/games/${g.id}`) },
        h("td", { class: "shrink" }, star),
        h("td", { class: "num shrink text-body-secondary" }, `#${g.id}`),
        h("td", { class: "col-optional" }, formatDate(g.played_at)),
        h(
          "td",
          {},
          playersLabel(g),
          filter.group === "favorites"
            ? h("span", { class: "badge rounded-pill bg-body-secondary text-body-secondary fw-normal ms-2" }, t(`games.source.${isLocal(g) ? "local" : "online"}`))
            : null,
        ),
        h("td", { class: "col-optional" }, outcomeBadge(g)),
        h("td", {}, h("span", { class: `badge ${STATE_BADGE[g.status]} mm-state ${g.status}` }, t(`games.status.${g.status}`))),
        h("td", { class: "num" }, g.status === "done" ? mistakesLabel(g) : ""),
        h(
          "td",
          { class: "shrink" },
          isLocal(g)
            ? h(
                "button",
                {
                  type: "button",
                  class: "mm-delete",
                  title: t("games.delete"),
                  "aria-label": t("games.delete"),
                  onclick: async (e) => {
                    e.stopPropagation();
                    try {
                      if (await confirmDelete(g)) {
                        lastSignature = "";
                        load();
                      }
                    } catch (err) {
                      toast(err.message, "danger");
                    }
                  },
                },
                icon("trash3"),
              )
            : null,
        ),
      );
    });
    clear(list).append(
      h(
        "table",
        { class: "table table-hover align-middle mm-table" },
        h(
          "thead",
          {},
          h(
            "tr",
            {},
            h("th", { class: "shrink", "aria-label": t("games.col.favorite") }),
            h("th", { class: "num" }, "#"),
            ["date", "players", "result", "status", "mistakes"].map((c) =>
              h("th", { class: c === "date" || c === "result" ? "col-optional" : null }, t(`games.col.${c}`)),
            ),
            h("th", {}),
          ),
        ),
        h("tbody", {}, rows),
      ),
    );
  }

  async function startFetch(everything) {
    fetchMsg.className = "text-body-secondary small";
    try {
      await api.post("/api/fetch", { everything });
      fetchMsg.textContent = "…";
    } catch (e) {
      fetchMsg.className = "text-danger small";
      fetchMsg.textContent = e.status === 400 ? t("games.need_username") : e.message;
    }
  }

  async function doImport() {
    const pgn = pgnBox.value.trim();
    if (!pgn) return;
    importMsg.className = "text-body-secondary small";
    try {
      const r = await api.post("/api/import", { pgn, color: colorSel.value || null });
      clear(importMsg).append(
        t("games.import_done", { added: r.added.length, dupes: r.duplicates }),
      );
      if (r.errors.length) {
        importMsg.append(
          h(
            "div",
            { class: "text-danger" },
            t("games.import_errors", { n: r.errors.length }),
            h("ul", {}, r.errors.map((e) => h("li", {}, `#${e.game}: ${e.error}`))),
          ),
        );
      } else {
        pgnBox.value = "";
      }
      load();
    } catch (e) {
      importMsg.className = "text-danger small";
      importMsg.textContent = e.message;
    }
  }

  const unsubscribe = onStatus((s) => {
    const f = s.fetch;
    if (f.running) {
      fetchMsg.className = "text-body-secondary small";
      fetchMsg.textContent = t("status.fetching", { user: f.username });
    } else if (fetchWasRunning) {
      if (f.error) {
        fetchMsg.className = "text-danger small";
        fetchMsg.textContent = f.error;
      } else if (f.report) {
        fetchMsg.className = "text-body-secondary small";
        fetchMsg.textContent = t("games.fetch_done", {
          added: f.report.added,
          dupes: f.report.duplicates,
        });
      }
    }
    fetchWasRunning = f.running;
    load();
  });

  onlineTools.append(
    h(
      "div",
      { class: "d-flex flex-wrap align-items-center gap-2" },
      h("button", { type: "button", class: "btn btn-primary", onclick: () => startFetch(false) }, t("games.fetch")),
      h("button", { type: "button", class: "btn btn-outline-secondary", onclick: () => startFetch(true) }, t("games.fetch_all")),
      fetchMsg,
    ),
    h(
      "details",
      { class: "card mm-import" },
      h("summary", { class: "card-header" }, t("games.paste")),
      h(
        "div",
        { class: "card-body" },
        h("p", { class: "text-body-secondary small" }, t("games.paste_hint")),
        pgnBox,
        h(
          "div",
          { class: "d-flex flex-wrap align-items-center gap-2" },
          colorSel,
          h("button", { type: "button", class: "btn btn-primary", onclick: doImport }, t("games.import")),
        ),
        importMsg,
      ),
    ),
  );
  renderControls();

  const el = h(
    "section",
    { class: "mm-games-view d-flex flex-column gap-3" },
    h(
      "div",
      { class: "d-flex flex-wrap align-items-center gap-2" },
      h("h1", { class: "me-auto" }, t("games.title")),
      tabs,
    ),
    h(
      "div",
      { class: "d-flex flex-wrap align-items-center gap-2 mm-filters" },
      search,
      resultSel,
      sortSel,
    ),
    onlineTools,
    list,
  );
  load();
  return { el, destroy: unsubscribe };
}
