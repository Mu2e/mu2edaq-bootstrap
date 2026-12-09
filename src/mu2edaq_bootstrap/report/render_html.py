"""HTML output: one self-contained file (DESIGN C.2).

- **Self-contained.** The CSS (``share/report/report.css``) and the script (``share/report/report.js``) are
  inlined; no element loads anything (no ``src``/``href`` to another document, no fonts, no images), and a
  Content-Security-Policy ``default-src 'none'`` forbids any load even if one slipped in. URL schemes are removed
  from every displayed value (``https://github.com/...`` is shown as ``github.com/...``), so the file contains no
  external URL at all.
- **Server-side rendered.** Every section (summary, matrix, issues, coverage, targets, hosts, domains, changes,
  warnings) is plain HTML; without JavaScript nothing is missing. The script only adds the theme toggle, the
  target filter and column sorting.
- **Light and dark themes** from ``prefers-color-scheme``, overridable with the toggle (remembered in a cookie,
  or ``localStorage`` where cookies do not work, such as ``file://``).

The input is the redacted report document; every value is HTML-escaped.
"""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any, Iterable, List, Mapping, Optional, Sequence

from .model import SYMBOL_LEGEND

__all__ = ["render", "strip_schemes"]

_SHARE = Path(__file__).resolve().parents[3] / "share" / "report"
_SCHEME_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://")
_SYMBOL_CLASS = {".": "s-ok", "u": "s-u", "d": "s-d", "x": "s-x", "~": "s-jump", "N": "s-N", "-": "s-absent"}
_CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"


def strip_schemes(text: str) -> str:
    """Remove ``scheme://`` prefixes so a value never forms a URL (``https://a/b`` -> ``a/b``)."""
    return _SCHEME_RE.sub("", text)


def _e(value: Any) -> str:
    """Escape a value for HTML text or attribute context, after removing URL schemes."""
    if value is None:
        return ""
    if isinstance(value, bool):
        value = "yes" if value else "no"
    return html.escape(strip_schemes(str(value)), quote=True)


def _asset(name: str) -> str:
    text = (_SHARE / name).read_text(encoding="utf-8")
    # an inlined asset must not be able to close its element early
    return text.replace("</", "<\\/")


def _sym(symbol: Optional[str]) -> str:
    if not symbol:
        return '<td class="cell"></td>'
    label = dict(SYMBOL_LEGEND).get(symbol, symbol)
    return '<td class="cell %s" title="%s">%s</td>' % (_SYMBOL_CLASS.get(symbol, ""), _e(label), _e(symbol))


def _sev(severity: str) -> str:
    return '<span class="sev sev-%s">%s</span>' % (_e(severity), _e(severity))


def _table(headers: Sequence[str], rows: Iterable[str], table_id: str = "", sortable: bool = True) -> str:
    attrs = ' id="%s"' % table_id if table_id else ""
    cls = ' class="sortable"' if sortable else ""
    head = "".join("<th>%s</th>" % _e(h) for h in headers)
    body = "\n".join(rows)
    return '<div class="wrap"><table%s%s><thead><tr>%s</tr></thead><tbody>\n%s\n</tbody></table></div>' % (
        attrs, cls, head, body)


