// Review one game: board with evaluation bar, move list, mistake markers,
// best-move arrows and the engine's lines.

import { api } from "../api.js";
import { Board } from "../board.js";
import { clear, h, icon } from "../dom.js";
import { CATEGORY_GLYPH, t } from "../i18n.js";
import { Chess, checkSquare, sanLine } from "../rules.js";
import { confirmDelete, formatDate, isLocal, outcomeBadge, paintStar, playersLabel, starButton } from "./games.js";
import { toast } from "../ui.js";

const SVG_NS = "http://www.w3.org/2000/svg";

function uciToMove(uci) {
  return { from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] };
}

/** Replay the stored moves to get every position. */
function buildPositions(moves) {
  if (!moves.length) return { fens: [new Chess().fen()], checks: [null], played: [] };
  const chess = new Chess(moves[0].fen_before);
  const fens = [chess.fen()];
  const checks = [checkSquare(chess)];
  const played = [];
  for (const m of moves) {
    const mv = chess.move(uciToMove(m.uci));
    played.push({ from: mv.from, to: mv.to });
    fens.push(chess.fen());
    checks.push(checkSquare(chess));
  }
  return { fens, checks, played };
}

function moveLabel(m) {
  return m.color === "white" ? `${m.move_number}. ${m.san}` : `${m.move_number}... ${m.san}`;
}

/** Number a SAN line that starts with the side to move in `fen`. */
function numberedLine(fen, sans, max = 10) {
  const parts = fen.split(" ");
  let number = Number(parts[5]);
  let white = parts[1] === "w";
  const out = [];
  sans.slice(0, max).forEach((san, i) => {
    if (white) out.push(`${number}. ${san}`);
    else out.push(i === 0 ? `${number}... ${san}` : san);
    if (!white) number += 1;
    white = !white;
  });
  return out.join(" ") + (sans.length > max ? " …" : "");
}

