// Helpers around chess.js: legal destinations for the board, and turning
// stored SAN lines into moves with squares.

import { Chess } from "/static/vendor/chess.js";

export { Chess };

/** Map(from -> [to]) of legal moves for the side to move. */
export function legalDests(chess) {
  const dests = new Map();
  for (const m of chess.moves({ verbose: true })) {
    if (!dests.has(m.from)) dests.set(m.from, []);
    dests.get(m.from).push(m.to);
  }
  return dests;
}

export function turnColor(chess) {
  return chess.turn(); // "w" | "b"
}

/** Square of the side-to-move's king when it is in check, else null. */
export function checkSquare(chess) {
  if (!chess.inCheck()) return null;
  const turn = chess.turn();
  for (const row of chess.board()) {
    for (const p of row) {
      if (p && p.type === "k" && p.color === turn) return p.square;
    }
  }
  return null;
}

/** Play SAN moves from `fen`; returns verbose moves, stopping at the first bad one. */
export function sanLine(fen, sans) {
  const chess = new Chess(fen);
  const out = [];
  for (const san of sans) {
    try {
      out.push(chess.move(san));
    } catch {
      break;
    }
  }
  return out;
}

/** Try a board move; returns the verbose move or null if illegal. */
export function tryMove(chess, { from, to, promotion }) {
  try {
    return chess.move({ from, to, promotion: promotion || "q" });
  } catch {
    return null;
  }
}
