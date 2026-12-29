// Free board: play both sides, play the engine at a chosen strength, or set
// up any position.

import { api } from "../api.js";
import { Board, parseFenPieces, squareName } from "../board.js";
import { clear, h } from "../dom.js";
import { t } from "../i18n.js";
import { Chess, checkSquare, legalDests, sanLine, tryMove } from "../rules.js";
import { validateFen } from "/static/vendor/chess.js";

const PIECES = ["K", "Q", "R", "B", "N", "P"];
const EMPTY_FEN = "8/8/8/8/8/8/8/8 w - - 0 1";
const SAVE_KEY = "mm-free";
const GRADE_KEY = "mm-free-grade";
const GRADES = ["best", "good", "inaccuracy", "mistake", "blunder"];
const GRADE_GLYPH = { best: "★", good: "✓", inaccuracy: "?!", mistake: "?", blunder: "??" };
// Grades that come with "the best move was ...".
const BAD_GRADES = new Set(["inaccuracy", "mistake", "blunder"]);

function newUid() {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

/** The game saved by the last visit, or null. Bad data is ignored. */
function loadSaved() {
  try {
    const saved = JSON.parse(localStorage.getItem(SAVE_KEY));
    if (!saved || typeof saved.startFen !== "string" || !Array.isArray(saved.moves)) return null;
    const chess = new Chess(saved.startFen);
    for (const san of saved.moves) chess.move(san);
    const history = chess.history();
    // A grade is kept only if it still belongs to the move at its place.
    const grades = (Array.isArray(saved.grades) ? saved.grades : [])
      .slice(0, history.length)
      .map((g, i) => (g && GRADES.includes(g.grade) && g.san === history[i] ? g : null));
    return {
      grades,
      chess,
      startFen: saved.startFen,
      uid: typeof saved.uid === "string" && saved.uid ? saved.uid : newUid(),
      mode: saved.mode === "engine" ? "engine" : "analysis",
      userColor: saved.userColor === "b" ? "b" : "w",
      orientation: saved.orientation === "black" ? "black" : "white",
    };
  } catch {
    return null;
  }
}

/** Castling rights that are still possible from where kings and rooks stand. */
function castlingFor(pieces) {
  let rights = "";
  if (pieces.get("e1") === "wK") {
    if (pieces.get("h1") === "wR") rights += "K";
    if (pieces.get("a1") === "wR") rights += "Q";
  }
  if (pieces.get("e8") === "bK") {
    if (pieces.get("h8") === "bR") rights += "k";
    if (pieces.get("a8") === "bR") rights += "q";
  }
  return rights || "-";
}

function piecesToFen(pieces, turn) {
  const rows = [];
  for (let rank = 7; rank >= 0; rank -= 1) {
    let row = "";
    let empty = 0;
    for (let file = 0; file < 8; file += 1) {
      const code = pieces.get(squareName(file, rank));
      if (!code) {
        empty += 1;
        continue;
      }
      if (empty) row += empty;
      empty = 0;
      row += code[0] === "w" ? code[1] : code[1].toLowerCase();
    }
    rows.push(row + (empty ? empty : ""));
  }
  return `${rows.join("/")} ${turn} ${castlingFor(pieces)} - 0 1`;
}

/** null if `fen` is a playable position, else a reason. */
function positionProblem(fen) {
  const v = validateFen(fen);
  if (!v.ok) return v.error;
  // The side that just moved must not be in check.
  const parts = fen.split(" ");
  parts[1] = parts[1] === "w" ? "b" : "w";
  try {
    if (new Chess(parts.join(" ")).inCheck()) return "the side not to move is in check";
  } catch (e) {
    return e.message;
  }
  return null;
}

export function freeView() {
  let mode = "analysis"; // analysis | engine | setup
  let chess = new Chess();
  let startFen = chess.fen();
  let userColor = "w";
  let level = Number(localStorage.getItem("mm-level") || 3);
  let thinking = false;
  let setupPieces = null;
  let setupTool = "wQ";
  let setupTurn = "w";
  let token = 0; // ignore engine replies from an older position
  let uid = newUid(); // names this game when it is sent for analysis
  // grades[i] is the engine's verdict on move i (index into chess.history()),
  // or null while it is not known.
  let grades = [];
  let gradeOn = localStorage.getItem(GRADE_KEY) !== "off";
  let gradeGen = 0; // bumped whenever the move list is cut, to drop stale grades
  let grading = false;
  let gradeError = null;
  let gradeLineEl = null;
  let movesEl = null;
  const saved = loadSaved();
  if (saved) ({ chess, startFen, mode, userColor, uid, grades } = saved);

  const boardHolder = h("div", { class: "mm-free-board" });
  const side = h("div", { class: "mm-free-side card card-body d-flex flex-column gap-3" });
  const tabs = h("div", { class: "btn-group mm-tabs", role: "group" });
  // New game, take back, flip and the hint sit right under the board.
  const controls = h("div", { class: "mm-free-controls" });
  const board = new Board(boardHolder, { onMove: (mv) => userMove(mv) });
  if (saved) board.setOrientation(saved.orientation);

  // Keep the game across page changes and reloads. Setup mode is not saved:
  // coming back shows the game it started from.
  function save() {
    localStorage.setItem(
      SAVE_KEY,
      JSON.stringify({
        uid,
        startFen,
        moves: chess.history(),
        mode: mode === "setup" ? "analysis" : mode,
        userColor,
        orientation: board.orientation,
        grades: grades.slice(0, chess.history().length),
      }),
    );
  }

  function status() {
    if (chess.isCheckmate()) {
      const winner = chess.turn() === "w" ? t("common.black") : t("common.white");
      return t("free.over.checkmate", { winner });
    }
    if (chess.isDraw() || chess.isStalemate()) return t("free.over.draw");
    if (thinking) return t("free.thinking");
    return t("free.turn", { color: chess.turn() === "w" ? t("common.white") : t("common.black") });
  }

  function refreshBoard(lastMove = null) {
    const over = chess.isGameOver();
    board.setPosition(chess.fen(), { lastMove, check: checkSquare(chess) });
    board.setArrows([]);
    const canMove = !over && !thinking && (mode === "analysis" || chess.turn() === userColor);
    board.setMovable(canMove ? chess.turn() : null, canMove ? legalDests(chess) : new Map());
    renderSide();
    paintGrades();
    save();
  }

  async function engineTurn() {
    if (mode !== "engine" || chess.isGameOver() || chess.turn() === userColor) return;
    thinking = true;
    refreshBoard(lastMoveOf(chess));
    const mine = ++token;
    try {
      const r = await api.post("/api/engine/move", { fen: chess.fen(), level });
      if (mine !== token) return;
      const mv = chess.move({ from: r.uci.slice(0, 2), to: r.uci.slice(2, 4), promotion: r.uci[4] });
      thinking = false;
      refreshBoard({ from: mv.from, to: mv.to });
      gradeMissing();
    } catch (e) {
      thinking = false;
      refreshBoard(lastMoveOf(chess));
      side.prepend(h("div", { class: "alert alert-danger py-2 mb-0" }, e.status === 503 ? t("drills.need_engine") : e.message));
    }
  }

  function lastMoveOf(c) {
    const hist = c.history({ verbose: true });
    const last = hist[hist.length - 1];
    return last ? { from: last.from, to: last.to } : null;
  }

  function userMove(mv) {
    const done = tryMove(chess, mv);
    if (!done) return;
    refreshBoard({ from: done.from, to: done.to });
    engineTurn();
    gradeError = null; // try again after a failure
    gradeMissing();
  }

  // --- move grades --------------------------------------------------------------

  const startTurn = () => startFen.split(" ")[1];

  /** "12." or "12..." for move i of the game. */
  function moveLabel(i) {
    const [, turn, , , , fullmove] = startFen.split(" ");
    const ply = i + (turn === "w" ? 0 : 1);
    return `${Number(fullmove) + Math.floor(ply / 2)}${ply % 2 ? "..." : "."}`;
  }

  /** The colour that played move i. */
  function colorOf(i) {
    return (i % 2 === 0) === (startTurn() === "w") ? "w" : "b";
  }

  /** Moves worth grading: all of them, or only yours against the engine. */
  function gradable(i) {
    return mode === "analysis" || (mode === "engine" && colorOf(i) === userColor);
  }

  /** Forget grades past the current move list (after a take-back or a new game). */
  function cutGrades() {
    gradeGen += 1;
    grading = false;
    gradeError = null;
    grades = grades.slice(0, chess.history().length);
  }

  // Grade the moves that have no grade yet, one at a time, newest last.
  async function gradeMissing() {
    if (!gradeOn || grading || gradeError) return;
    const gen = gradeGen;
    grading = true;
    try {
      for (;;) {
        const hist = chess.history({ verbose: true });
        const i = hist.findIndex((mv, j) => !grades[j] && gradable(j));
        if (i < 0 || !gradeOn) break;
        paintGrades();
        const mv = hist[i];
        const r = await api.post("/api/engine/grade", { fen: mv.before, uci: mv.from + mv.to + (mv.promotion || "") });
        if (gen !== gradeGen) return; // the moves changed under us
        grades[i] = { ...r, fen: mv.before };
        save();
        paintGrades();
      }
    } catch (e) {
      if (gen !== gradeGen) return;
      gradeError = e.status === 503 ? t("drills.need_engine") : e.message;
    }
    grading = false;
    paintGrades();
  }

  /** The newest graded move that is worth showing, as [index, grade]. */
  function latestGrade() {
    for (let i = chess.history().length - 1; i >= 0; i -= 1) {
      if (gradable(i)) return [i, grades[i]];
    }
    return [-1, null];
  }

  // Badge on the board, arrow to the better move, the summary line and the
  // glyphs in the move list.
  function paintGrades() {
    if (mode === "setup") return;
    const hist = chess.history({ verbose: true });
    const [i, g] = gradeOn ? latestGrade() : [-1, null];
    const last = hist.length - 1;
    const markers = [];
    // On the board only while the piece stands where it went: against the
    // engine its reply may have taken it.
    if (g && (i === last || (i === last - 1 && hist[last].to !== hist[i].to))) {
      markers.push({ square: hist[i].to, text: GRADE_GLYPH[g.grade], kind: `mm-grade grade-${g.grade}`, title: t(`grade.${g.grade}`) });
    }
    board.setMarkers(markers);
    if (g && i === last && BAD_GRADES.has(g.grade) && g.best_uci) {
      board.setArrows([{ from: g.best_uci.slice(0, 2), to: g.best_uci.slice(2, 4), kind: "best" }]);
    }
    if (gradeLineEl) clear(gradeLineEl).append(...gradeLine(i, g));
    if (movesEl) clear(movesEl).append(...moveListItems());
  }

  function gradeLine(i, g) {
    if (!gradeOn) return [];
    if (gradeError) return [h("span", { class: "text-danger" }, gradeError)];
    if (i < 0) return [];
    if (!g) return [h("span", { class: "text-body-secondary" }, t("free.grading"))];
    const parts = [
      `${moveLabel(i)} ${g.san} `,
      h("span", { class: `mm-grade-name grade-${g.grade}` }, `${GRADE_GLYPH[g.grade]} ${t(`grade.${g.grade}`)}`),
    ];
    if (g.drop >= 1) parts.push(t("free.grade_drop", { drop: Math.round(g.drop) }));
    // Even a good move may not have been the best one: say which was.
    if (g.grade !== "best" && g.best_pv.length) {
      parts.push(h("br"), h("small", { class: "text-body-secondary" }, t("free.grade_best", { best: g.best_pv[0], pv: g.best_pv.join(" ") })));
    }
    return parts;
  }

  function newGame(fen = undefined) {
    token += 1;
    thinking = false;
    chess = new Chess(fen);
    startFen = chess.fen();
    uid = newUid();
    cutGrades();
    board.setOrientation(mode === "engine" && userColor === "b" ? "black" : board.orientation);
    refreshBoard();
    engineTurn();
  }

  function undo() {
    token += 1;
    thinking = false;
    chess.undo();
    // Against the engine, take back its reply too so it is your move again.
    if (mode === "engine" && chess.turn() !== userColor) chess.undo();
    cutGrades();
    refreshBoard(lastMoveOf(chess));
    gradeMissing();
  }

  async function analyze(out) {
    clear(out).append(t("free.analyzing"));
    try {
      const r = await api.post("/api/engine/eval", { fen: chess.fen() });
      const [best] = sanLine(chess.fen(), r.pv.slice(0, 1));
      board.setArrows(best ? [{ from: best.from, to: best.to, kind: "best" }] : []);
      clear(out).append(t("free.eval", { eval: r.eval, pv: r.pv.join(" ") || "—" }));
    } catch (e) {
      clear(out).append(h("span", { class: "text-danger" }, e.status === 503 ? t("drills.need_engine") : e.message));
    }
  }

  // Store the game with the analyzed games (apart from online ones) and open it.
  async function sendForAnalysis(button, out) {
    button.disabled = true;
    const body = { uid, start_fen: startFen, moves: chess.history() };
    if (mode === "engine") {
      body.user_color = userColor === "w" ? "white" : "black";
      body.level = level;
    }
    try {
      const r = await api.post("/api/games/free", body);
      location.hash = `#/games/${r.id}`;
    } catch (e) {
      button.disabled = false;
      clear(out).append(h("span", { class: "text-danger" }, e.message));
    }
  }

  function moveListItems() {
    const items = [];
    chess.history().forEach((san, i) => {
      const white = colorOf(i) === "w";
      if (white || i === 0) items.push(`${moveLabel(i)} `);
      const g = gradeOn ? grades[i] : null;
      const glyph = g && g.grade !== "good" ? h("span", { class: `mm-move-grade grade-${g.grade}`, title: t(`grade.${g.grade}`) }, GRADE_GLYPH[g.grade]) : null;
      items.push(h("span", { class: "mm-move-san" }, san, glyph), " ");
    });
    return items;
  }

  function gradeSwitch() {
    const input = h("input", {
      type: "checkbox",
      class: "form-check-input",
      id: "mm-grade-on",
      role: "switch",
      checked: gradeOn,
      onchange: (e) => {
        gradeOn = e.target.checked;
        localStorage.setItem(GRADE_KEY, gradeOn ? "on" : "off");
        gradeError = null;
        board.setArrows([]);
        paintGrades();
        gradeMissing();
      },
    });
    return h(
      "div",
      { class: "form-check form-switch mb-0" },
      input,
      h("label", { class: "form-check-label", for: "mm-grade-on" }, t("free.grade_toggle")),
    );
  }

  function renderTabs() {
    const tab = (key) =>
      h(
        "button",
        {
          type: "button",
          class: `btn ${mode === key ? "btn-primary" : "btn-outline-primary"}`,
          "aria-pressed": String(mode === key),
          onclick: () => setMode(key),
        },
        t(`free.mode.${key}`),
      );
    clear(tabs).append(tab("analysis"), tab("engine"), tab("setup"));
  }

  function fenRow() {
    const input = h("input", { id: "mm-fen", class: "form-control form-control-sm mm-fen", value: chess.fen(), spellcheck: "false" });
    const msg = h("span", { class: "text-body-secondary small" });
    return h(
      "div",
      { class: "d-flex flex-column gap-2" },
      h("label", { class: "form-label small text-body-secondary mb-0", for: "mm-fen" }, t("free.fen")),
      input,
      h(
        "div",
        { class: "d-flex flex-wrap align-items-center gap-2" },
        h(
          "button",
          {
            type: "button",
            class: "btn btn-sm btn-outline-secondary",
            onclick: () => {
              const fen = input.value.trim();
              const problem = positionProblem(fen);
              if (problem) {
                msg.className = "text-danger small";
                msg.textContent = t("free.bad_fen");
                return;
              }
              newGame(fen);
            },
          },
          t("free.load_fen"),
        ),
        h(
          "button",
          {
            type: "button",
            class: "btn btn-sm btn-outline-secondary",
            onclick: async () => {
              await navigator.clipboard?.writeText(chess.fen());
              msg.className = "text-body-secondary small";
              msg.textContent = t("free.copied");
            },
          },
          t("free.copy_fen"),
        ),
        msg,
      ),
    );
  }

  function exportRow(out) {
    const button = h(
      "button",
      {
        type: "button",
        class: "btn btn-primary mm-export",
        disabled: !chess.history().length || thinking,
        onclick: () => sendForAnalysis(button, out),
      },
      t("free.export"),
    );
    const hint = mode === "engine" ? t("free.export_hint_engine") : t("free.export_hint_self");
    return h("div", { class: "d-flex flex-wrap align-items-center gap-2" }, button, h("small", { class: "text-body-secondary" }, hint));
  }

  function renderSide() {
    if (mode === "setup") {
      renderSetupSide();
      return;
    }
    const analysisOut = h("p", { class: "text-body-secondary mm-line mb-0" });
    const items = [h("p", { class: "mm-prompt mb-0" }, status())];
    // The mode switch and its settings come last: they change least often.
    const modeItems = [tabs];
    if (mode === "engine") {
      const colorSel = h(
        "select",
        {
          id: "mm-play-as",
          class: "form-select form-select-sm w-auto",
          onchange: (e) => {
            userColor = e.target.value;
            board.setOrientation(userColor === "w" ? "white" : "black");
            newGame(chess.history().length ? undefined : chess.fen());
          },
        },
        h("option", { value: "w", selected: userColor === "w" }, t("common.white")),
        h("option", { value: "b", selected: userColor === "b" }, t("common.black")),
      );
      const levelInput = h("input", {
        type: "range",
        id: "mm-level",
        class: "form-range flex-grow-1",
        min: 1,
        max: 8,
        value: level,
        oninput: (e) => {
          level = Number(e.target.value);
          localStorage.setItem("mm-level", level);
          levelValue.textContent = level;
        },
      });
      const levelValue = h("strong", {}, level);
      modeItems.push(
        h("div", { class: "d-flex align-items-center gap-2" }, h("label", { for: "mm-play-as" }, t("free.play_as")), colorSel),
        h("div", { class: "d-flex align-items-center gap-2" }, h("label", { for: "mm-level" }, t("free.level")), levelInput, levelValue),
        h("small", { class: "text-body-secondary" }, t("free.level_hint")),
      );
    }
    clear(controls).append(
      h(
        "div",
        { class: "btn-group mm-free-buttons", role: "group" },
          h("button", { type: "button", class: "btn btn-outline-secondary", onclick: () => newGame() }, t("free.new_game")),
          h("button", { type: "button", class: "btn btn-outline-secondary", onclick: undo, disabled: !chess.history().length }, t("free.undo")),
          h("button", { type: "button", class: "btn btn-outline-secondary", onclick: () => { board.flip(); save(); } }, t("free.flip")),
      ),
      h(
          "button",
          {
            type: "button",
            class: "btn btn-outline-primary mm-hint",
            // Against the engine, a hint is for your own move.
            disabled: chess.isGameOver() || (mode === "engine" && (thinking || chess.turn() !== userColor)),
            onclick: () => analyze(analysisOut),
          },
          h("i", { class: "bi bi-lightbulb me-1", "aria-hidden": "true" }),
        t(mode === "engine" ? "free.hint" : "free.analyze"),
      ),
    );
    items.push(
      gradeSwitch(),
      (gradeLineEl = h("p", { class: "mm-line mm-grade-line mb-0" })),
      analysisOut,
      (movesEl = h("div", { class: "mm-line mm-moves-text" })),
      exportRow(analysisOut),
      h("hr", { class: "my-0" }),
      ...modeItems,
      fenRow(),
    );
    clear(side).append(...items.filter(Boolean));
  }

  // --- setup ----------------------------------------------------------------

  function renderSetupSide() {
    gradeLineEl = movesEl = null;
    clear(controls);
    board.setMarkers([]);
    const tool = (code) =>
      h("button", {
        type: "button",
        class: `mm-tool ${setupTool === code ? "active" : ""}`,
        style: `background-image:url("/static/pieces/cburnett/${code}.svg")`,
        "aria-label": code,
        onclick: () => {
          setupTool = code;
          renderSetupSide();
        },
      });
    const msg = h("p", { class: "text-danger mb-0" });
    const turnSel = h(
      "select",
      { id: "mm-setup-turn", class: "form-select form-select-sm w-auto", onchange: (e) => (setupTurn = e.target.value) },
      h("option", { value: "w", selected: setupTurn === "w" }, t("common.white")),
      h("option", { value: "b", selected: setupTurn === "b" }, t("common.black")),
    );
    clear(side).append(
      h("p", { class: "text-body-secondary mb-0" }, t("free.setup_hint")),
      h("div", { class: "mm-palette" }, ...["w", "b"].map((c) => h("div", { class: "d-flex flex-wrap gap-1" }, PIECES.map((p) => tool(c + p))))),
      h(
        "div",
        { class: "btn-group btn-group-sm align-self-start", role: "group" },
        h("button", { type: "button", class: `btn ${setupTool === null ? "btn-primary" : "btn-outline-secondary"}`, onclick: () => { setupTool = null; renderSetupSide(); } }, t("free.eraser")),
        h("button", { type: "button", class: "btn btn-outline-secondary", onclick: () => { setupPieces = new Map(); drawSetup(); } }, t("free.clear")),
        h("button", { type: "button", class: "btn btn-outline-secondary", onclick: () => { setupPieces = parseFenPieces(new Chess().fen()); drawSetup(); } }, t("free.start_pos")),
      ),
      h("div", { class: "d-flex align-items-center gap-2" }, h("label", { for: "mm-setup-turn" }, t("free.to_move")), turnSel),
      h(
        "button",
        {
          type: "button",
          class: "btn btn-primary align-self-start",
          onclick: () => {
            const fen = piecesToFen(setupPieces, setupTurn);
            const problem = positionProblem(fen);
            if (problem) {
              msg.textContent = t("free.invalid", { why: problem });
              return;
            }
            mode = "analysis";
            renderTabs();
            newGame(fen);
          },
        },
        t("free.done"),
      ),
      msg,
      h("hr", { class: "my-0" }),
      tabs,
    );
  }

  function drawSetup() {
    board.setPosition(piecesToFen(setupPieces, "w").replace(/ .*/, " w - - 0 1"), { animate: false });
    board.setArrows([]);
  }

  function onSetupPointer(e) {
    if (mode !== "setup") return;
    const square = board.squareAt(e);
    if (!square) return;
    e.preventDefault();
    if (e.button === 2 || setupTool === null) setupPieces.delete(square);
    else if (e.button === 0) setupPieces.set(square, setupTool);
    drawSetup();
  }
  board.root.addEventListener("pointerdown", onSetupPointer);

  function setMode(next) {
    token += 1;
    thinking = false;
    if (next === "setup") {
      setupPieces = parseFenPieces(chess.fen());
      setupTurn = chess.turn();
      mode = next;
      board.setMovable(null);
      renderTabs();
      drawSetup();
      renderSide();
      return;
    }
    mode = next;
    renderTabs();
    if (next === "engine") {
      board.setOrientation(userColor === "w" ? "white" : "black");
    }
    refreshBoard(lastMoveOf(chess));
    engineTurn();
    gradeMissing();
  }

  renderTabs();
  refreshBoard(lastMoveOf(chess));
  engineTurn(); // the engine may have been about to move when we left
  gradeMissing();
  const el = h(
    "section",
    { class: "mm-free mm-view" },
    h(
      "div",
      { class: "mm-view-grid" },
      h("div", { class: "mm-view-left" }, boardHolder, controls),
      h("div", { class: "mm-view-right" }, h("h1", {}, t("free.title")), side),
    ),
  );
  return {
    el,
    destroy() {
      token += 1;
      gradeGen += 1;
      board.destroy();
    },
  };
}
