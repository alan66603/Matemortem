// A self-contained chessboard: renders a FEN, lets the user drag or click
// pieces, and draws arrows, highlights and markers. It knows nothing about
// chess rules: the caller passes the legal destinations for each square and
// decides what to do with a move.

const FILES = "abcdefgh";
const PIECE_URL = "/static/pieces/cburnett/";
const SVG_NS = "http://www.w3.org/2000/svg";

export function squareName(file, rank) {
  return FILES[file] + (rank + 1);
}

function squareCoords(square) {
  return [FILES.indexOf(square[0]), Number(square[1]) - 1];
}

// "rnbqkbnr/pppppppp/..." -> Map("e1" -> "wK", ...)
export function parseFenPieces(fen) {
  const pieces = new Map();
  const rows = fen.split(" ")[0].split("/");
  rows.forEach((row, i) => {
    let file = 0;
    for (const ch of row) {
      if (/\d/.test(ch)) {
        file += Number(ch);
        continue;
      }
      const color = ch === ch.toUpperCase() ? "w" : "b";
      pieces.set(squareName(file, 7 - i), color + ch.toUpperCase());
      file += 1;
    }
  });
  return pieces;
}

function samePieces(a, b) {
  if (a.size !== b.size) return false;
  for (const [sq, code] of a) if (b.get(sq) !== code) return false;
  return true;
}

function sameList(a = [], b = []) {
  return a.length === b.length && a.every((x, i) => x === b[i]);
}

export class Board {
  /**
   * @param {HTMLElement} el container; the board fills its width
   * @param {object} opts
   *   orientation: "white" | "black"
   *   onMove({from, to, promotion}): called for a legal move; return false to snap back
   *   coordinates: show file and rank labels (default true)
   */
  constructor(el, opts = {}) {
    this.el = el;
    this.orientation = opts.orientation || "white";
    this.onMove = opts.onMove || (() => {});
    this.showCoordinates = opts.coordinates !== false;
    this.pieces = new Map(); // square -> code like "wN"
    this.pieceEls = new Map(); // square -> element
    this.dests = new Map(); // square -> [squares]
    this.movable = null; // "w" | "b" | null
    this.selected = null;
    this.drag = null;
    this.lastMove = null;
    this.check = null;
    this.arrows = [];
    this.markers = [];
    this.promotionPending = null;
    this._build();
  }

  // --- public API -----------------------------------------------------------

  setPosition(fen, { lastMove = null, check = null, animate = true } = {}) {
    const next = parseFenPieces(fen);
    // Redrawing the same position (a late engine reply, a status poll) must not
    // drop a piece the user is dragging.
    if (!samePieces(this.pieces, next)) {
      this._cancelInteraction();
      this._syncPieces(next, animate ? lastMove : null);
      this.pieces = next;
    }
    this.lastMove = lastMove;
    this.check = check;
    this._renderSquares();
  }

  /** dests: Map(from -> [to]); movable: "w" | "b" | null (no moves) */
  setMovable(movable, dests = new Map()) {
    const sel = this.selected;
    const keep =
      sel && movable === this.movable && sameList(this.dests.get(sel), dests.get(sel));
    this.movable = movable;
    this.dests = dests;
    if (!keep) this._cancelInteraction();
    this._renderSquares();
  }

  setOrientation(color) {
    if (color === this.orientation) return;
    this.orientation = color;
    this._renderCoordinates();
    for (const [sq, pieceEl] of this.pieceEls) this._place(pieceEl, sq);
    this._renderSquares();
    this._renderArrows();
    this._renderMarkers();
  }

  flip() {
    this.setOrientation(this.orientation === "white" ? "black" : "white");
  }

  /** arrows: [{from, to, kind}] where kind picks the colour class */
  setArrows(arrows = []) {
    this.arrows = arrows;
    this._renderArrows();
  }

  /** markers: [{square, text, kind}] small badges in a square's corner */
  setMarkers(markers = []) {
    this.markers = markers;
    this._renderMarkers();
  }

  /** Move a piece without asking the caller, e.g. to replay the opponent's reply. */
  playMove(from, to, fenAfter, { check = null } = {}) {
    this.setPosition(fenAfter, { lastMove: { from, to }, check });
  }

  /** The square under a pointer event, or null outside the board. */
  squareAt(e) {
    return this._squareFromEvent(e);
  }

  destroy() {
    this._cancelInteraction();
    this.el.replaceChildren();
  }

