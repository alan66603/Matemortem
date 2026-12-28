// Light, dark or follow the system. A classic script in <head> so the theme
// is set before the page paints and never flashes the wrong one.
(function () {
  var media = window.matchMedia("(prefers-color-scheme: dark)");
  function apply() {
    var pref = localStorage.getItem("mm-theme") || "auto";
    var dark = pref === "dark" || (pref === "auto" && media.matches);
    document.documentElement.setAttribute("data-bs-theme", dark ? "dark" : "light");
  }
  apply();
  media.addEventListener("change", apply);
  window.mmSetTheme = function (pref) {
    localStorage.setItem("mm-theme", pref);
    apply();
  };
})();

// If the app's modules fail to load (say a stale cache after an update),
// say so instead of leaving a blank page.
window.addEventListener("load", function () {
  setTimeout(function () {
    var app = document.getElementById("app");
    if (!app || app.children.length) return;
    app.innerHTML =
      '<div class="container py-5"><div class="alert alert-warning">' +
      "<strong>Matemortem 沒有載入成功。</strong> 請按 Ctrl+F5（Mac：Cmd+Shift+R）強制重新整理。<br>" +
      "Matemortem did not load. Press Ctrl+F5 (Mac: Cmd+Shift+R) to reload without the cache." +
      "</div></div>";
  }, 4000);
});
