#!/usr/bin/env python3
"""Render the mu2edaq-bootstrap rollout tracker.

Reads docs/rollout/tracker.yaml (the single source), validates it against the schema
below, and writes two generated files:

  docs/rollout/ROLLOUT-TRACKER.html   one self-contained, accessible page (inline CSS,
                                      light/dark via prefers-color-scheme, no JavaScript,
                                      no external URLs)
  docs/rollout/compat-matrix.md       the compatibility and OS x tools matrices

Output is a pure function of the YAML (no clock, no environment), so it is deterministic.

Exit codes: 0 ok; 1 --check found stale output; 2 usage error or invalid tracker.
Python 3.9, standard library plus PyYAML.
"""

import argparse
import datetime
import html
import os
import re
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_YAML = "docs/rollout/tracker.yaml"
DEFAULT_HTML = "docs/rollout/ROLLOUT-TRACKER.html"
DEFAULT_MD = "docs/rollout/compat-matrix.md"
SCHEMA_ID = "mu2edaq-bootstrap/tracker/1"

# The only status values a tracker may use, each mapped to a chip tone.
STATUS_TONES = {
    "done": "ok",
    "pass": "ok",
    "confirmed": "ok",
    "closed": "ok",
    "mitigated": "ok",
    "in-progress": "active",
    "partial": "active",
    "pending": "idle",
    "open": "idle",
    "default": "warn",
    "skipped": "warn",
    "excluded": "muted",
    "n/a": "muted",
    "blocked": "bad",
    "fail": "bad",
}
# Words in the OS x tools table that are shown as chips rather than as version text.
TOOL_WORDS = {"present": "ok", "absent": "bad", "unknown": "muted"}

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")


# --------------------------------------------------------------------------------------
# Schema
#
# Spec language: "str" (non-empty string), "str?" (string or null), "date", "status",
# "id", ("list", spec), ("list+", spec) (non-empty), and dicts for mappings, where a key
# ending in "?" is optional. Unknown mapping keys are errors (this catches YAML flow
# mappings that a stray comma split into extra keys).
# --------------------------------------------------------------------------------------

STRLIST = ("list", "str")
IDLIST = ("list", "id")

SCHEMA = {
    "schema": "str",
    "project": {
        "name": "str",
        "repo": "str",
        "updated": "date",
        "version": "str",
        "summary": "str",
        "methodology?": STRLIST,
        "references?": STRLIST,
    },
    "phases": ("list+", {
        "id": "id", "name": "str", "status": "status", "date?": "date",
        "summary": "str", "details?": STRLIST,
    }),
    "gates": ("list+", {"id": "id", "phase": "id", "status": "status", "criteria": "str"}),
    "streams": ("list+", {
        "id": "id", "name": "str", "repo": "str", "worktree": "str?", "branch": "str?",
        "status": "status", "depends_on": IDLIST, "note?": "str",
    }),
    "tests": ("list+", {
        "group": "id", "name": "str",
        "items": ("list+", {"id": "id", "covers": "str", "status": "status", "note?": "str"}),
    }),
    "compat": {
        "default_status": "status",
        "host_classes": ("list+", {
            "id": "id", "label": "str", "os": "str", "home": "str", "kinds": ("list+", "id"),
        }),
        "account_kinds": ("list+", {"id": "id", "label": "str", "accounts": STRLIST}),
        "modes": ("list+", {"id": "id", "label": "str"}),
        "overrides": ("list", {
            "host_class": "str", "kind": "str", "mode": "id", "status": "status", "note": "str",
        }),
    },
    "os_tools": {
        "tools": ("list+", "id"),
        "rows": ("list+", {
            "host": "str", "os": "str", "source": "str", "values": "strmap", "notes?": "str",
        }),
    },
    "decisions": ("list+", {"id": "id", "status": "status", "text": "str", "note?": "str"}),
    "ledger": ("list+", {
        "repo": "str",
        "commits": ("list+", {"sha": "sha", "date": "date", "phase": "id", "subject": "str"}),
    }),
    "risks": ("list+", {
        "id": "id", "risk": "str", "mitigation": "str", "owner": "str", "status": "status",
    }),
    "needs_user": ("list+", {"id": "id", "item": "str", "status": "status", "when": "str"}),
    "deviations": ("list+", {"item": "str", "reason": "str"}),
}