  // --- building ---------------------------------------------------------------

  _build() {
    this.el.classList.add("mm-board-wrap");
    this.root = document.createElement("div");
    this.root.className = "mm-board";
    this.squaresEl = document.createElement("div");
    this.squaresEl.className = "mm-squares";
    for (let i = 0; i < 64; i += 1) {
      const sq = document.createElement("div");
      this.squaresEl.append(sq);
    }
    this.coordsEl = document.createElement("div");
    this.coordsEl.className = "mm-coords";
    this.piecesEl = document.createElement("div");
    this.piecesEl.className = "mm-pieces";
    this.markersEl = document.createElement("div");
    this.markersEl.className = "mm-markers";
    this.arrowsEl = document.createElementNS(SVG_NS, "svg");
    this.arrowsEl.setAttribute("class", "mm-arrows");
    this.arrowsEl.setAttribute("viewBox", "0 0 8 8");
    this.promoEl = document.createElement("div");
    this.promoEl.className = "mm-promo";
    this.promoEl.hidden = true;
    this.root.append(
      this.squaresEl,
      this.coordsEl,
      this.piecesEl,
      this.arrowsEl,
      this.markersEl,
      this.promoEl,
    );
    this.el.replaceChildren(this.root);

    this.root.addEventListener("pointerdown", (e) => this._onPointerDown(e));
    this.root.addEventListener("contextmenu", (e) => e.preventDefault());
    this._onPointerMove = (e) => this._dragMove(e);
    this._onPointerUp = (e) => this._dragEnd(e);
    this._renderCoordinates();
    this._renderSquares();
  }

  // Visual (col, row) from the top-left corner for a square.
  _visual(square) {
    const [f, r] = squareCoords(square);
    return this.orientation === "white" ? [f, 7 - r] : [7 - f, r];
  }

  _squareAtVisual(col, row) {
    if (col < 0 || col > 7 || row < 0 || row > 7) return null;
    return this.orientation === "white" ? squareName(col, 7 - row) : squareName(7 - col, row);
  }

  _squareFromEvent(e) {
    const rect = this.root.getBoundingClientRect();
    const col = Math.floor(((e.clientX - rect.left) / rect.width) * 8);
    const row = Math.floor(((e.clientY - rect.top) / rect.height) * 8);
    return this._squareAtVisual(col, row);
  }

  _place(pieceEl, square) {
    const [col, row] = this._visual(square);
    pieceEl.style.transform = `translate(${col * 100}%, ${row * 100}%)`;
    pieceEl.dataset.square = square;
  }

  _makePiece(code) {
    const pieceEl = document.createElement("div");
    pieceEl.className = "mm-piece";
    pieceEl.dataset.piece = code;
    pieceEl.style.backgroundImage = `url("${PIECE_URL}${code}.svg")`;
    return pieceEl;
  }

  _syncPieces(next, move) {
    const old = this.pieceEls;
    const fresh = new Map();
    // Slide the moved piece so the move is easy to follow.
    if (move && old.has(move.from)) {
      const moving = old.get(move.from);
      old.delete(move.from);
      const code = next.get(move.to);
      if (code) {
        if (old.has(move.to)) {
          old.get(move.to).remove();
          old.delete(move.to);
        }
        moving.dataset.piece = code;
        moving.style.backgroundImage = `url("${PIECE_URL}${code}.svg")`;
        moving.classList.add("mm-animate");
        this._place(moving, move.to);
        setTimeout(() => moving.classList.remove("mm-animate"), 220);
        fresh.set(move.to, moving);
      } else {
        moving.remove();
      }
    }
    for (const [sq, code] of next) {
      if (fresh.has(sq)) continue;
      const existing = old.get(sq);
      if (existing && existing.dataset.piece === code) {
        fresh.set(sq, existing);
        old.delete(sq);
        continue;
      }
      const pieceEl = this._makePiece(code);
      this._place(pieceEl, sq);
      this.piecesEl.append(pieceEl);
      fresh.set(sq, pieceEl);
    }
    for (const pieceEl of old.values()) pieceEl.remove();
    this.pieceEls = fresh;
  }

  // --- rendering ----------------------------------------------------------------

