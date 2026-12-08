/* mu2edaq-dotfiles-report HTML behaviour (share/report/report.js; owner: stream D).
   Inlined into the report by render_html.py. Progressive enhancement only: every table is rendered on the
   server side and stays complete without JavaScript. No network access of any kind.
   - theme toggle (light/dark), remembered in a cookie, or in localStorage where cookies are unavailable (local files);
   - filter of the targets table by text, severity and matrix symbol;
   - click a column header of a sortable table to sort it. */
(function () {
  "use strict";
  var KEY = "mu2edaq_report_theme";
  var root = document.documentElement;

  function readTheme() {
    var m = document.cookie.match(/(?:^|;\s*)mu2edaq_report_theme=(light|dark)/);
    if (m) { return m[1]; }
    try { return window.localStorage.getItem(KEY); } catch (e) { return null; }
  }
  function saveTheme(value) {
    try { document.cookie = KEY + "=" + value + ";max-age=31536000;path=/;SameSite=Lax"; } catch (e) { /* ignore */ }
    try { window.localStorage.setItem(KEY, value); } catch (e) { /* ignore */ }
  }
  function currentTheme() {
    var set = root.getAttribute("data-theme");
    if (set) { return set; }
    return (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) ? "dark" : "light";
  }
  var saved = readTheme();
  if (saved === "light" || saved === "dark") { root.setAttribute("data-theme", saved); }

  function onReady() {
    var toggle = document.getElementById("theme-toggle");
    if (toggle) {
      toggle.hidden = false;
      toggle.addEventListener("click", function () {
        var next = currentTheme() === "dark" ? "light" : "dark";
        root.setAttribute("data-theme", next);
        saveTheme(next);
      });
    }

    var text = document.getElementById("filter-text");
    var sev = document.getElementById("filter-severity");
    var sym = document.getElementById("filter-symbol");
    var count = document.getElementById("filter-count");
    var controls = document.getElementById("target-controls");
    if (controls) { controls.hidden = false; }
    function applyFilter() {
      var rows = document.querySelectorAll("#targets tbody tr");
      var needle = text ? text.value.toLowerCase() : "";
      var wantSev = sev ? sev.value : "";
      var wantSym = sym ? sym.value : "";
      var shown = 0;
      for (var i = 0; i < rows.length; i++) {
        var r = rows[i];
        var ok = (!needle || r.getAttribute("data-text").indexOf(needle) >= 0) &&
                 (!wantSev || r.getAttribute("data-severity") === wantSev) &&
                 (!wantSym || r.getAttribute("data-symbol") === wantSym);
        r.className = ok ? "" : "hidden";
        if (ok) { shown++; }
      }
      if (count) { count.textContent = shown + " of " + rows.length + " targets"; }
    }
    if (text) { text.addEventListener("input", applyFilter); }
    if (sev) { sev.addEventListener("change", applyFilter); }
    if (sym) { sym.addEventListener("change", applyFilter); }
    applyFilter();

    var headers = document.querySelectorAll("table.sortable th");
    for (var h = 0; h < headers.length; h++) {
      headers[h].className += " sortable";
      headers[h].addEventListener("click", sortBy);
    }
  }

  function cellValue(row, index) {
    var cell = row.cells[index];
    if (!cell) { return ""; }
    var v = cell.getAttribute("data-sort");
    return v !== null ? v : cell.textContent.trim().toLowerCase();
  }
  function sortBy(event) {
    var th = event.currentTarget;
    var table = th.parentNode.parentNode.parentNode;
    var body = table.tBodies[0];
    var index = Array.prototype.indexOf.call(th.parentNode.children, th);
    var asc = th.getAttribute("data-dir") !== "asc";
    th.setAttribute("data-dir", asc ? "asc" : "desc");
    var rows = Array.prototype.slice.call(body.rows);
    rows.sort(function (a, b) {
      var x = cellValue(a, index), y = cellValue(b, index);
      var nx = parseFloat(x), ny = parseFloat(y);
      var c = (!isNaN(nx) && !isNaN(ny)) ? nx - ny : (x < y ? -1 : (x > y ? 1 : 0));
      return asc ? c : -c;
    });
    for (var i = 0; i < rows.length; i++) { body.appendChild(rows[i]); }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", onReady);
  } else {
    onReady();
  }
}());
