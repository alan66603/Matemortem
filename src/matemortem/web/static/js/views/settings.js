import { api } from "../api.js";
import { h } from "../dom.js";
import { LANGUAGES, language, setLanguage, t } from "../i18n.js";
import { appState } from "../state.js";

export function settingsView() {
  const fields = {};
  const msg = h("span", { class: "mm-muted" });
  const engineInfo = h("p", { class: "mm-muted" });

  function field(key, hintKey, type = "text") {
    fields[key] = h("input", { type, id: `set-${key}`, autocomplete: "off" });
    return h(
      "label",
      { class: "mm-field", for: `set-${key}` },
      h("span", {}, t(`settings.${key}`)),
      fields[key],
      hintKey ? h("small", { class: "mm-muted" }, t(hintKey)) : null,
    );
  }

  const langSel = h(
    "select",
    { id: "set-language" },
    Object.entries(LANGUAGES).map(([code, name]) =>
      h("option", { value: code, selected: code === language() }, name),
    ),
  );

  async function load() {
    const s = await api.get("/api/settings");
    for (const key of ["username", "contact", "stockfish"]) fields[key].value = s[key] || "";
    const w = appState.status?.worker;
    if (w?.error) {
      engineInfo.className = "mm-error";
      engineInfo.textContent = t("settings.engine_missing");
    } else if (w?.engine) {
      engineInfo.className = "mm-muted";
      engineInfo.textContent = t("settings.engine_ok", { name: w.engine });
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
      msg.textContent = t("settings.saved");
    } catch (err) {
      msg.textContent = t("common.error", { msg: err.message });
    }
  }

  const el = h(
    "form",
    { class: "mm-panel mm-settings mm-stack", onsubmit: save },
    h("h1", {}, t("settings.title")),
    field("username", "settings.username_hint"),
    field("contact", "settings.contact_hint"),
    field("stockfish", "settings.stockfish_hint"),
    engineInfo,
    h("label", { class: "mm-field", for: "set-language" }, h("span", {}, t("settings.language")), langSel),
    h("div", { class: "mm-row" }, h("button", { class: "mm-btn primary", type: "submit" }, t("settings.save")), msg),
  );
  load();
  return { el };
}
