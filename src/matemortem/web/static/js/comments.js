// Comments written through the MCP server (by Claude), shown with a game,
// a move or a drill. The text is shown as text, never as HTML: blank lines
// make paragraphs and lines starting with "- " or "* " make a list.

import { h, icon } from "./dom.js";
import { t } from "./i18n.js";

/** Paragraphs and bullet lists from plain text. */
export function commentBody(text) {
  const blocks = [];
  for (const chunk of text.trim().split(/\n\s*\n/)) {
    const lines = chunk.split("\n");
    if (lines.every((l) => /^\s*[-*]\s+/.test(l))) {
      blocks.push(h("ul", { class: "mb-1 ps-3" }, lines.map((l) => h("li", {}, l.replace(/^\s*[-*]\s+/, "")))));
    } else {
      // Keep single line breaks inside a paragraph.
      const parts = [];
      lines.forEach((l, i) => parts.push(...(i ? [h("br"), l] : [l])));
      blocks.push(h("p", { class: "mb-1" }, parts));
    }
  }
  return h("div", { class: "mm-comment-body" }, blocks);
}

/**
 * A comment card. `onDelete`, if given, adds a delete button; it returns a
 * promise and the card goes away when it resolves.
 */
export function commentCard(comment, { title = null, onDelete = null } = {}) {
  const card = h(
    "div",
    { class: "mm-comment" },
    h(
      "div",
      { class: "d-flex align-items-center gap-2 mb-1" },
      icon("chat-left-quote", "mm-comment-icon"),
      h("strong", { class: "flex-grow-1 small" }, title || t("comment.title", { author: authorName(comment.author) })),
      onDelete
        ? h(
            "button",
            {
              type: "button",
              class: "btn btn-sm btn-link text-body-secondary p-0 mm-comment-delete",
              title: t("comment.delete"),
              "aria-label": t("comment.delete"),
              onclick: async (e) => {
                const button = e.currentTarget; // gone once the event is over
                button.disabled = true;
                try {
                  await onDelete();
                  card.remove();
                } catch {
                  button.disabled = false;
                }
              },
            },
            icon("x-lg"),
          )
        : null,
    ),
    commentBody(comment.body),
  );
  return card;
}

function authorName(author) {
  return author === "claude" ? "Claude" : author;
}