  _renderCoordinates() {
    this.coordsEl.replaceChildren();
    if (!this.showCoordinates) return;
    for (let i = 0; i < 8; i += 1) {
      const file = document.createElement("span");
      file.className = `mm-coord mm-file ${i % 2 === 0 ? "on-dark" : "on-light"}`;
      file.style.left = `${i * 12.5}%`;
      file.textContent = this.orientation === "white" ? FILES[i] : FILES[7 - i];
      const rank = document.createElement("span");
      rank.className = `mm-coord mm-rank ${i % 2 === 0 ? "on-light" : "on-dark"}`;
      rank.style.top = `${i * 12.5}%`;
      rank.textContent = this.orientation === "white" ? 8 - i : i + 1;
      this.coordsEl.append(file, rank);
    }
  }

  _renderSquares() {
    const targets = new Set(this.selected ? this.dests.get(this.selected) || [] : []);
    const children = this.squaresEl.children;
    for (let row = 0; row < 8; row += 1) {
      for (let col = 0; col < 8; col += 1) {
        const sq = this._squareAtVisual(col, row);
        const cell = children[row * 8 + col];
        const classes = ["mm-sq", (col + row) % 2 === 0 ? "light" : "dark"];
        if (this.lastMove && (sq === this.lastMove.from || sq === this.lastMove.to)) {
          classes.push("last");
        }
        if (sq === this.selected) classes.push("selected");
        if (sq === this.check) classes.push("check");
        if (targets.has(sq)) classes.push(this.pieces.has(sq) ? "capture" : "target");
        cell.className = classes.join(" ");
        cell.dataset.square = sq;
      }
    }
  }

  _renderArrows() {
    this.arrowsEl.replaceChildren();
    const defs = document.createElementNS(SVG_NS, "defs");
    const kinds = new Set(this.arrows.map((a) => a.kind || "best"));
    for (const kind of kinds) {
      const marker = document.createElementNS(SVG_NS, "marker");
      marker.setAttribute("id", `mm-head-${kind}`);
      marker.setAttribute("class", `mm-arrow-head ${kind}`);
      marker.setAttribute("viewBox", "0 0 10 10");
      marker.setAttribute("refX", "5");
      marker.setAttribute("refY", "5");
      marker.setAttribute("markerWidth", "3");
      marker.setAttribute("markerHeight", "3");
      marker.setAttribute("orient", "auto");
      const path = document.createElementNS(SVG_NS, "path");
      path.setAttribute("d", "M0,0 L10,5 L0,10 z");
      marker.append(path);
      defs.append(marker);
    }
    this.arrowsEl.append(defs);
    for (const a of this.arrows) {
      const kind = a.kind || "best";
      const [c1, r1] = this._visual(a.from);
      const [c2, r2] = this._visual(a.to);
      const x1 = c1 + 0.5;
      const y1 = r1 + 0.5;
      const x2 = c2 + 0.5;
      const y2 = r2 + 0.5;
      // Stop short of the centre so the head does not cover the piece.
      const len = Math.hypot(x2 - x1, y2 - y1);
      const shorten = Math.min(0.35, len / 2);
      const line = document.createElementNS(SVG_NS, "line");
      line.setAttribute("x1", x1);
      line.setAttribute("y1", y1);
      line.setAttribute("x2", x2 - ((x2 - x1) / len) * shorten);
      line.setAttribute("y2", y2 - ((y2 - y1) / len) * shorten);
      line.setAttribute("class", `mm-arrow ${kind}`);
      line.setAttribute("marker-end", `url(#mm-head-${kind})`);
      this.arrowsEl.append(line);
    }
  }

  _renderMarkers() {
    this.markersEl.replaceChildren();
    for (const m of this.markers) {
      const [col, row] = this._visual(m.square);
      const badge = document.createElement("span");
      badge.className = `mm-marker ${m.kind || ""}`;
      badge.style.left = `${(col + 1) * 12.5}%`;
      badge.style.top = `${row * 12.5}%`;
      badge.textContent = m.text;
      if (m.title) badge.title = m.title;
      this.markersEl.append(badge);
    }
  }

  // --- interaction --------------------------------------------------------------

  _canMoveFrom(square) {
    const code = this.pieces.get(square);
    return Boolean(this.movable && code && code[0] === this.movable && this.dests.has(square));
  }

