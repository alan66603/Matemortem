// Tiny DOM builder: h("div", {class: "x", onclick: fn}, "text", child).

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on") && typeof value === "function") {
      el.addEventListener(key.slice(2), value);
    } else if (key === "class") {
      el.className = value;
    } else if (key === "dataset") {
      Object.assign(el.dataset, value);
    } else if (value === true) {
      el.setAttribute(key, "");
    } else {
      el.setAttribute(key, value);
    }
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

/** A Bootstrap Icons glyph, e.g. icon("star-fill"). Decorative: label the button instead. */
export function icon(name, extra = "") {
  return h("i", { class: `bi bi-${name} ${extra}`.trim(), "aria-hidden": "true" });
}

export function clear(el) {
  el.replaceChildren();
  return el;
}