export function reviewView(gameId) {
  let game = null;
  let pos = null;
  let idx = 0;
  let hint = false;
  let orientation = null;
  let board = null;
  let pollTimer = null;

  const boardHolder = h("div", { class: "mm-review-board" });
  const evalBar = h("div", { class: "mm-evalbar" }, h("div", { class: "fill" }), h("span", { class: "label" }));
  const graph = h("div", { class: "mm-graph" });
  const moveList = h("div", { class: "mm-movelist" });
  const info = h("div", { class: "mm-info card card-body d-flex flex-column gap-2" });
  const notice = h("div", {});
  const title = h("div", { class: "mm-review-title d-flex flex-column gap-1" });
  const summary = h("div", { class: "d-flex flex-wrap gap-1 mm-mistake-chips" });

  // In a game against yourself both sides' mistakes count.
  const isMistake = (m) => m && m.category && (game.user_color === "both" || m.color === game.user_color);
  const mistakeIdx = () =>
    game.moves.filter(isMistake).map((m) => m.ply + 1);

  function evalAt(i) {
    if (!game.moves.length) return null;
    return i === 0 ? game.moves[0].before : game.moves[i - 1].after;
  }

  function go(i, withHint = false) {
    idx = Math.max(0, Math.min(pos.fens.length - 1, i));
    hint = withHint;
    render();
  }

  function render() {
    const m = idx > 0 ? game.moves[idx - 1] : null;
    const next = game.moves[idx];
    const mistake = isMistake(m);
    const arrows = [];
    const markers = [];
    let fen = pos.fens[idx];
    let lastMove = idx > 0 ? pos.played[idx - 1] : null;
    let check = pos.checks[idx];

    if (hint && mistake) {
      // The position before the mistake, with what was played and what was best.
      fen = m.fen_before;
      lastMove = idx > 1 ? pos.played[idx - 2] : null;
      check = pos.checks[idx - 1];
      arrows.push({ ...uciToMove(m.uci), kind: "played" });
      const [best] = sanLine(m.fen_before, m.best_pv.slice(0, 1));
      if (best) arrows.push({ from: best.from, to: best.to, kind: "best" });
      // Every mate in one is a right answer: show them all.
      for (const san of m.category === "missed_mate_in_1" ? m.mating_moves : []) {
        const [alt] = sanLine(m.fen_before, [san]);
        if (alt && !(best && alt.from === best.from && alt.to === best.to)) {
          arrows.push({ from: alt.from, to: alt.to, kind: "best" });
        }
      }
    } else {
      if (mistake) {
        markers.push({
          square: lastMove.to,
          text: CATEGORY_GLYPH[m.category],
          kind: `cat-${m.category}`,
          title: t(`cat.${m.category}`),
        });
      }
      if (hint && next && next.best_pv.length) {
        const [best] = sanLine(next.fen_before, next.best_pv.slice(0, 1));
        if (best) arrows.push({ from: best.from, to: best.to, kind: "best" });
      }
      if (m && m.category === "allowed_mate_in_1" && mistake) {
        for (const san of m.mating_moves) {
          const [threat] = sanLine(pos.fens[idx], [san]);
          if (threat) arrows.push({ from: threat.from, to: threat.to, kind: "threat" });
        }
      }
    }

    board.setOrientation(orientation);
    board.setPosition(fen, { lastMove, check });
    board.setArrows(arrows);
    board.setMarkers(markers);
    renderEvalBar(hint && mistake ? m.before : evalAt(idx));
    renderMoveList();
    renderInfo(m, mistake);
    renderGraph();
  }

  function renderEvalBar(ev) {
    const fill = evalBar.querySelector(".fill");
    const label = evalBar.querySelector(".label");
    const white = ev ? ev.white_win : 50;
    evalBar.classList.toggle("flipped", orientation === "black");
    fill.style.height = `${white}%`;
    // Drop the "+" to fit the narrow bar; the label's end shows who is ahead.
    label.textContent = ev ? ev.label.replace(/^\+/, "").replace(" (mate)", "") : "";
    label.className = `label ${white >= 50 ? "white" : "black"}`;
    evalBar.title = ev ? `${t("review.eval")}: ${ev.label}` : "";
  }

  function renderMoveList() {
    const rows = [];
    const moves = game.moves;
    for (let i = 0; i < moves.length; ) {
      const m = moves[i];
      const number = m.move_number;
      const cells = [h("span", { class: "num" }, `${number}.`)];
      if (m.color === "black") {
        cells.push(h("span", { class: "mv empty" }, "…"));
      }
      for (const color of m.color === "white" ? ["white", "black"] : ["black"]) {
        const mv = moves[i];
        if (!mv || mv.move_number !== number || mv.color !== color) break;
        const mistake = isMistake(mv);
        const target = mv.ply + 1;
        cells.push(
          h(
            "span",
            {
              class: `mv ${mistake ? `mistake cat-${mv.category}` : ""} ${target === idx ? "active" : ""}`,
              onclick: () => go(target, mistake),
              title: mistake ? t(`cat.${mv.category}`) : null,
            },
            mv.san,
            mistake ? h("sup", {}, CATEGORY_GLYPH[mv.category]) : null,
          ),
        );
        i += 1;
      }
      rows.push(h("div", { class: "mm-moverow" }, cells));
    }
    clear(moveList).append(...rows);
    moveList.querySelector(".active")?.scrollIntoView({ block: "nearest" });
  }

  function renderInfo(m, mistake) {
    clear(info);
    if (!m) {
      info.append(h("p", { class: "text-body-secondary mb-0" }, t("review.start")));
      return;
    }
    const head = h("div", { class: "d-flex flex-wrap align-items-center gap-2" }, h("strong", {}, moveLabel(m)));
    if (mistake) head.append(h("span", { class: `badge rounded-pill mm-chip cat-${m.category}` }, t(`cat.${m.category}`)));
    info.append(head);
    if (m.category === "missed_mate_in_1" && mistake) {
      info.append(h("p", { class: "mb-0" }, t("review.mating", { moves: m.mating_moves.join(", ") })));
    }
    if (m.category === "allowed_mate_in_1" && mistake) {
      info.append(h("p", { class: "mb-0" }, t("review.allowed", { moves: m.mating_moves.join(", ") })));
    }
    if (m.before && m.after) {
      const own = m.color === "white" ? (e) => e.white_win : (e) => 100 - e.white_win;
      info.append(
        h(
          "p",
          { class: "mb-0" },
          `${t("review.eval")}: ${m.before.label} → ${m.after.label}`,
          h("br"),
          h(
            "span",
            { class: "text-body-secondary" },
            t("review.win_drop", {
              before: own(m.before).toFixed(0),
              after: own(m.after).toFixed(0),
            }),
          ),
        ),
      );
    }
    if (m.best_pv.length) {
      info.append(
        h("div", { class: "mm-line" }, h("span", { class: "text-body-secondary" }, `${t("review.best_line")}: `), numberedLine(m.fen_before, m.best_pv)),
      );
    }
    if (m.reply_pv.length) {
      info.append(
        h("div", { class: "mm-line" }, h("span", { class: "text-body-secondary" }, `${t("review.reply_line")}: `), numberedLine(pos.fens[idx], m.reply_pv)),
      );
    }
    if (mistake) {
      info.append(
        h(
          "button",
          {
            type: "button",
            class: `btn btn-sm align-self-start ${hint ? "btn-primary" : "btn-outline-primary"}`,
            "aria-pressed": String(hint),
            onclick: () => go(idx, !hint),
          },
          t("review.show_best"),
        ),
      );
    }
  }

  function renderGraph() {
    const n = pos.fens.length;
    const values = [];
    for (let i = 0; i < n; i += 1) values.push(evalAt(i)?.white_win ?? null);
    if (values.every((v) => v === null)) {
      clear(graph);
      return;
    }
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", `0 0 ${Math.max(n - 1, 1)} 100`);
    svg.setAttribute("preserveAspectRatio", "none");
    const pts = values.map((v, i) => `${i},${100 - (v ?? 50)}`).join(" ");
    const area = document.createElementNS(SVG_NS, "polygon");
    area.setAttribute("points", `0,100 ${pts} ${n - 1},100`);
    area.setAttribute("class", "area");
    const mid = document.createElementNS(SVG_NS, "line");
    mid.setAttribute("x1", 0);
    mid.setAttribute("x2", n - 1);
    mid.setAttribute("y1", 50);
    mid.setAttribute("y2", 50);
    mid.setAttribute("class", "mid");
    const cursor = document.createElementNS(SVG_NS, "line");
    cursor.setAttribute("x1", idx);
    cursor.setAttribute("x2", idx);
    cursor.setAttribute("y1", 0);
    cursor.setAttribute("y2", 100);
    cursor.setAttribute("class", "cursor");
    svg.append(area, mid, cursor);
    const dots = h("div", { class: "dots" });
    for (const m of game.moves.filter(isMistake)) {
      const i = m.ply + 1;
      dots.append(
        h("span", {
          class: `dot cat-${m.category}`,
          style: `left:${(i / Math.max(n - 1, 1)) * 100}%; top:${100 - (values[i] ?? 50)}%`,
          title: `${moveLabel(m)} ${t(`cat.${m.category}`)}`,
        }),
      );
    }
    svg.addEventListener("click", (e) => {
      const rect = svg.getBoundingClientRect();
      go(Math.round(((e.clientX - rect.left) / rect.width) * (n - 1)));
    });
    clear(graph).append(svg, dots);
  }

  function renderHeaderAndSummary() {
    const star = starButton(game.favorite, async () => {
      const next = !game.favorite;
      paintStar(star, next);
      try {
        await api.put(`/api/games/${gameId}/favorite`, { favorite: next });
        game.favorite = next;
      } catch {
        paintStar(star, game.favorite);
      }
    });
    clear(title).append(
      h("a", { class: "back", href: "#/games" }, t("review.back")),
      h(
        "div",
        { class: "d-flex align-items-start gap-2" },
        h("h1", { class: "flex-grow-1" }, star, playersLabel(game), outcomeBadge(game)),
        isLocal(game)
          ? h(
              "button",
              {
                type: "button",
                class: "btn btn-sm btn-outline-danger mm-delete-game flex-shrink-0",
                onclick: async () => {
                  try {
                    if (await confirmDelete(game)) location.hash = "#/games";
                  } catch (err) {
                    toast(err.message, "danger");
                  }
                },
              },
              icon("trash3", "me-1"),
              t("games.delete"),
            )
          : null,
      ),
      h("small", { class: "text-body-secondary" }, [formatDate(game.played_at), game.time_class, game.engine && `${game.engine} d${game.depth}`].filter(Boolean).join(" · ")),
    );
    clear(notice);
    if (game.status === "failed") {
      notice.append(
        h(
          "div",
          { class: "alert alert-danger d-flex flex-wrap align-items-center gap-2 py-2 mb-0" },
          t("review.failed", { error: game.error || "" }),
          h("button", { type: "button", class: "btn btn-sm btn-outline-danger", onclick: reanalyze }, t("review.reanalyze")),
        ),
      );
    } else if (game.status !== "done") {
      notice.append(h("div", { class: "alert alert-secondary py-2 mb-0" }, t("review.not_analyzed")));
    }
    const mistakes = game.moves.filter(isMistake);
    clear(summary);
    if (game.status === "done" && !mistakes.length) {
      summary.append(h("span", { class: "text-body-secondary" }, t("review.no_mistakes")));
    }
    const chip = (m) =>
      h(
        "button",
        { type: "button", class: `badge rounded-pill mm-chip cat-${m.category}`, onclick: () => go(m.ply + 1, true) },
        `${moveLabel(m)} ${t(`cat.${m.category}`)}`,
      );
    if (game.user_color === "both" && game.status === "done") {
      // Each side's mistakes on their own line, counted apart.
      for (const color of ["white", "black"]) {
        const own = mistakes.filter((m) => m.color === color);
        summary.append(
          h(
            "div",
            { class: "d-flex flex-wrap align-items-center gap-1 mm-side-mistakes" },
            h("strong", {}, t(`review.side_mistakes.${color}`, { n: own.length })),
            ...own.map(chip),
          ),
        );
      }
      return;
    }
    for (const m of mistakes) summary.append(chip(m));
  }

  async function reanalyze() {
    await api.post(`/api/games/${gameId}/reanalyze`);
    load();
  }

  async function load() {
    try {
      const fresh = await api.get(`/api/games/${gameId}`);
      const firstLoad = game === null;
      game = fresh;
      pos = buildPositions(game.moves);
      if (firstLoad) orientation = game.user_color === "black" ? "black" : "white";
      if (idx > pos.fens.length - 1) idx = pos.fens.length - 1;
      renderHeaderAndSummary();
      render();
      clearTimeout(pollTimer);
      if (game.status === "pending" || game.status === "running") {
        pollTimer = setTimeout(load, 3000);
      }
    } catch (e) {
      clear(el).append(h("div", { class: "alert alert-danger" }, t("common.error", { msg: e.message })));
    }
  }

  function onKey(e) {
    if (!game || e.target.closest("input, textarea, select")) return;
    const marks = mistakeIdx();
    const actions = {
      ArrowLeft: () => go(idx - 1),
      ArrowRight: () => go(idx + 1),
      Home: () => go(0),
      End: () => go(pos.fens.length - 1),
      ArrowUp: () => {
        const prev = marks.filter((i) => i < idx).pop();
        if (prev !== undefined) go(prev, true);
      },
      ArrowDown: () => {
        const nextMark = marks.find((i) => i > idx);
        if (nextMark !== undefined) go(nextMark, true);
      },
      b: () => go(idx, !hint),
      f: () => {
        orientation = orientation === "white" ? "black" : "white";
        render();
      },
    };
    const fn = actions[e.key];
    if (fn) {
      e.preventDefault();
      fn();
    }
  }

  const press = (key) => () => onKey({ key, preventDefault() {}, target: document.body });
  const ctl = (label, title, onclick) =>
    h("button", { type: "button", class: "btn btn-outline-secondary", title, "aria-label": title, onclick }, label);
  const controls = h(
    "div",
    { class: "btn-group mm-controls", role: "group", "aria-label": t("review.controls") },
    ctl(icon("skip-start-fill"), t("review.first"), () => go(0)),
    ctl(icon("caret-left-fill"), t("review.prev"), () => go(idx - 1)),
    ctl(icon("caret-right-fill"), t("review.next"), () => go(idx + 1)),
    ctl(icon("skip-end-fill"), t("review.last"), () => go(pos.fens.length - 1)),
    ctl([icon("chevron-double-up", "me-1"), t("review.prev_mistake")], t("review.prev_mistake"), press("ArrowUp")),
    ctl([icon("chevron-double-down", "me-1"), t("review.next_mistake")], t("review.next_mistake"), press("ArrowDown")),
    ctl(icon("arrow-down-up"), t("review.flip"), press("f")),
  );

  const el = h(
    "section",
    { class: "mm-review mm-view" },
    h(
      "div",
      { class: "mm-view-grid" },
      h("div", { class: "mm-view-left" }, h("div", { class: "mm-board-row" }, evalBar, boardHolder), controls),
      h(
        "div",
        { class: "mm-view-right mm-review-right" },
        title,
        notice,
        summary,
        graph,
        info,
        moveList,
        h("small", { class: "text-body-secondary" }, t("review.keys")),
      ),
    ),
  );

  board = new Board(boardHolder, { orientation: "white" });
  document.addEventListener("keydown", onKey);
  load();
  return {
    el,
    destroy() {
      clearTimeout(pollTimer);
      document.removeEventListener("keydown", onKey);
      board.destroy();
    },
  };
}