  _onPointerDown(e) {
    if (e.button !== 0 || this.promotionPending) return;
    const square = this._squareFromEvent(e);
    if (!square) return;

    // Second click of click-to-move.
    if (this.selected && square !== this.selected && !this._canMoveFrom(square)) {
      this._tryMove(this.selected, square);
      return;
    }
    if (!this._canMoveFrom(square)) {
      this._select(null);
      return;
    }
    e.preventDefault();
    const wasSelected = this.selected === square;
    this._select(square);
    const pieceEl = this.pieceEls.get(square);
    const rect = this.root.getBoundingClientRect();
    this.drag = {
      from: square,
      pieceEl,
      wasSelected,
      startX: e.clientX,
      startY: e.clientY,
      size: rect.width / 8,
      moved: false,
    };
    this.root.setPointerCapture(e.pointerId);
    this.root.addEventListener("pointermove", this._onPointerMove);
    this.root.addEventListener("pointerup", this._onPointerUp);
    this.root.addEventListener("pointercancel", this._onPointerUp);
  }

  _dragMove(e) {
    const d = this.drag;
    if (!d) return;
    if (!d.moved && Math.hypot(e.clientX - d.startX, e.clientY - d.startY) < 4) return;
    d.moved = true;
    const rect = this.root.getBoundingClientRect();
    d.pieceEl.classList.add("dragging");
    const x = e.clientX - rect.left - d.size / 2;
    const y = e.clientY - rect.top - d.size / 2;
    d.pieceEl.style.transform = `translate(${x}px, ${y}px)`;
    const over = this._squareFromEvent(e);
    for (const cell of this.squaresEl.children) {
      cell.classList.toggle("hover", cell.dataset.square === over);
    }
  }

  _dragEnd(e) {
    const d = this.drag;
    this._stopDragListeners(e);
    if (!d) return;
    this.drag = null;
    d.pieceEl.classList.remove("dragging");
    for (const cell of this.squaresEl.children) cell.classList.remove("hover");
    const target = this._squareFromEvent(e);
    if (!d.moved) {
      // A plain click: clicking the selected piece again deselects it.
      if (d.wasSelected) this._select(null);
      return;
    }
    this._place(d.pieceEl, d.from);
    if (target && target !== d.from) this._tryMove(d.from, target);
  }

  _stopDragListeners(e) {
    if (e && this.root.hasPointerCapture?.(e.pointerId)) {
      this.root.releasePointerCapture(e.pointerId);
    }
    this.root.removeEventListener("pointermove", this._onPointerMove);
    this.root.removeEventListener("pointerup", this._onPointerUp);
    this.root.removeEventListener("pointercancel", this._onPointerUp);
  }

  _select(square) {
    this.selected = square;
    this._renderSquares();
  }

  _tryMove(from, to) {
    const legal = (this.dests.get(from) || []).includes(to);
    this._select(null);
    if (!legal) return;
    const code = this.pieces.get(from);
    const lastRank = to[1] === "8" || to[1] === "1";
    if (code && code[1] === "P" && lastRank) {
      this._askPromotion(from, to, code[0]);
      return;
    }
    this.onMove({ from, to });
  }

  _askPromotion(from, to, color) {
    this.promotionPending = { from, to };
    this.promoEl.replaceChildren();
    const [col, row] = this._visual(to);
    const box = document.createElement("div");
    box.className = "mm-promo-box";
    box.style.left = `${col * 12.5}%`;
    // Open towards the centre of the board.
    const down = row === 0;
    box.style.top = down ? "0" : "";
    box.style.bottom = down ? "" : "0";
    for (const p of ["Q", "N", "R", "B"]) {
      const choice = document.createElement("button");
      choice.type = "button";
      choice.className = "mm-promo-choice";
      choice.style.backgroundImage = `url("${PIECE_URL}${color}${p}.svg")`;
      choice.setAttribute("aria-label", p);
      choice.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this._closePromotion();
        this.onMove({ from, to, promotion: p.toLowerCase() });
      });
      box.append(choice);
    }
    this.promoEl.append(box);
    this.promoEl.hidden = false;
    this.promoEl.onpointerdown = (ev) => {
      if (ev.target === this.promoEl) {
        ev.stopPropagation();
        this._closePromotion();
      }
    };
  }

  _closePromotion() {
    this.promotionPending = null;
    this.promoEl.hidden = true;
    this.promoEl.replaceChildren();
  }

  _cancelInteraction() {
    if (this.drag) {
      this.drag.pieceEl.classList.remove("dragging");
      this._place(this.drag.pieceEl, this.drag.from);
      this.drag = null;
      this._stopDragListeners(null);
    }
    this.selected = null;
    if (this.promotionPending) this._closePromotion();
  }
}