def render(doc: Mapping[str, Any]) -> str:
    """The HTML report for a (redacted) report document."""
    run, summary = doc["run"], doc["summary"]
    parts: List[str] = []
    title = "mu2edaq-dotfiles fleet report %s" % run["id"]
    parts.append("<!DOCTYPE html>")
    parts.append('<html lang="en">')
    parts.append("<head>")
    parts.append('<meta charset="utf-8">')
    parts.append('<meta http-equiv="Content-Security-Policy" content="%s">' % _CSP)
    parts.append('<meta name="viewport" content="width=device-width, initial-scale=1">')
    parts.append('<meta name="generator" content="mu2edaq-dotfiles-report %s">' % _e(run.get("tool_version")))
    parts.append("<title>%s</title>" % _e(title))
    parts.append("<style>\n%s</style>" % _asset("report.css"))
    parts.append("</head>")
    parts.append("<body>")
    parts.append("<header><div><h1>mu2edaq-dotfiles fleet report</h1>")
    parts.append('<div class="meta">run <code>%s</code> &middot; %s &middot; mode %s &middot; access %s &middot; '
                 'checks %s &middot; fail-on %s &middot; exit %s</div></div>'
                 % (_e(run["id"]), _e(run.get("finished_at")), _e(run["mode"]), _e(run["access"]),
                    _e(", ".join(run.get("checks") or []) or "-"), _e(run["fail_on"]), _e(summary["exit_code"])))
    parts.append('<button id="theme-toggle" type="button" hidden>Toggle theme</button></header>')
    parts.append('<noscript><p class="note">JavaScript is off: filtering, sorting and the theme toggle are '
                 "unavailable; every table below is complete.</p></noscript>")
    parts.append(_cards(doc))
    parts.append(_repo(doc))
    parts.append(_matrix(summary["matrix"]))
    parts.append(_issues(summary["issues"]))
    parts.append(_incomplete(summary["incomplete_targets"]))
    parts.append(_targets(doc["targets"]))
    parts.append(_hosts(doc["hosts"]))
    parts.append(_domains(doc["domains"], summary["inconsistent_domains"]))
    if summary.get("changes"):
        parts.append(_changes(summary["changes"]))
    if run.get("warnings"):
        parts.append("<h2>Run warnings</h2><ul>%s</ul>" % "".join("<li>%s</li>" % _e(w) for w in run["warnings"]))
    parts.append('<footer>Schema <code>%s</code> &middot; generated by mu2edaq-dotfiles-report %s &middot; '
                 "self-contained file: nothing is loaded from anywhere.</footer>"
                 % (_e(doc["schema"]), _e(run.get("tool_version"))))
    parts.append("<script>\n%s</script>" % _asset("report.js"))
    parts.append("</body>")
    parts.append("</html>")
    return "\n".join(parts) + "\n"


def _cards(doc: Mapping[str, Any]) -> str:
    s = doc["summary"]
    sev = s["by_severity"]
    cards = [
        ("", s["targets"], "targets selected"),
        ("", s["collected"], "collected"),
        ("", s["absent"], "accounts absent"),
        ("err" if s["incomplete"] else "", s["incomplete"], "incomplete"),
        ("", "%d / %d" % (s["hosts_reached"], s["hosts"]), "hosts reached"),
        ("err" if sev["error"] else "", sev["error"], "errors"),
        ("warn" if sev["warn"] else "", sev["warn"], "warnings"),
        ("info" if sev["info"] else "", sev["info"], "info"),
        ("", s["drift"], "targets with drift"),
        ("", "%d" % s["at_latest"], "at latest %s" % (s.get("latest") or "(unknown)")),
    ]
    items = "".join('<div class="card %s"><div class="n">%s</div><div class="l">%s</div></div>'
                    % (cls, _e(n), _e(label)) for cls, n, label in cards)
    versions = ", ".join("%s &times;%d" % (_e(v), n) for v, n in s["versions"].items()) or "-"
    return '<section class="cards">%s</section><p class="meta">versions: %s</p>' % (items, versions)


def _repo(doc: Mapping[str, Any]) -> str:
    repo = doc.get("repo") or {}
    latest = repo.get("latest") or {}
    inv = doc.get("inventory") or {}
    rows = [
        "<tr><td>release repository</td><td class=\"mono\">%s</td></tr>" % _e(repo.get("url")),
        "<tr><td>latest release</td><td class=\"mono\">%s</td></tr>"
        % (_e("%s %s" % (latest.get("tag"), str(latest.get("commit") or "")[:12])) if latest
           else _e(repo.get("error") or "unknown")),
        "<tr><td>inventory</td><td class=\"mono\">%s (%s hosts, sha256 %s)</td></tr>"
        % (_e(inv.get("source")), _e(inv.get("hosts")), _e(str(inv.get("sha256") or "")[:12])),
    ]
    return "<h2>Release and inventory</h2>" + _table(["item", "value"], rows, sortable=False)


