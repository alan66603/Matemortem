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