REQUIRED_PHASES = ["P%d" % i for i in range(7)]
REQUIRED_GATES = ["G0", "G1", "G2", "G3", "G4.n", "G5"]
REQUIRED_DECISIONS = ["D%d" % i for i in range(1, 25)]


def _check(value, spec, path, errors):
    """Check VALUE against SPEC, appending 'path: message' strings to ERRORS."""
    if isinstance(spec, dict):
        if not isinstance(value, dict):
            errors.append("%s: expected a mapping" % path)
            return
        allowed = {k.rstrip("?") for k in spec}
        for key in value:
            if key not in allowed:
                errors.append("%s: unknown key %r" % (path, key))
        for key, sub in spec.items():
            name = key.rstrip("?")
            if name in value:
                _check(value[name], sub, "%s.%s" % (path, name), errors)
            elif not key.endswith("?"):
                errors.append("%s: missing key %r" % (path, name))
        return
    if isinstance(spec, tuple):
        kind, sub = spec
        if not isinstance(value, list):
            errors.append("%s: expected a list" % path)
            return
        if kind == "list+" and not value:
            errors.append("%s: must not be empty" % path)
        for i, item in enumerate(value):
            _check(item, sub, "%s[%d]" % (path, i), errors)
        return
    if spec == "str?" and value is None:
        return
    if spec == "date":
        if isinstance(value, datetime.date):
            return
        if not (isinstance(value, str) and DATE_RE.match(value)):
            errors.append("%s: expected a YYYY-MM-DD date, got %r" % (path, value))
        return
    if spec == "strmap":
        if not isinstance(value, dict):
            errors.append("%s: expected a mapping" % path)
            return
        for k, v in value.items():
            if not isinstance(v, str) or not v:
                errors.append("%s.%s: expected a non-empty string (quote versions), got %r" % (path, k, v))
        return
    if not isinstance(value, str) or not value:
        errors.append("%s: expected a non-empty string, got %r (quote shas, versions, on/off)"
                      % (path, value))
        return
    if spec == "status" and value not in STATUS_TONES:
        errors.append("%s: unknown status %r (allowed: %s)" % (path, value, ", ".join(sorted(STATUS_TONES))))
    elif spec == "id" and not ID_RE.match(value):
        errors.append("%s: bad id %r" % (path, value))
    elif spec == "sha" and not SHA_RE.match(value):
        errors.append("%s: bad commit sha %r" % (path, value))


