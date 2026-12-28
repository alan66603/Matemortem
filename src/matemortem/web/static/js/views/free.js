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
    return {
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
  const saved = loadSaved();
  if (saved) ({ chess, startFen, mode, userColor, uid } = saved);

  const boardHolder = h("div", { class: "mm-free-board" });
  const side = h("div", { class: "mm-free-side mm-panel mm-stack" });
  const tabs = h("div", { class: "mm-row mm-tabs" });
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
    } catch (e) {
      thinking = false;
      refreshBoard(lastMoveOf(chess));
      side.prepend(h("p", { class: "mm-error" }, e.status === 503 ? t("drills.need_engine") : e.message));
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
  }

  function newGame(fen = undefined) {
    token += 1;
    thinking = false;
    chess = new Chess(fen);
    startFen = chess.fen();
    uid = newUid();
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
    refreshBoard(lastMoveOf(chess));
  }

  async function analyze(out) {
    clear(out).append(t("free.analyzing"));
    try {
      const r = await api.post("/api/engine/eval", { fen: chess.fen() });
      const [best] = sanLine(chess.fen(), r.pv.slice(0, 1));
      board.setArrows(best ? [{ from: best.from, to: best.to, kind: "best" }] : []);
      clear(out).append(t("free.eval", { eval: r.eval, pv: r.pv.join(" ") || "—" }));
    } catch (e) {
      clear(out).append(h("span", { class: "mm-error" }, e.status === 503 ? t("drills.need_engine") : e.message));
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
      clear(out).append(h("span", { class: "mm-error" }, e.message));
    }
  }

  function moveListText() {
    const [, turn, , , , fullmove] = startFen.split(" ");
    let number = Number(fullmove);
    let white = turn === "w";
    const parts = [];
    chess.history().forEach((san, i) => {
      if (white) parts.push(`${number}. ${san}`);
      else parts.push(i === 0 ? `${number}... ${san}` : san);
      if (!white) number += 1;
      white = !white;
    });
    return parts.join(" ");
  }

  function renderTabs() {
    const tab = (key) =>
      h("button", { class: `mm-btn ${mode === key ? "primary" : ""}`, onclick: () => setMode(key) }, t(`free.mode.${key}`));
    clear(tabs).append(tab("analysis"), tab("engine"), tab("setup"));
  }

  function fenRow() {
    const input = h("input", { class: "mm-fen", value: chess.fen(), spellcheck: "false" });
    const msg = h("span", { class: "mm-muted" });
    return h(
      "div",
      { class: "mm-stack" },
      h("label", { class: "mm-field" }, h("span", {}, t("free.fen")), input),
      h(
        "div",
        { class: "mm-row" },
        h(
          "button",
          {
            class: "mm-btn small",
            onclick: () => {
              const fen = input.value.trim();
              const problem = positionProblem(fen);
              if (problem) {
                msg.className = "mm-error";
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
            class: "mm-btn small",
            onclick: async () => {
              await navigator.clipboard?.writeText(chess.fen());
              msg.className = "mm-muted";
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
        class: "mm-btn primary mm-export",
        disabled: !chess.history().length || thinking,
        onclick: () => sendForAnalysis(button, out),
      },
      t("free.export"),
    );
    const hint = mode === "engine" ? t("free.export_hint_engine") : t("free.export_hint_self");
    return h("div", { class: "mm-row" }, button, h("small", { class: "mm-muted" }, hint));
  }

  function renderSide() {
    if (mode === "setup") {
      renderSetupSide();
      return;
    }
    const analysisOut = h("p", { class: "mm-muted mm-line" });
    const items = [h("p", { class: "mm-prompt" }, status())];
    if (mode === "engine") {
      const colorSel = h(
        "select",
        {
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
      items.push(
        h("label", { class: "mm-row" }, t("free.play_as"), colorSel),
        h("label", { class: "mm-row" }, t("free.level"), levelInput, levelValue),
        h("small", { class: "mm-muted" }, t("free.level_hint")),
      );
    }
    items.push(
      h(
        "div",
        { class: "mm-row" },
        h("button", { class: "mm-btn", onclick: () => newGame() }, t("free.new_game")),
        h("button", { class: "mm-btn", onclick: undo, disabled: !chess.history().length }, t("free.undo")),
        h("button", { class: "mm-btn", onclick: () => { board.flip(); save(); } }, t("free.flip")),
        mode === "analysis"
          ? h("button", { class: "mm-btn", onclick: () => analyze(analysisOut) }, t("free.analyze"))
          : null,
      ),
      analysisOut,
      h("div", { class: "mm-line mm-moves-text" }, moveListText()),
      exportRow(analysisOut),
      fenRow(),
    );
    clear(side).append(...items.filter(Boolean));
  }

  // --- setup ----------------------------------------------------------------

  function renderSetupSide() {
    const tool = (code) =>
      h("button", {
        class: `mm-tool ${setupTool === code ? "active" : ""}`,
        style: `background-image:url("/static/pieces/cburnett/${code}.svg")`,
        "aria-label": code,
        onclick: () => {
          setupTool = code;
          renderSetupSide();
        },
      });
    const msg = h("p", { class: "mm-error" });
    const turnSel = h(
      "select",
      { onchange: (e) => (setupTurn = e.target.value) },
      h("option", { value: "w", selected: setupTurn === "w" }, t("common.white")),
      h("option", { value: "b", selected: setupTurn === "b" }, t("common.black")),
    );
    clear(side).append(
      h("p", { class: "mm-muted" }, t("free.setup_hint")),
      h("div", { class: "mm-palette" }, ...["w", "b"].map((c) => h("div", { class: "mm-row" }, PIECES.map((p) => tool(c + p))))),
      h(
        "div",
        { class: "mm-row" },
        h("button", { class: `mm-btn small ${setupTool === null ? "primary" : ""}`, onclick: () => { setupTool = null; renderSetupSide(); } }, t("free.eraser")),
        h("button", { class: "mm-btn small", onclick: () => { setupPieces = new Map(); drawSetup(); } }, t("free.clear")),
        h("button", { class: "mm-btn small", onclick: () => { setupPieces = parseFenPieces(new Chess().fen()); drawSetup(); } }, t("free.start_pos")),
      ),
      h("label", { class: "mm-row" }, t("free.to_move"), turnSel),
      h(
        "button",
        {
          class: "mm-btn primary",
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
  }

  renderTabs();
  refreshBoard(lastMoveOf(chess));
  engineTurn(); // the engine may have been about to move when we left
  const el = h(
    "section",
    { class: "mm-free mm-view" },
    h(
      "div",
      { class: "mm-view-grid" },
      h("div", { class: "mm-view-left" }, boardHolder),
      h("div", { class: "mm-view-right" }, h("h1", {}, t("free.title")), tabs, side),
    ),
  );
  return {
    el,
    destroy() {
      token += 1;
      board.destroy();
    },
  };
}
