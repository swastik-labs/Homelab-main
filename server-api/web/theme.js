// Runs before the page is drawn, so it never flashes in the wrong colours.
(() => {
  let t = null;
  try { t = localStorage.getItem("theme"); } catch (e) { /* private mode */ }
  document.documentElement.dataset.theme = t || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
})();
