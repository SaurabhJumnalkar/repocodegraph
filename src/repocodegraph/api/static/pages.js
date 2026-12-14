(function () {
  var THEME_KEY = "repocodegraph_theme";
  var btn = document.getElementById("theme-toggle");
  if (!btn) {
    return;
  }

  function syncPressed() {
    var current = document.documentElement.getAttribute("data-theme") || "light";
    btn.setAttribute("aria-pressed", current === "dark" ? "true" : "false");
  }

  syncPressed();
  btn.addEventListener("click", function () {
    var current = document.documentElement.getAttribute("data-theme") || "light";
    var next = current === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch (_err) {
      // Ignore storage errors in restricted contexts
    }
    syncPressed();
  });
})();
