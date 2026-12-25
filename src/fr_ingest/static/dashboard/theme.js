// Light, dark, or as the computer is set: chosen in the top bar or under Your account, kept on this computer.
// Loaded before the page is drawn, so that it never shows the other one first. app.js changes it later.
"use strict";
(() => {
  let chosen = "system";
  try { chosen = localStorage.getItem("fr-theme") || "system"; } catch { /* storage switched off: as the computer is set */ }
  const dark = chosen === "dark" || (chosen !== "light" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.documentElement.dataset.themeChoice = chosen;
})();
