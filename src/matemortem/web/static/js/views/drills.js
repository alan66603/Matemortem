import { h } from "../dom.js";
import { t } from "../i18n.js";

export function drillsView() {
  return { el: h("section", { class: "mm-panel" }, t("soon")) };
}
