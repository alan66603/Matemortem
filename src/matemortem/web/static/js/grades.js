// Move grades from /api/engine/grade, shared by the free board and the
// review's what-if lines: how each grade looks on the board and in text.

import { api } from "./api.js";
import { h, icon } from "./dom.js";
import { t } from "./i18n.js";

export const GRADES = ["best", "good", "inaccuracy", "mistake", "blunder"];
export const GRADE_GLYPH = { best: "★", good: "✓", inaccuracy: "?!", mistake: "?", blunder: "??" };
// Grades bad enough to draw an arrow to the better move.
export const BAD_GRADES = new Set(["inaccuracy", "mistake", "blunder"]);

/** Ask the engine about a verbose chess.js move (it carries `before`). */
export function fetchGrade(mv) {
  return api.post("/api/engine/grade", { fen: mv.before, uci: mv.from + mv.to + (mv.promotion || "") });
}

/** "12." or "12..." for the move played from `fen`. */
export function moveNumber(fen) {
  const [, turn, , , , fullmove] = fen.split(" ");
  return `${fullmove}${turn === "w" ? "." : "..."}`;
}

/** Board badge for a graded move that landed on `square`. */
export function gradeMarker(square, g) {
  return { square, text: GRADE_GLYPH[g.grade], kind: `mm-grade grade-${g.grade}`, title: t(`grade.${g.grade}`) };
}

/** Arrow to the better move, for bad grades only. */
export function bestArrow(g) {
  if (!g || !BAD_GRADES.has(g.grade) || !g.best_uci) return null;
  return { from: g.best_uci.slice(0, 2), to: g.best_uci.slice(2, 4), kind: "best" };
}

/** Glyph after a move in a move list ("good" stays plain), or null. */
export function gradeGlyph(g) {
  if (!g || g.grade === "good") return null;
  return h("span", { class: `mm-move-grade grade-${g.grade}`, title: t(`grade.${g.grade}`) }, GRADE_GLYPH[g.grade]);
}

/** "3... Nf6 ?? Blunder (win chance −52%)" and the best line under it. */
export function gradeSummary(label, g) {
  const parts = [
    `${label} ${g.san} `,
    h("span", { class: `mm-grade-name grade-${g.grade}` }, `${GRADE_GLYPH[g.grade]} ${t(`grade.${g.grade}`)}`),
  ];
  if (g.drop >= 1) parts.push(t("free.grade_drop", { drop: Math.round(g.drop) }));
  // Even a good move may not have been the best one: say which was.
  if (g.grade !== "best" && g.best_pv.length) {
    parts.push(h("br"), h("small", { class: "text-body-secondary" }, t("free.grade_best", { best: g.best_pv[0], pv: g.best_pv.join(" ") })));
  }
  return parts;
}

/** Light bulb and label for a hint button; an empty label leaves the bulb alone. */
export function hintContent(label) {
  return label ? [icon("lightbulb", "me-1"), label] : [icon("lightbulb")];
}
