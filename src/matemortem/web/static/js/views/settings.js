import { api } from "../api.js";
import { h } from "../dom.js";
import { LANGUAGES, language, setLanguage, t } from "../i18n.js";
import { appState } from "../state.js";

const THEMES = ["auto", "light", "dark"];

export function settingsView() {
  const fields = {};
  const msg = h("span", { class: "text-body-secondary small" });
  const engineInfo = h("div", { hidden: true });

  function field(key, hintKey, type = "text") {
    fields[key] = h("input", { type, id: `set-${key}`, class: "form-control", autocomplete: "off" });
    return h(
      "div",
      {},
      h("label", { class: "form-label", for: `set-${key}` }, t(`settings.${key}`)),
      fields[key],
      hintKey ? h("div", { class: "form-text" }, t(hintKey)) : null,
    );
  }

  const langSel = h(
    "select",
    { id: "set-language", class: "form-select" },
    Object.entries(LANGUAGES).map(([code, name]) =>
      h("option", { value: code, selected: code === language() }, name),
    ),
  );

  // The theme is a property of this browser, so it is kept here, not on the server.
  const themeSel = h(
    "select",
    { id: "set-theme", class: "form-select", onchange: (e) => window.mmSetTheme(e.target.value) },
    THEMES.map((v) =>
      h("option", { value: v, selected: (localStorage.getItem("mm-theme") || "auto") === v }, t(`settings.theme.${v}`)),
    ),
  );

  async function load() {
    const s = await api.get("/api/settings");
    for (const key of ["username", "contact", "stockfish"]) fields[key].value = s[key] || "";
    const w = appState.status?.worker;
    if (w?.error) {
      engineInfo.className = "alert alert-danger py-2 mb-0 small";
      engineInfo.textContent = t("settings.engine_missing");
      engineInfo.hidden = false;
    } else if (w?.engine) {
      engineInfo.className = "alert alert-success py-2 mb-0 small";
      engineInfo.textContent = t("settings.engine_ok", { name: w.engine });
      engineInfo.hidden = false;
    }
  }

  async function save(e) {
    e.preventDefault();
    const body = {};
    for (const key of ["username", "contact", "stockfish"]) body[key] = fields[key].value.trim();
    body.language = langSel.value;
    try {
      await api.put("/api/settings", body);
      // A new Stockfish path takes effect on the next queue run.
      await api.post("/api/worker/start");
      const changed = langSel.value !== language();
      setLanguage(langSel.value);
      if (changed) {
        window.dispatchEvent(new Event("mm-rerender"));
        return;
      }
      msg.className = "text-success small";
      msg.textContent = t("settings.saved");
    } catch (err) {
      msg.className = "text-danger small";
      msg.textContent = t("common.error", { msg: err.message });
    }
  }

  const section = (titleKey, ...children) =>
    h(
      "div",
      { class: "card" },
      h("div", { class: "card-header fw-semibold" }, t(titleKey)),
      h("div", { class: "card-body d-flex flex-column gap-3" }, ...children),
    );

  const el = h(
    "form",
    { class: "mm-settings d-flex flex-column gap-3", onsubmit: save },
    h("h1", {}, t("settings.title")),
    section("settings.section.account", field("username", "settings.username_hint"), field("contact", "settings.contact_hint")),
    section("settings.section.engine", field("stockfish", "settings.stockfish_hint"), engineInfo),
    section(
      "settings.section.display",
      h("div", {}, h("label", { class: "form-label", for: "set-language" }, t("settings.language")), langSel),
      h(
        "div",
        {},
        h("label", { class: "form-label", for: "set-theme" }, t("settings.theme")),
        themeSel,
        h("div", { class: "form-text" }, t("settings.theme_hint")),
      ),
    ),
    h(
      "div",
      { class: "d-flex align-items-center gap-3" },
      h("button", { class: "btn btn-primary", type: "submit" }, t("settings.save")),
      msg,
    ),
  );
  load();
  return { el };
}
