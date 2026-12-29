// Drill mode: replay your own mistakes. The server judges every answer.

import { api } from "../api.js";
import { Board } from "../board.js";
import { commentCard } from "../comments.js";
import { clear, h } from "../dom.js";
import { CATEGORIES, t } from "../i18n.js";
import { Chess, checkSquare, legalDests, sanLine, tryMove } from "../rules.js";

const REPLY_DELAY = 650;

function untilText(iso) {
  const ms = new Date(iso) - Date.now();
  if (ms < 60 * 60 * 1000) return t("drills.in_minutes", { n: Math.max(1, Math.round(ms / 60000)) });
  return t("drills.in_days", { n: Math.max(1, Math.round(ms / 86400000)) });
}

export function drillsView() {
  let filter = null; // category or null for all
  let drill = null;
  let attempt = 0;
  let busy = false;
  let skipped = [];
  let timers = [];
  let chess = null;

  const header = h("div", { class: "d-flex flex-wrap align-items-baseline gap-2" });
  const filters = h("div", { class: "d-flex flex-wrap gap-1 mm-filters" });
  const boardHolder = h("div", { class: "mm-drill-board" });
  const side = h("div", { class: "mm-drill-side card card-body d-flex flex-column align-items-start gap-2" });
  const empty = h("div", { class: "card card-body d-flex flex-column gap-3" });
  const area = h(
    "div",
    { class: "mm-view-grid" },
    h("div", { class: "mm-view-left" }, boardHolder),
    h("div", { class: "mm-view-right" }, header, filters, side),
  );

  const board = new Board(boardHolder, { onMove: (mv) => answer(mv) });

  function clearTimers() {
    for (const id of timers) clearTimeout(id);
    timers = [];
  }

  async function loadSummary() {
    const s = await api.get("/api/drills/summary");
    clear(header).append(
      h("h1", { class: "me-auto" }, t("drills.title")),
      h("small", { class: "text-body-secondary" }, `${t("drills.due", { n: s.due })} · ${t("drills.total", { n: s.total })}`),
    );
    const chip = (cat, label, count) =>
      h(
        "button",
        {
          type: "button",
          class: `btn mm-filter mm-filter-chip ${cat ? `cat-${cat} btn-outline-secondary` : filter === cat ? "btn-primary" : "btn-outline-primary"} ${filter === cat ? "active" : ""}`,
          "aria-pressed": String(filter === cat),
          onclick: () => {
            filter = cat;
            skipped = [];
            loadSummary();
            next();
          },
        },
        label,
        count !== null ? h("span", { class: "n" }, count) : null,
      );
    clear(filters).append(
      chip(null, t("drills.all"), s.due),
      ...CATEGORIES.filter((c) => s.by_category[c].total > 0).map((c) =>
        chip(c, t(`cat.${c}`), s.by_category[c].due),
      ),
    );
    return s;
  }

  async function next() {
    clearTimers();
    const params = new URLSearchParams();
    if (filter) params.append("category", filter);
    if (skipped.length) params.set("exclude", skipped.join(","));
    drill = await api.get(`/api/drills/next?${params}`);
    attempt = 0;
    if (!drill) {
      const s = await loadSummary();
      area.hidden = true;
      empty.hidden = false;
      clear(empty).append(
        header,
        filters,
        h("p", { class: "mb-0" }, s.total === 0 ? t("drills.empty") : filter ? t("drills.none_in_filter") : t("drills.done")),
      );
      return;
    }
    area.hidden = false;
    empty.hidden = true;
    // Move the header back into the drill layout if the empty view had it.
    area.querySelector(".mm-view-right").prepend(header, filters);
    setUp();
  }

  function setUp() {
    clearTimers();
    busy = false;
    chess = new Chess(drill.fen);
    const color = chess.turn() === "w" ? "white" : "black";
    board.setOrientation(color);
    board.setPosition(drill.fen, { check: checkSquare(chess), animate: false });
    board.setArrows([]);
    board.setMarkers([]);
    board.setMovable(chess.turn(), legalDests(chess));
    renderPrompt();
  }

  function renderPrompt(extra = []) {
    const ctx = drill.context;
    // The side to move in the drill position, not on the board right now.
    const color = drill.fen.split(" ")[1] === "w" ? t("common.white") : t("common.black");
    clear(side).append(
      h("span", { class: `badge rounded-pill mm-chip cat-${drill.category}` }, t(`cat.${drill.category}`)),
      h("p", { class: "mm-prompt mb-0" }, t("drills.your_move", { color }), " ", t(`drills.prompt.${drill.category}`)),
      h(
        "p",
        { class: "text-body-secondary small mb-0" },
        t("drills.from", { white: ctx.white, black: ctx.black, move: ctx.move_number }),
        " · ",
        h("a", { href: `#/games/${ctx.game_id}` }, t("drills.open_game")),
        drill.box > 0 ? ` · ${t("drills.box", { n: drill.box })}` : "",
      ),
      ...extra.filter(Boolean),
    );
  }

  function buttons(...items) {
    return h("div", { class: "d-flex flex-wrap gap-2" }, ...items);
  }

  const btn = (label, onclick, primary = false) =>
    h("button", { type: "button", class: `btn ${primary ? "btn-primary" : "btn-outline-secondary"}`, onclick }, label);

  async function answer(mv) {
    if (busy) return;
    const played = tryMove(chess, mv);
    if (!played) return;
    busy = true;
    board.setPosition(chess.fen(), { lastMove: { from: played.from, to: played.to }, check: checkSquare(chess) });
    board.setMovable(null);
    renderPrompt([h("p", { class: "text-body-secondary mb-0" }, t("drills.checking"))]);
    let res;
    try {
      res = await api.post(`/api/drills/${drill.id}/answer`, {
        uci: played.from + played.to + (played.promotion || ""),
        first_try: attempt === 0,
      });
    } catch (e) {
      busy = false;
      const msg = e.status === 503 ? t("drills.need_engine") : t("common.error", { msg: e.message });
      renderPrompt([h("p", { class: "text-danger mb-0" }, msg), buttons(btn(t("drills.skip"), skip))]);
      return;
    }
    const firstTry = attempt === 0;
    attempt += 1;
    drill = { ...res.drill, context: drill.context };
    if (res.correct) {
      showCorrect(res, firstTry);
    } else {
      showWrong(res);
    }
  }

  function showCorrect(res, firstTry) {
    const others = res.solutions.filter((s) => s !== res.answer_san);
    renderPrompt([
      h("p", { class: "mm-good mb-0" }, t("drills.correct"), " ", res.answer_san),
      others.length ? h("p", { class: "text-body-secondary mb-0" }, t("drills.answer", { moves: others.join(", ") })) : null,
      drill.context.played_san ? h("p", { class: "text-body-secondary mb-0" }, t("drills.played", { san: drill.context.played_san })) : null,
      drill.context.comment ? commentCard({ body: drill.context.comment, author: "claude" }) : null,
      firstTry ? h("p", { class: "text-body-secondary mb-0" }, t("drills.next_due", { when: untilText(drill.due_at) })) : h("p", { class: "text-body-secondary mb-0" }, t("drills.retry_note")),
      buttons(btn(t("drills.next"), () => afterDrill(), true)),
    ]);
    loadSummary();
  }

  function showWrong(res) {
    // Play the opponent's refutation on the board, one move at a time.
    const line = sanLine(chess.fen(), res.refutation.slice(0, 4));
    const replay = new Chess(chess.fen());
    line.forEach((mv, i) => {
      timers.push(
        setTimeout(() => {
          replay.move(mv.san);
          board.setPosition(replay.fen(), { lastMove: { from: mv.from, to: mv.to }, check: checkSquare(replay) });
        }, REPLY_DELAY * (i + 1)),
      );
    });
    renderPrompt([
      h("p", { class: "mm-bad mb-0" }, t("drills.wrong")),
      h("p", { class: "mm-line mb-0" }, res.refutation.length ? res.refutation.join(" ") : "—"),
      buttons(
        btn(t("drills.retry"), () => setUp(), true),
        btn(t("drills.reveal"), () => reveal()),
        btn(t("drills.next"), () => afterDrill()),
      ),
    ]);
    loadSummary();
  }

  async function reveal() {
    clearTimers();
    const res = await api.post(`/api/drills/${drill.id}/reveal`, { first_try: attempt === 0 });
    attempt += 1;
    drill = { ...res.drill, context: drill.context };
    setUp();
    board.setMovable(null);
    const arrows = [];
    for (const san of res.solutions) {
      const [mv] = sanLine(drill.fen, [san]);
      if (mv) arrows.push({ from: mv.from, to: mv.to, kind: "best" });
    }
    board.setArrows(arrows);
    renderPrompt([
      h("p", { class: "mb-0" }, t("drills.answer", { moves: res.solutions.join(", ") || "—" })),
      res.line.length > 1 ? h("p", { class: "mm-line mb-0" }, t("drills.line", { line: res.line.join(" ") })) : null,
      // Shown with the answer, never before: it would give the drill away.
      drill.context.comment ? commentCard({ body: drill.context.comment, author: "claude" }) : null,
      buttons(btn(t("drills.retry"), () => setUp(), true), btn(t("drills.next"), () => afterDrill())),
    ]);
    loadSummary();
  }

  function skip() {
    skipped.push(drill.id);
    next();
  }

  function afterDrill() {
    // A drill answered wrongly comes back in a few minutes; keep moving now.
    if (drill.last_result === "wrong") skipped.push(drill.id);
    next();
  }

  const el = h("section", { class: "mm-drills mm-view" }, area, empty);
  loadSummary().then(next);
  return {
    el,
    destroy() {
      clearTimers();
      board.destroy();
    },
  };
}
