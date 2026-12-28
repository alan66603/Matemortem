// Bootstrap pieces built from code: a confirmation dialog and toasts.

import { h } from "./dom.js";
import { t } from "./i18n.js";

/** Ask a yes/no question in a modal. Resolves true if confirmed. */
export function confirmDialog({ title, body, ok, danger = false }) {
  return new Promise((resolve) => {
    let answer = false;
    const okBtn = h(
      "button",
      { type: "button", class: `btn ${danger ? "btn-danger" : "btn-primary"} mm-confirm-ok` },
      ok,
    );
    const el = h(
      "div",
      { class: "modal fade", tabindex: "-1", "aria-hidden": "true" },
      h(
        "div",
        { class: "modal-dialog modal-dialog-centered" },
        h(
          "div",
          { class: "modal-content" },
          h(
            "div",
            { class: "modal-header" },
            h("h2", { class: "modal-title fs-5" }, title),
            h("button", { type: "button", class: "btn-close", "data-bs-dismiss": "modal", "aria-label": t("common.cancel") }),
          ),
          h("div", { class: "modal-body" }, body),
          h(
            "div",
            { class: "modal-footer" },
            h("button", { type: "button", class: "btn btn-outline-secondary", "data-bs-dismiss": "modal" }, t("common.cancel")),
            okBtn,
          ),
        ),
      ),
    );
    document.body.append(el);
    const modal = new window.bootstrap.Modal(el);
    okBtn.addEventListener("click", () => {
      answer = true;
      modal.hide();
    });
    el.addEventListener("shown.bs.modal", () => okBtn.focus());
    el.addEventListener("hidden.bs.modal", () => {
      modal.dispose();
      el.remove();
      resolve(answer);
    });
    modal.show();
  });
}

let toastBox = null;

/** A short message in the corner. kind: "info", "success" or "danger". */
export function toast(text, kind = "info") {
  if (!toastBox) {
    toastBox = h("div", { class: "toast-container position-fixed bottom-0 end-0 p-3 mm-toasts" });
    document.body.append(toastBox);
  }
  const bg = { success: "text-bg-success", danger: "text-bg-danger" }[kind] || "mm-toast-info";
  const el = h(
    "div",
    { class: `toast align-items-center border-0 ${bg}`, role: kind === "danger" ? "alert" : "status", "aria-live": "polite", "aria-atomic": "true" },
    h(
      "div",
      { class: "d-flex" },
      h("div", { class: "toast-body" }, text),
      h("button", { type: "button", class: "btn-close btn-close-white me-2 m-auto", "data-bs-dismiss": "toast", "aria-label": t("common.close") }),
    ),
  );
  toastBox.append(el);
  const tst = new window.bootstrap.Toast(el, { delay: 6000 });
  el.addEventListener("hidden.bs.toast", () => el.remove());
  tst.show();
}