def _matrix(mat: Mapping[str, Any]) -> str:
    accounts = list(mat["accounts"])
    legend = "".join('<span><b class="%s">%s</b>%s</span>' % (_SYMBOL_CLASS[s], _e(s), _e(label))
                     for s, label in SYMBOL_LEGEND)
    if not accounts:
        return '<h2>Group &times; account matrix</h2><p class="legend">%s</p><p>No targets.</p>' % legend
    head = "<th>group</th>" + "".join('<th class="acct">%s</th>' % _e(a) for a in accounts)
    rows = []
    for row in mat["rows"]:
        cells = "".join(_sym(row["cells"].get(a)) for a in accounts)
        rows.append("<tr><th>%s</th>%s</tr>" % (_e(row["group"]), cells))
    return ('<h2>Group &times; account matrix</h2><p class="legend">%s</p>'
            '<div class="wrap"><table class="matrix"><thead><tr>%s</tr></thead><tbody>\n%s\n</tbody></table></div>'
            % (legend, head, "\n".join(rows)))


def _issues(issues: Sequence[Mapping[str, Any]]) -> str:
    if not issues:
        return "<h2>Issues</h2><p>None.</p>"
    rows = []
    for item in issues:
        rows.append('<tr><td data-sort="%d">%s</td><td class="mono">%s</td><td>%s</td><td>%s</td>'
                    '<td class="mono">%s</td><td class="hint">%s</td></tr>'
                    % ({"error": 0, "warn": 1, "info": 2}.get(item["severity"], 3), _sev(item["severity"]),
                       _e(item["code"]), _e(item["count"]), _e(item["hosts"]),
                       "<br>".join(_e(x) for x in item["examples"]), _e(item["hint"])))
    return "<h2>Issues</h2>" + _table(["severity", "code", "targets", "hosts", "examples", "hint"], rows)


def _incomplete(items: Sequence[Mapping[str, Any]]) -> str:
    if not items:
        return "<h2>Coverage</h2><p>Every selected target was collected or is known to be absent.</p>"
    rows = ['<tr><td class="mono">%s</td><td>%s</td><td>%s</td></tr>' % (_e(i["key"]), _e(i["reach"]), _e(i["detail"]))
            for i in items]
    return "<h2>Incomplete coverage (%d)</h2>" % len(items) + _table(["target", "reach", "detail"], rows)


def _target_version(t: Mapping[str, Any]) -> str:
    dot = t.get("dotfiles")
    if not isinstance(dot, dict):
        return ""
    if not dot.get("installed"):
        return "not installed"
    return dot.get("version") or "?"


def _targets(targets: Sequence[Mapping[str, Any]]) -> str:
    rows = []
    for t in targets:
        issues = t.get("issues") or []
        if issues:
            items = "".join("<li>%s <code>%s</code> %s</li>" % (_sev(i["severity"]), _e(i["code"]), _e(i["detail"]))
                            for i in issues)
            cell = "<details><summary>%d issue(s)</summary><ul class=\"issues\">%s</ul></details>" % (len(issues), items)
        else:
            cell = ""
        text = " ".join([t["key"], str(t.get("host_class") or ""), " ".join(t.get("groups") or []), t["reach"],
                         _target_version(t), " ".join(i["code"] for i in issues)]).lower()
        rank = {"error": 0, "warn": 1, "info": 2, "ok": 3}.get(t["severity"], 4)
        rows.append('<tr data-severity="%s" data-symbol="%s" data-text="%s"><td class="mono">%s</td><td>%s</td>'
                    '<td>%s</td>%s<td>%s</td><td data-sort="%d">%s</td><td>%s</td><td class="mono">%s</td></tr>'
                    % (_e(t["severity"]), _e(t["symbol"]), _e(text), _e(t["key"]), _e(t.get("host_class")),
                       _e(t["reach"]), _sym(t["symbol"]), _e(_target_version(t)), rank, _sev(t["severity"]), cell,
                       _e(t.get("domain"))))
    options = "".join('<option value="%s">%s</option>' % (_e(s), _e(s)) for s in ("error", "warn", "info", "ok"))
    sym_options = "".join('<option value="%s">%s %s</option>' % (_e(s), _e(s), _e(label)) for s, label in SYMBOL_LEGEND)
    controls = ('<div class="controls" id="target-controls" hidden><input id="filter-text" type="search" '
                'placeholder="filter: host, account, class, group, code" size="40">'
                '<select id="filter-severity"><option value="">any severity</option>%s</select>'
                '<select id="filter-symbol"><option value="">any state</option>%s</select>'
                '<span id="filter-count" class="meta"></span></div>' % (options, sym_options))
    return ("<h2>Targets (%d)</h2>" % len(targets) + controls +
            _table(["target", "class", "reach", "state", "version", "severity", "issues", "domain"], rows,
                   table_id="targets"))


