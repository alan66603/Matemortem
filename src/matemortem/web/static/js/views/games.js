// Game list with Chess.com fetch and PGN paste.

import { api } from "../api.js";
import { clear, h } from "../dom.js";
import { t } from "../i18n.js";
import { onStatus } from "../state.js";

export function formatDate(iso) {
  return iso ? iso.slice(0, 10) : "";
}

export function gamesView() {
  const list = h("div", { class: "mm-games" }, t("common.loading"));
  const fetchMsg = h("div", { class: "mm-muted" });
  const importMsg = h("div", { class: "mm-muted" });
  const pgnBox = h("textarea", {
    class: "mm-pgn",
    rows: 6,
    placeholder: '[Event "..."]\n1. e4 e5 2. Nf3 ...',
    spellcheck: "false",
  });
  const colorSel = h(
    "select",
    {},
    h("option", { value: "" }, t("games.color_auto")),
    h("option", { value: "white" }, t("games.color_white")),
    h("option", { value: "black" }, t("games.color_black")),
  );
  let fetchWasRunning = false;
  let lastSignature = "";

  async function load() {
    try {
      const games = await api.get("/api/games");
      const signature = JSON.stringify(games.map((g) => [g.id, g.status, g.mistakes]));
      if (signature === lastSignature) return;
      lastSignature = signature;
      renderList(games);
    } catch (e) {
      clear(list).append(h("p", { class: "mm-error" }, t("common.error", { msg: e.message })));
    }
  }

  function renderList(games) {
    if (!games.length) {
      clear(list).append(h("p", { class: "mm-muted" }, t("games.empty")));
      return;
    }
    const rows = games.map((g) => {
      const you = (name, color) =>
        g.user_color === color ? h("strong", {}, name, t("review.yours")) : name;
      return h(
        "tr",
        { class: `status-${g.status}`, onclick: () => (location.hash = `#/games/${g.id}`) },
        h("td", { class: "col-optional" }, formatDate(g.played_at)),
        h("td", {}, you(g.white, "white"), " – ", you(g.black, "black")),
        h("td", { class: "col-optional" }, g.result || ""),
        h("td", {}, h("span", { class: `mm-state ${g.status}` }, t(`games.status.${g.status}`))),
        h("td", { class: "num" }, g.status === "done" ? String(g.mistakes) : ""),
      );
    });
    clear(list).append(
      h(
        "table",
        { class: "mm-table" },
        h(
          "thead",
          {},
          h(
            "tr",
            {},
            ["date", "players", "result", "status", "mistakes"].map((c) =>
              h("th", { class: c === "date" || c === "result" ? "col-optional" : null }, t(`games.col.${c}`)),
            ),
          ),
        ),
        h("tbody", {}, rows),
      ),
    );
  }

  async function startFetch(everything) {
    fetchMsg.className = "mm-muted";
    try {
      await api.post("/api/fetch", { everything });
      fetchMsg.textContent = "…";
    } catch (e) {
      fetchMsg.className = "mm-error";
      fetchMsg.textContent = e.status === 400 ? t("games.need_username") : e.message;
    }
  }

  async function doImport() {
    const pgn = pgnBox.value.trim();
    if (!pgn) return;
    importMsg.className = "mm-muted";
    try {
      const r = await api.post("/api/import", { pgn, color: colorSel.value || null });
      clear(importMsg).append(
        t("games.import_done", { added: r.added.length, dupes: r.duplicates }),
      );
      if (r.errors.length) {
        importMsg.append(
          h(
            "div",
            { class: "mm-error" },
            t("games.import_errors", { n: r.errors.length }),
            h("ul", {}, r.errors.map((e) => h("li", {}, `#${e.game}: ${e.error}`))),
          ),
        );
      } else {
        pgnBox.value = "";
      }
      load();
    } catch (e) {
      importMsg.className = "mm-error";
      importMsg.textContent = e.message;
    }
  }

  const unsubscribe = onStatus((s) => {
    const f = s.fetch;
    if (f.running) {
      fetchMsg.className = "mm-muted";
      fetchMsg.textContent = t("status.fetching", { user: f.username });
    } else if (fetchWasRunning) {
      if (f.error) {
        fetchMsg.className = "mm-error";
        fetchMsg.textContent = f.error;
      } else if (f.report) {
        fetchMsg.className = "mm-muted";
        fetchMsg.textContent = t("games.fetch_done", {
          added: f.report.added,
          dupes: f.report.duplicates,
        });
      }
    }
    fetchWasRunning = f.running;
    load();
  });

  const el = h(
    "section",
    { class: "mm-games-view" },
    h(
      "div",
      { class: "mm-row mm-toolbar" },
      h("h1", {}, t("games.title")),
      h("span", { class: "mm-spacer" }),
      h("button", { class: "mm-btn primary", onclick: () => startFetch(false) }, t("games.fetch")),
      h("button", { class: "mm-btn", onclick: () => startFetch(true) }, t("games.fetch_all")),
    ),
    fetchMsg,
    list,
    h(
      "details",
      { class: "mm-panel mm-import" },
      h("summary", {}, t("games.paste")),
      h("p", { class: "mm-muted" }, t("games.paste_hint")),
      pgnBox,
      h(
        "div",
        { class: "mm-row" },
        colorSel,
        h("button", { class: "mm-btn primary", onclick: doImport }, t("games.import")),
      ),
      importMsg,
    ),
  );
  load();
  return { el, destroy: unsubscribe };
}
