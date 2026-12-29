// Review one game: board with evaluation bar, move list, mistake markers,
// best-move arrows and the engine's lines. Dragging a piece starts a what-if
// line from the position shown; it is graded move by move and thrown away
// when you go back to the game.

import { api } from "../api.js";
import { Board } from "../board.js";
import { commentCard } from "../comments.js";
import { clear, h, icon } from "../dom.js";
import { CATEGORY_GLYPH, t } from "../i18n.js";
import { bestArrow, fetchGrade, gradeGlyph, gradeMarker, gradeSummary, hintContent, moveNumber } from "../grades.js";
import { Chess, checkSquare, legalDests, sanLine, tryMove } from "../rules.js";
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

/**
 * Scroll `list` so `item` shows, moving nothing else. scrollIntoView would
 * also scroll the page, which drags it down under the board on a narrow
 * window every time a move is played.
 */
function scrollIntoList(list, item) {
  if (!item) return;
  const box = list.getBoundingClientRect();
  const r = item.getBoundingClientRect();
  if (r.top < box.top) list.scrollTop += r.top - box.top;
  else if (r.bottom > box.bottom) list.scrollTop += r.bottom - box.bottom;
}

export function reviewView(gameId) {
  let game = null;
  let pos = null;
  let idx = 0;
  let hint = false;
  let orientation = null;
  let board = null;
  let pollTimer = null;
  // The what-if line, or null: it starts from pos.fens[base], and
  // fens[cursor] is the position shown.
  let sim = null;

  const boardHolder = h("div", { class: "mm-review-board" });
  const evalBar = h("div", { class: "mm-evalbar" }, h("div", { class: "fill" }), h("span", { class: "label" }));
  const graph = h("div", { class: "mm-graph" });
  const moveList = h("div", { class: "mm-movelist" });
  const info = h("div", { class: "mm-info card card-body d-flex flex-column gap-2" });
  const notice = h("div", {});
  const title = h("div", { class: "mm-review-title d-flex flex-column gap-1" });
  const summary = h("div", { class: "d-flex flex-wrap gap-1 mm-mistake-chips" });
  const gameComment = h("div", {});

  // Comments from Claude (through the MCP server), by ply; the game's own
  // comment has ply null.
  const commentAt = (ply) => game.comments.find((c) => c.ply === ply) || null;

  async function deleteComment(ply) {
    await api.delete(`/api/games/${gameId}/comments${ply === null ? "" : `?ply=${ply}`}`);
    game.comments = game.comments.filter((c) => c.ply !== ply);
    renderMoveList();
  }

  function renderGameComment() {
    const c = commentAt(null);
    clear(gameComment);
    if (c) gameComment.append(commentCard(c, { onDelete: () => deleteComment(null) }));
  }

  // In a game against yourself both sides' mistakes count.
  const isMistake = (m) => m && m.category && (game.user_color === "both" || m.color === game.user_color);
  const mistakeIdx = () =>
    game.moves.filter(isMistake).map((m) => m.ply + 1);

  function evalAt(i) {
    if (!game.moves.length) return null;
    return i === 0 ? game.moves[0].before : game.moves[i - 1].after;
  }

  function go(i, withHint = false) {
    sim = null; // moving in the game leaves a what-if line
    idx = Math.max(0, Math.min(pos.fens.length - 1, i));
    hint = withHint;
    render();
  }

  // --- what-if lines ----------------------------------------------------------------

  /** Index of the game position on the board (hint mode shows the one before). */
  function shownIdx() {
    return hint && isMistake(game.moves[idx - 1]) ? idx - 1 : idx;
  }

  function onBoardMove(mv) {
    if (!sim) {
      const base = shownIdx();
      sim = { base, moves: [], fens: [pos.fens[base]], checks: [pos.checks[base]], grades: [], cursor: 0, error: null, grading: false, hint: null };
      idx = base;
      hint = false;
    }
    // A move from earlier in the line replaces what came after it.
    const c = sim.cursor;
    for (const key of ["moves", "grades"]) sim[key].length = Math.min(sim[key].length, c);
    sim.fens.length = sim.checks.length = c + 1;
    const chess = new Chess(sim.fens[c]);
    const done = tryMove(chess, mv);
    if (!done) {
      render();
      return;
    }
    sim.moves.push(done);
    sim.fens.push(chess.fen());
    sim.checks.push(checkSquare(chess));
    sim.cursor = c + 1;
    sim.error = null;
    render();
    gradeSim();
  }

  function simStep(to) {
    sim.cursor = Math.max(0, Math.min(sim.moves.length, to));
    render();
  }

  // Grade the line's moves that have no grade yet, one at a time.
  async function gradeSim() {
    const s = sim;
    if (!s || s.grading) return;
    s.grading = true;
    try {
      for (;;) {
        const i = s.moves.findIndex((_, j) => !s.grades[j]);
        if (i < 0) break;
        const mv = s.moves[i];
        const r = await fetchGrade(mv);
        if (sim !== s) return;
        if (s.moves[i] === mv) s.grades[i] = r; // else the line changed meanwhile
        render();
      }
    } catch (e) {
      if (sim === s) s.error = e.status === 503 ? t("drills.need_engine") : e.message;
    }
    s.grading = false;
    if (sim === s) render();
  }

  async function simHint() {
    const s = sim;
    const fen = s.fens[s.cursor];
    s.hint = { fen, text: t("free.analyzing") };
    render();
    try {
      const r = await api.post("/api/engine/eval", { fen });
      const [best] = sanLine(fen, r.pv.slice(0, 1));
      s.hint = { fen, arrow: best && { from: best.from, to: best.to, kind: "best" }, text: t("free.eval", { eval: r.eval, pv: r.pv.join(" ") || "—" }) };
    } catch (e) {
      s.hint = { fen, error: e.status === 503 ? t("drills.need_engine") : e.message };
    }
    if (sim === s) render();
  }

  /** The newest evaluation known at the line's cursor, for the bar. */
  function simEval() {
    for (let c = sim.cursor; c > 0; c -= 1) {
      const g = sim.grades[c - 1];
      if (g) return { white_win: g.white_win, label: g.eval_after };
    }
    return evalAt(sim.base);
  }

  function renderSim() {
    const c = sim.cursor;
    const fen = sim.fens[c];
    const mv = c > 0 ? sim.moves[c - 1] : null;
    const g = c > 0 ? sim.grades[c - 1] : null;
    const lastMove = mv ? { from: mv.from, to: mv.to } : sim.base > 0 ? pos.played[sim.base - 1] : null;
    const hintHere = sim.hint && sim.hint.fen === fen ? sim.hint : null;
    const arrow = hintHere ? hintHere.arrow : bestArrow(g);
    board.setOrientation(orientation);
    board.setPosition(fen, { lastMove, check: sim.checks[c] });
    board.setArrows(arrow ? [arrow] : []);
    board.setMarkers(mv && g ? [gradeMarker(mv.to, g)] : []);
    setMovable(fen);
    renderEvalBar(simEval());
    renderMoveList();
    renderSimInfo(mv, g, hintHere);
    renderGraph();
  }

  function renderSimInfo(mv, g, hintHere) {
    const from = sim.base > 0 ? moveLabel(game.moves[sim.base - 1]) : t("review.start");
    clear(info).append(
      h(
        "div",
        { class: "d-flex flex-wrap align-items-center gap-2 mm-sim-banner" },
        h("strong", { class: "flex-grow-1" }, icon("signpost-split", "me-1"), t("review.sim.banner", { from })),
        h("button", { type: "button", class: "btn btn-sm btn-outline-primary mm-sim-hint", onclick: simHint, title: t("free.hint_tip"), "aria-label": t("free.hint_tip") }, hintContent(t("free.hint"))),
        h("button", { type: "button", class: "btn btn-sm btn-primary mm-sim-exit", onclick: () => go(sim.base) }, icon("arrow-return-left", "me-1"), t("review.sim.exit")),
      ),
    );
    let line = null;
    if (mv && g) line = gradeSummary(moveNumber(mv.before), g);
    else if (mv && sim.error) line = [h("span", { class: "text-danger" }, sim.error)];
    else if (mv) line = [h("span", { class: "text-body-secondary" }, t("free.grading"))];
    if (line) info.append(h("p", { class: "mm-line mm-grade-line mb-0" }, ...line));
    if (hintHere) {
      info.append(h("p", { class: `mm-line mb-0 ${hintHere.error ? "text-danger" : "text-body-secondary"}` }, hintHere.error || hintHere.text));
    }
  }

  /** The what-if line as it sits in the move list, under its branch point. */
  function simLineEl() {
    const items = [];
    sim.moves.forEach((mv, j) => {
      if (mv.color === "w" || j === 0) items.push(h("span", { class: "num" }, moveNumber(mv.before)));
      items.push(
        h(
          "span",
          { class: `mv ${j + 1 === sim.cursor ? "active" : ""}`, onclick: () => simStep(j + 1) },
          mv.san,
          gradeGlyph(sim.grades[j]),
        ),
      );
    });
    return h("div", { class: "mm-variation" }, icon("signpost-split", "me-1"), ...items);
  }

  function setMovable(fen) {
    const c = new Chess(fen);
    board.setMovable(c.isGameOver() ? null : c.turn(), legalDests(c));
  }

  function render() {
    if (sim) {
      renderSim();
      return;
    }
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
    setMovable(fen);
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
    const rowOfPly = new Map();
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
        rowOfPly.set(mv.ply, rows.length);
        cells.push(
          h(
            "span",
            {
              class: `mv ${mistake ? `mistake cat-${mv.category}` : ""} ${target === idx && !sim ? "active" : ""} ${target === idx && sim ? "branch" : ""}`,
              onclick: () => go(target, mistake),
              title: mistake ? t(`cat.${mv.category}`) : null,
            },
            mv.san,
            mistake ? h("sup", {}, CATEGORY_GLYPH[mv.category]) : null,
            commentAt(mv.ply) ? icon("chat-left-text", "mm-has-comment ms-1") : null,
          ),
        );
        i += 1;
      }
      rows.push(h("div", { class: "mm-moverow" }, cells));
    }
    if (sim) rows.splice(sim.base > 0 ? rowOfPly.get(sim.base - 1) + 1 : 0, 0, simLineEl());
    clear(moveList).append(...rows);
    scrollIntoList(moveList, moveList.querySelector(".active"));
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
    const note = commentAt(m.ply);
    if (note) {
      info.append(
        commentCard(note, { onDelete: () => deleteComment(m.ply) }),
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
      renderGameComment();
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
    const flip = () => {
      orientation = orientation === "white" ? "black" : "white";
      render();
    };
    // In a what-if line the arrows move along the line; anything else
    // goes back to the game first.
    const simActions = sim && {
      ArrowLeft: () => simStep(sim.cursor - 1),
      ArrowRight: () => simStep(sim.cursor + 1),
      Home: () => simStep(0),
      End: () => simStep(sim.moves.length),
      Escape: () => go(sim.base),
      b: simHint,
      f: flip,
    };
    if (simActions && simActions[e.key]) {
      e.preventDefault();
      simActions[e.key]();
      return;
    }
    if (sim && (e.key === "ArrowUp" || e.key === "ArrowDown")) go(sim.base);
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
      f: flip,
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
    ctl(icon("skip-start-fill"), t("review.first"), press("Home")),
    ctl(icon("caret-left-fill"), t("review.prev"), press("ArrowLeft")),
    ctl(icon("caret-right-fill"), t("review.next"), press("ArrowRight")),
    ctl(icon("skip-end-fill"), t("review.last"), press("End")),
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
        gameComment,
        summary,
        graph,
        info,
        moveList,
        h("small", { class: "text-body-secondary" }, t("review.keys")),
      ),
    ),
  );

  board = new Board(boardHolder, { orientation: "white", onMove: onBoardMove });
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