def _hosts(hosts: Sequence[Mapping[str, Any]]) -> str:
    rows = []
    for h in hosts:
        tools = ", ".join("%s %s" % (k, v) for k, v in (h.get("tools") or {}).items() if v) or ""
        vault = h.get("vault") or {}
        vault_state = vault.get("health")
        if vault_state and vault.get("reason"):
            vault_state = "%s (%s)" % (vault_state, vault["reason"])
        rows.append('<tr><td class="mono">%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>'
                    '<td>%s</td><td class="mono">%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>'
                    % (_e(h["fqdn"]), _e(h.get("class")), _e(", ".join(h.get("groups") or [])),
                       _e(("%s@%s" % (h.get("jump_user") or "", h["jump"])) if h.get("jump") else ""),
                       _e(h["reach"]), _e(h.get("via")), _e(h.get("os")), _e(tools),
                       _e(vault_state), _e(h.get("github")), _e(", ".join(h.get("accounts_seen") or [])),
                       _e(", ".join(h.get("accounts_absent") or []))))
    return "<h2>Hosts (%d)</h2>" % len(hosts) + _table(
        ["host", "class", "groups", "jump", "reach", "via", "os", "tools", "vault", "github", "accounts seen",
         "absent"], rows)


def _domains(domains: Sequence[Mapping[str, Any]], inconsistent: Sequence[str]) -> str:
    if not domains:
        return "<h2>Home domains</h2><p>No collected home.</p>"
    rows = []
    for d in domains:
        rows.append('<tr><td class="mono">%s</td><td>%s</td><td>%s</td><td class="mono">%s</td><td>%s</td>'
                    '<td class="mono">%s</td><td>%s</td><td>%s</td></tr>'
                    % (_e(d["id"]), _e(d["kind"]), _e(d["account"]), _e(d.get("home_path")), _e(d.get("primary")),
                       "<br>".join(_e(m) for m in d["members"]), _e(", ".join(d["versions"])),
                       _e("yes" if d["consistent"] else "NO")))
    note = ""
    if inconsistent:
        note = '<p class="note">%d inconsistent domain(s): members disagree on version, release or home-id.</p>' % (
            len(inconsistent))
    return "<h2>Home domains (%d)</h2>" % len(domains) + note + _table(
        ["domain", "kind", "account", "home", "primary", "members", "versions", "consistent"], rows)


def _changes(changes: Mapping[str, Any]) -> str:
    rows = []
    for item in changes["changed"]:
        rows.append('<tr><td class="mono">%s</td><td>%s &rarr; %s</td><td>%s &rarr; %s</td><td>%s</td><td>%s</td></tr>'
                    % (_e(item["key"]), _e(item["version"][0]), _e(item["version"][1]), _e(item["symbol"][0]),
                       _e(item["symbol"][1]), _e(", ".join(item["new_issues"])),
                       _e(", ".join(item["resolved_issues"]))))
    for key in changes["added"]:
        rows.append('<tr><td class="mono">%s</td><td colspan="4">added</td></tr>' % _e(key))
    for key in changes["removed"]:
        rows.append('<tr><td class="mono">%s</td><td colspan="4">removed</td></tr>' % _e(key))
    head = "<h2>Changes since run %s</h2><p class=\"meta\">%d changed, %d added, %d removed, %d unchanged</p>" % (
        _e(changes.get("against") or "?"), len(changes["changed"]), len(changes["added"]), len(changes["removed"]),
        changes["unchanged"])
    return head + _table(["target", "version", "state", "new issues", "resolved"], rows)