def _strings(value, path):
    """Yield (path, string) for every string in a nested structure."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(k, "%s.<key>" % path)
            yield from _strings(v, "%s.%s" % (path, k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(v, "%s[%d]" % (path, i))


def _unique(items, path, errors, key="id"):
    seen = set()
    for it in items:
        if isinstance(it, dict) and key in it:
            if it[key] in seen:
                errors.append("%s: duplicate %s %r" % (path, key, it[key]))
            seen.add(it[key])
    return seen


def validate(data):
    """Return a list of schema and cross-reference errors (empty when valid)."""
    errors = []
    if not isinstance(data, dict):
        return ["tracker: expected a mapping at the top level"]
    _check(data, SCHEMA, "tracker", errors)
    if errors:
        return errors
    if data["schema"] != SCHEMA_ID:
        errors.append("tracker.schema: expected %r" % SCHEMA_ID)
    for path, s in _strings(data, "tracker"):
        if "://" in s:
            errors.append("%s: URLs are not allowed (the page must reference nothing external)" % path)

    phases = _unique(data["phases"], "phases", errors)
    gates = _unique(data["gates"], "gates", errors)
    streams = _unique(data["streams"], "streams", errors)
    for want, have, what in ((REQUIRED_PHASES, phases, "phase"), (REQUIRED_GATES, gates, "gate")):
        for w in want:
            if w not in have:
                errors.append("tracker: missing %s %s" % (what, w))
    for g in data["gates"]:
        if g["phase"] not in phases:
            errors.append("gates.%s: unknown phase %r" % (g["id"], g["phase"]))
    refs = phases | gates | streams
    for s in data["streams"]:
        for d in s["depends_on"]:
            if d not in refs:
                errors.append("streams.%s: depends_on %r is not a stream, phase or gate" % (s["id"], d))
            if d == s["id"]:
                errors.append("streams.%s: depends on itself" % s["id"])

    test_ids = set()
    _unique(data["tests"], "tests", errors, key="group")
    for grp in data["tests"]:
        for it in grp["items"]:
            if it["id"] in test_ids:
                errors.append("tests: duplicate id %r" % it["id"])
            test_ids.add(it["id"])

    c = data["compat"]
    hcs = _unique(c["host_classes"], "compat.host_classes", errors)
    kinds = _unique(c["account_kinds"], "compat.account_kinds", errors)
    modes = _unique(c["modes"], "compat.modes", errors)
    for hc in c["host_classes"]:
        for k in hc["kinds"]:
            if k not in kinds:
                errors.append("compat.host_classes.%s: unknown account kind %r" % (hc["id"], k))
    for i, o in enumerate(c["overrides"]):
        if o["host_class"] != "*" and o["host_class"] not in hcs:
            errors.append("compat.overrides[%d]: unknown host_class %r" % (i, o["host_class"]))
        if o["kind"] != "*" and o["kind"] not in kinds:
            errors.append("compat.overrides[%d]: unknown kind %r" % (i, o["kind"]))
        if o["mode"] not in modes:
            errors.append("compat.overrides[%d]: unknown mode %r" % (i, o["mode"]))

    tools = data["os_tools"]["tools"]
    for i, row in enumerate(data["os_tools"]["rows"]):
        if set(row["values"]) != set(tools):
            errors.append("os_tools.rows[%d] (%s): values must cover exactly %s"
                          % (i, row["host"], ", ".join(tools)))

    dec = _unique(data["decisions"], "decisions", errors)
    for d in REQUIRED_DECISIONS:
        if d not in dec:
            errors.append("decisions: missing %s" % d)
    for d in data["decisions"]:
        if d["status"] == "default" and not d.get("note"):
            errors.append("decisions.%s: a default decision needs a note saying when it is re-confirmed" % d["id"])

    for repo in data["ledger"]:
        for cm in repo["commits"]:
            if cm["phase"] not in phases:
                errors.append("ledger.%s.%s: unknown phase %r" % (repo["repo"], cm["sha"], cm["phase"]))
    _unique(data["risks"], "risks", errors)
    _unique(data["needs_user"], "needs_user", errors)
    return errors


def load(path):
    """Load and validate the tracker. Returns (data, errors)."""
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    errors = validate(data)
    if not errors:
        _normalize_dates(data)
    return data, errors


def _normalize_dates(value):
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, datetime.date):
                value[k] = v.isoformat()
            else:
                _normalize_dates(v)
    elif isinstance(value, list):
        for v in value:
            _normalize_dates(v)


# --------------------------------------------------------------------------------------
# Derived data
# --------------------------------------------------------------------------------------

def compat_cells(compat):
    """Return {(host_class, kind, mode): (status, [note indices])}, rows only for applicable kinds."""
    cells = {}
    for hc in compat["host_classes"]:
        for kind in hc["kinds"]:
            for m in compat["modes"]:
                cells[(hc["id"], kind, m["id"])] = (compat["default_status"], [])
    for i, o in enumerate(compat["overrides"]):
        for (hc, kind, mode) in list(cells):
            if mode != o["mode"]:
                continue
            if o["host_class"] not in ("*", hc) or o["kind"] not in ("*", kind):
                continue
            cells[(hc, kind, mode)] = (o["status"], cells[(hc, kind, mode)][1] + [i + 1])
    return cells


def status_counts(statuses):
    counts = {}
    for s in statuses:
        counts[s] = counts.get(s, 0) + 1
    return [(s, counts[s]) for s in STATUS_TONES if s in counts]


# --------------------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------------------

DARK_VARS = ("--bg:#0d1117;--fg:#e6edf3;--muted:#9da7b3;--line:#30363d;--head:#161b22;"
             "--zebra:#11161d;--link:#79c0ff;"
             "--ok-bg:#12361f;--ok-fg:#7ee2a0;--active-bg:#0c2d4a;--active-fg:#9fd2ff;--idle-bg:#21262d;--idle-fg:#c9d1d9;"
             "--warn-bg:#3a2a05;--warn-fg:#f2cc60;--bad-bg:#4a1219;--bad-fg:#ffa198;--muted-bg:#161b22;--muted-fg:#9da7b3")

# Dark palette: follows the OS (prefers-color-scheme) unless the viewer forces a theme with
# data-theme="light"|"dark" on the root element (claude.ai artifact viewer).
CSS_TEMPLATE = """
:root{color-scheme:light dark;--bg:#ffffff;--fg:#1b1f24;--muted:#57606a;--line:#d0d7de;--head:#f3f5f7;
--zebra:#f8f9fa;--link:#0550ae;
--ok-bg:#dafbe1;--ok-fg:#116329;--active-bg:#ddf4ff;--active-fg:#0550ae;--idle-bg:#eaeef2;--idle-fg:#424a53;
--warn-bg:#fff1c2;--warn-fg:#7a4a00;--bad-bg:#ffebe9;--bad-fg:#a40e26;--muted-bg:#f6f8fa;--muted-fg:#57606a}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){@@DARK@@}}
:root[data-theme=dark]{color-scheme:dark;@@DARK@@}
:root[data-theme=light]{color-scheme:light}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--link)}
.skip{position:absolute;left:-999px;top:0;background:var(--bg);padding:.5rem}
.skip:focus{left:.5rem}
header,main,footer,nav{max-width:1280px;margin:0 auto;padding:0 1rem}
header{padding-top:1.5rem}
h1{font-size:1.6rem;margin:.2rem 0}
h2{font-size:1.25rem;margin:2rem 0 .5rem;border-bottom:1px solid var(--line);padding-bottom:.25rem}
h3{font-size:1.05rem;margin:1.2rem 0 .4rem}
.sub{color:var(--muted);margin:.2rem 0}
nav ul{list-style:none;padding:0;display:flex;flex-wrap:wrap;gap:.3rem 1rem;margin:.8rem 0}
.scroll{overflow-x:auto;margin:.5rem 0}
.scroll:focus{outline:2px solid var(--link)}
table{border-collapse:collapse;width:100%;font-size:.9rem}
caption{text-align:left;color:var(--muted);padding:.25rem 0;caption-side:top}
th,td{border:1px solid var(--line);padding:.3rem .5rem;text-align:left;vertical-align:top}
thead th{background:var(--head);position:sticky;top:0}
tbody tr:nth-child(even){background:var(--zebra)}
th[scope=row]{font-weight:600;white-space:nowrap}
.matrix td{text-align:center;white-space:nowrap}
code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.85em}
.chip{display:inline-block;border-radius:999px;padding:0 .55rem;font-size:.8rem;font-weight:600;
border:1px solid currentColor;white-space:nowrap;line-height:1.5}
.tone-ok{background:var(--ok-bg);color:var(--ok-fg)}
.tone-active{background:var(--active-bg);color:var(--active-fg)}
.tone-idle{background:var(--idle-bg);color:var(--idle-fg)}
.tone-warn{background:var(--warn-bg);color:var(--warn-fg)}
.tone-bad{background:var(--bad-bg);color:var(--bad-fg)}
.tone-muted{background:var(--muted-bg);color:var(--muted-fg);border-style:dashed}
.glance{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:.6rem;margin:1rem 0}
.card{border:1px solid var(--line);border-radius:8px;padding:.6rem .8rem}
.card h3{margin:0 0 .3rem;font-size:.95rem}
.card p{margin:.15rem 0}
sup{color:var(--muted)}
footer{color:var(--muted);font-size:.85rem;padding:2rem 1rem}
@media print{nav,.skip{display:none}thead th{position:static}}
"""
CSS = CSS_TEMPLATE.replace("@@DARK@@", DARK_VARS)


SECTIONS = [
    ("overview", "Overview"),
    ("phases", "Phases"),
    ("gates", "Gates"),
    ("streams", "Streams"),
    ("tests", "Test matrix"),
    ("compat", "Compatibility matrix"),
    ("os-tools", "OS x tools"),
    ("decisions", "Decisions"),
    ("ledger", "Commit ledger"),
    ("risks", "Risks"),
    ("needs-user", "Needs user"),
    ("deviations", "Deviations"),
]


def e(text):
    return html.escape(str(text), quote=True)


def chip(status, tone=None):
    tone = tone or STATUS_TONES[status]
    return '<span class="chip tone-%s">%s</span>' % (tone, e(status))


def tool_cell(value):
    if value in TOOL_WORDS:
        return chip(value, TOOL_WORDS[value])
    word = value.split(" ", 1)[0]
    if word in TOOL_WORDS:
        return "%s %s" % (chip(word, TOOL_WORDS[word]), e(value[len(word):].strip()))
    return "<code>%s</code>" % e(value)


def table(tid, caption, headers, rows, cls=""):
    """rows: list of lists of pre-escaped HTML cells; the first cell is a row header."""
    out = ['<div class="scroll" role="region" aria-labelledby="%s-cap" tabindex="0">' % tid,
           '<table id="%s"%s>' % (tid, ' class="%s"' % cls if cls else ""),
           '<caption id="%s-cap">%s</caption>' % (tid, e(caption)),
           "<thead><tr>" + "".join('<th scope="col">%s</th>' % e(h) for h in headers) + "</tr></thead>",
           "<tbody>"]
    for r in rows:
        out.append("<tr>" + '<th scope="row">%s</th>' % r[0] + "".join("<td>%s</td>" % c for c in r[1:]) + "</tr>")
    out.append("</tbody></table></div>")
    return "\n".join(out)


def ul(items):
    return "<ul>" + "".join("<li>%s</li>" % e(i) for i in items) + "</ul>"


def counts_html(statuses):
    return " ".join("%s&#160;%d" % (chip(s), n) for s, n in status_counts(statuses))


def render_html(data):
    p = data["project"]
    all_tests = [it for g in data["tests"] for it in g["items"]]
    out = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="color-scheme" content="light dark">',
        "<title>%s rollout tracker</title>" % e(p["name"]),
        '<meta name="claude:search" content="%s">' % e(
            "Rollout tracker for the %s login-environment package: phases, go/no-go gates, work "
            "streams, test and compatibility matrices, decisions, commit ledger, risks and items "
            "waiting on the user. A reader checks progress and what is blocked on whom. Status chips "
            "on plain tables in light and dark themes; a project status board or release checklist."
            % p["name"]),
        "<style>%s</style>" % CSS.strip(),
        "</head>",
        "<body>",
        '<a class="skip" href="#main">Skip to content</a>',
        "<header>",
        "<h1>%s rollout tracker</h1>" % e(p["name"]),
        '<p class="sub">%s</p>' % e(p["repo"]),
        '<p class="sub">Updated %s. Version %s.</p>' % (e(p["updated"]), e(p["version"])),
        "</header>",
        '<nav aria-label="Sections"><ul>'
        + "".join('<li><a href="#%s">%s</a></li>' % (sid, e(title)) for sid, title in SECTIONS)
        + "</ul></nav>",
        '<main id="main">',
    ]

    # Overview
    out += ['<section id="overview" aria-labelledby="overview-h">', '<h2 id="overview-h">Overview</h2>',
            "<p>%s</p>" % e(p["summary"])]
    out.append('<div class="glance">')
    for title, statuses in (("Phases", [x["status"] for x in data["phases"]]),
                            ("Gates", [x["status"] for x in data["gates"]]),
                            ("Streams", [x["status"] for x in data["streams"]]),
                            ("Tests", [x["status"] for x in all_tests]),
                            ("Decisions", [x["status"] for x in data["decisions"]]),
                            ("Risks", [x["status"] for x in data["risks"]]),
                            ("Needs user", [x["status"] for x in data["needs_user"]])):
        out.append('<div class="card"><h3>%s (%d)</h3><p>%s</p></div>' % (title, len(statuses), counts_html(statuses)))
    out.append("</div>")
    if p.get("methodology"):
        out += ["<h3>Methodology</h3>", ul(p["methodology"])]
    if p.get("references"):
        out += ["<h3>References</h3>", ul(p["references"])]
    out.append('<h3>Status values</h3><p>%s</p>' % " ".join(chip(s) for s in STATUS_TONES))
    out.append("</section>")

    # Phases
    rows = []
    for ph in data["phases"]:
        body = e(ph["summary"]) + (ul(ph["details"]) if ph.get("details") else "")
        rows.append([e(ph["id"]), e(ph["name"]), chip(ph["status"]), e(ph.get("date", "")), body])
    out += ['<section id="phases" aria-labelledby="phases-h">', '<h2 id="phases-h">Phases</h2>',
            table("t-phases", "Phases P0-P6", ["Phase", "Name", "Status", "Date", "Summary"], rows), "</section>"]

    # Gates
    rows = [[e(g["id"]), e(g["phase"]), chip(g["status"]), e(g["criteria"])] for g in data["gates"]]
    out += ['<section id="gates" aria-labelledby="gates-h">', '<h2 id="gates-h">Gates</h2>',
            table("t-gates", "Gates and pass criteria (DESIGN C.5)", ["Gate", "Phase", "Status", "Criteria"], rows),
            "</section>"]

    # Streams
    rows = []
    for s in data["streams"]:
        rows.append([e(s["id"]), e(s["name"]) + ("<br><small>%s</small>" % e(s["note"]) if s.get("note") else ""),
                     e(s["repo"]),
                     "<code>%s</code>" % e(s["worktree"]) if s["worktree"] else "not created",
                     "<code>%s</code>" % e(s["branch"]) if s["branch"] else "not created",
                     chip(s["status"]),
                     e(", ".join(s["depends_on"])) if s["depends_on"] else "none"])
    out += ['<section id="streams" aria-labelledby="streams-h">', '<h2 id="streams-h">Streams</h2>',
            table("t-streams", "Work streams", ["Stream", "Scope", "Repo", "Worktree", "Branch", "Status", "Depends on"],
                  rows), "</section>"]

    # Tests
    out += ['<section id="tests" aria-labelledby="tests-h">', '<h2 id="tests-h">Test matrix</h2>']
    for g in data["tests"]:
        rows = [[e(it["id"]), e(it["covers"]) + (" <small>%s</small>" % e(it["note"]) if it.get("note") else ""),
                 chip(it["status"])] for it in g["items"]]
        out += ['<h3 id="tests-%s">%s: %s</h3>' % (e(g["group"]), e(g["group"]), e(g["name"])),
                "<p>%s</p>" % counts_html([it["status"] for it in g["items"]]),
                table("t-tests-%s" % g["group"], "Tests %s" % g["group"], ["ID", "Covers", "Status"], rows)]
    out.append("</section>")

    # Compatibility matrix
    c = data["compat"]
    cells = compat_cells(c)
    kind_label = {k["id"]: k["label"] for k in c["account_kinds"]}
    rows = []
    for hc in c["host_classes"]:
        for kind in hc["kinds"]:
            row = ["%s<br><small>%s</small>" % (e(hc["label"]), e(kind_label[kind])), e(hc["os"])]
            for m in c["modes"]:
                st, notes = cells[(hc["id"], kind, m["id"])]
                row.append(chip(st) + ("<sup>%s</sup>" % e(",".join(str(n) for n in notes)) if notes else ""))
            rows.append(row)
    out += ['<section id="compat" aria-labelledby="compat-h">', '<h2 id="compat-h">Compatibility matrix</h2>',
            "<p>Host class and account kind (rows) by invocation mode (columns), DESIGN C.4. "
            "Cells default to %s; superscripts refer to the notes below.</p>" % chip(c["default_status"]),
            table("t-compat", "Host class x account kind x invocation mode",
                  ["Host class / account kind", "OS"] + [m["label"] for m in c["modes"]], rows, cls="matrix")]
    if c["overrides"]:
        out.append("<h3>Notes</h3><ol>" + "".join(
            "<li>%s %s / %s / %s: %s</li>" % (chip(o["status"]), e(o["host_class"]), e(o["kind"]), e(o["mode"]),
                                              e(o["note"])) for o in c["overrides"]) + "</ol>")
    rows = [[e(hc["id"]), e(hc["label"]), e(hc["os"]), e(hc["home"]),
             e(", ".join(kind_label[k] for k in hc["kinds"]))] for hc in c["host_classes"]]
    out.append(table("t-hostclasses", "Host classes", ["Class", "Hosts", "OS", "Home", "Account kinds"], rows))
    rows = [[e(k["label"]), e(", ".join(k["accounts"]))] for k in c["account_kinds"]]
    out += [table("t-kinds", "Account kinds", ["Kind", "Accounts"], rows), "</section>"]

    # OS x tools
    ot = data["os_tools"]
    rows = []
    for r in ot["rows"]:
        rows.append([e(r["host"]), e(r["os"])] + [tool_cell(r["values"][t]) for t in ot["tools"]]
                    + [e(r.get("notes", "")) + "<br><small>%s</small>" % e(r["source"])])
    out += ['<section id="os-tools" aria-labelledby="os-tools-h">', '<h2 id="os-tools-h">OS x tools</h2>',
            table("t-ostools", "Operating system and tool versions by host group",
                  ["Hosts", "OS"] + ot["tools"] + ["Notes / source"], rows), "</section>"]

    # Decisions
    rows = [[e(d["id"]), chip(d["status"]) + ("<br><small>%s</small>" % e(d["note"]) if d.get("note") else ""),
             e(d["text"])] for d in data["decisions"]]
    out += ['<section id="decisions" aria-labelledby="decisions-h">', '<h2 id="decisions-h">Decisions</h2>',
            table("t-decisions", "Decision log (DESIGN A.1)", ["ID", "Status", "Decision"], rows), "</section>"]

    # Ledger
    rows = []
    for repo in data["ledger"]:
        for cm in repo["commits"]:
            rows.append([e(repo["repo"]), "<code>%s</code>" % e(cm["sha"]), e(cm["date"]), e(cm["phase"]),
                         e(cm["subject"])])
    out += ['<section id="ledger" aria-labelledby="ledger-h">', '<h2 id="ledger-h">Commit ledger</h2>',
            table("t-ledger", "Commits per repository", ["Repo", "Commit", "Date", "Phase", "Subject"], rows),
            "</section>"]

    # Risks
    rows = [[e(r["id"]), e(r["risk"]), e(r["mitigation"]), e(r["owner"]), chip(r["status"])] for r in data["risks"]]
    out += ['<section id="risks" aria-labelledby="risks-h">', '<h2 id="risks-h">Risks</h2>',
            table("t-risks", "Risks and mitigations", ["ID", "Risk", "Mitigation", "Owner", "Status"], rows),
            "</section>"]

    # Needs user
    rows = [[e(u["id"]), e(u["item"]), e(u["when"]), chip(u["status"])] for u in data["needs_user"]]
    out += ['<section id="needs-user" aria-labelledby="needs-user-h">', '<h2 id="needs-user-h">Needs user</h2>',
            table("t-needs", "Actions only the user can take", ["ID", "Action", "When", "Status"], rows),
            "</section>"]

    # Deviations
    rows = [[e(d["item"]), e(d["reason"])] for d in data["deviations"]]
    out += ['<section id="deviations" aria-labelledby="deviations-h">', '<h2 id="deviations-h">Deviations</h2>',
            "<p>Deliberate deviations from the user's global project defaults.</p>",
            table("t-deviations", "Deviations from global defaults", ["Deviation", "Reason"], rows), "</section>"]

    out += ["</main>",
            "<footer><p>Generated by <code>tools/render-tracker.py</code> from <code>docs/rollout/tracker.yaml</code>. "
            "Do not edit by hand.</p></footer>",
            "</body>", "</html>", ""]
    return "\n".join(out)


# --------------------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------------------

def m(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def md_table(headers, rows):
    lines = ["| " + " | ".join(m(h) for h in headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(m(c) for c in r) + " |" for r in rows]
    return lines


def render_md(data):
    c = data["compat"]
    cells = compat_cells(c)
    kind_label = {k["id"]: k["label"] for k in c["account_kinds"]}
    out = ["# mu2edaq-bootstrap compatibility matrix", "",
           "<!-- Generated by tools/render-tracker.py from docs/rollout/tracker.yaml. Do not edit by hand. -->", "",
           "Updated %s. Host class and account kind (rows) by invocation mode (columns), DESIGN C.4. "
           "Cells default to `%s`; numbers in brackets refer to the notes." % (data["project"]["updated"],
                                                                                c["default_status"]), ""]
    rows = []
    for hc in c["host_classes"]:
        for kind in hc["kinds"]:
            row = ["%s / %s" % (hc["label"], kind_label[kind]), hc["os"]]
            for md in c["modes"]:
                st, notes = cells[(hc["id"], kind, md["id"])]
                row.append(st + (" [%s]" % ",".join(str(n) for n in notes) if notes else ""))
            rows.append(row)
    out += md_table(["Host class / account kind", "OS"] + [md["label"] for md in c["modes"]], rows)
    if c["overrides"]:
        out += ["", "Notes:", ""]
        out += ["%d. `%s` %s / %s / %s: %s" % (i + 1, o["status"], o["host_class"], o["kind"], o["mode"], o["note"])
                for i, o in enumerate(c["overrides"])]
    out += ["", "## Host classes", ""]
    out += md_table(["Class", "Hosts", "OS", "Home", "Account kinds"],
                    [[hc["id"], hc["label"], hc["os"], hc["home"], ", ".join(kind_label[k] for k in hc["kinds"])]
                     for hc in c["host_classes"]])
    out += ["", "## Account kinds", ""]
    out += md_table(["Kind", "Accounts"], [[k["label"], ", ".join(k["accounts"])] for k in c["account_kinds"]])
    ot = data["os_tools"]
    out += ["", "## OS x tools", ""]
    out += md_table(["Hosts", "OS"] + ot["tools"] + ["Notes", "Source"],
                    [[r["host"], r["os"]] + [r["values"][t] for t in ot["tools"]] + [r.get("notes", ""), r["source"]]
                     for r in ot["rows"]])
    out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------

def _version():
    try:
        return (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"


def _resolve(cli, env_name, default):
    """Command line > environment > default (relative defaults are taken from the repo root)."""
    if cli:
        return Path(cli)
    if os.environ.get(env_name):
        return Path(os.environ[env_name])
    return REPO_ROOT / default


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="render-tracker.py",
        description="Render docs/rollout/tracker.yaml into the HTML tracker and the compatibility-matrix markdown.")
    ap.add_argument("--version", action="version", version="%(prog)s " + _version())
    ap.add_argument("--tracker", help="tracker YAML (env MU2EDAQ_TRACKER_YAML; default %s)" % DEFAULT_YAML)
    ap.add_argument("--html", help="HTML output (env MU2EDAQ_TRACKER_HTML; default %s)" % DEFAULT_HTML)
    ap.add_argument("--md", help="markdown output (env MU2EDAQ_TRACKER_MD; default %s)" % DEFAULT_MD)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="write nothing; exit 1 if either output differs from a fresh render")
    mode.add_argument("--validate", action="store_true", help="only validate the YAML against the schema")
    mode.add_argument("--stdout", choices=["html", "md"], help="print one rendering to stdout and write nothing")
    args = ap.parse_args(argv)

    src = _resolve(args.tracker, "MU2EDAQ_TRACKER_YAML", DEFAULT_YAML)
    html_out = _resolve(args.html, "MU2EDAQ_TRACKER_HTML", DEFAULT_HTML)
    md_out = _resolve(args.md, "MU2EDAQ_TRACKER_MD", DEFAULT_MD)
    try:
        data, errors = load(src)
    except (OSError, yaml.YAMLError) as exc:
        print("render-tracker: cannot read %s: %s" % (src, exc), file=sys.stderr)
        return 2
    if errors:
        for err in errors:
            print("render-tracker: %s" % err, file=sys.stderr)
        print("render-tracker: %s is invalid (%d errors)" % (src, len(errors)), file=sys.stderr)
        return 2
    if args.validate:
        print("render-tracker: %s is valid" % src, file=sys.stderr)
        return 0
    outputs = [(html_out, render_html(data)), (md_out, render_md(data))]
    if args.stdout:
        sys.stdout.write(outputs[0][1] if args.stdout == "html" else outputs[1][1])
        return 0
    if args.check:
        stale = []
        for path, text in outputs:
            try:
                current = path.read_text(encoding="utf-8")
            except OSError:
                current = None
            if current != text:
                stale.append(path)
        for path in stale:
            print("render-tracker: stale: %s (run tools/render-tracker.py)" % path, file=sys.stderr)
        return 1 if stale else 0
    for path, text in outputs:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(str(tmp), str(path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
