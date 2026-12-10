"""Stream T: rollout tracker schema, renderer and generated outputs.

Self-contained (no shared harness): loads tools/render-tracker.py by path.
"""

import copy
import html.parser
import importlib.util
import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
TRACKER = REPO / "docs" / "rollout" / "tracker.yaml"
HTML_OUT = REPO / "docs" / "rollout" / "ROLLOUT-TRACKER.html"
MD_OUT = REPO / "docs" / "rollout" / "compat-matrix.md"


def _load_tool():
    spec = importlib.util.spec_from_file_location("render_tracker", str(REPO / "tools" / "render-tracker.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rt = _load_tool()


@pytest.fixture(scope="module")
def raw():
    with open(TRACKER, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@pytest.fixture(scope="module")
def data():
    d, errors = rt.load(TRACKER)
    assert errors == []
    return d


@pytest.fixture(scope="module")
def page(data):
    return rt.render_html(data)


# ---------------------------------------------------------------- strict well-formedness

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class StrictChecker(html.parser.HTMLParser):
    """Every non-void element closed, in order; collects attributes and chip texts."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.errors = []
        self.attrs = []
        self.tags = set()
        self.ids = []
        self.chips = []
        self._chip = None
        self.doctype = None

    def handle_decl(self, decl):
        self.doctype = decl

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        self.attrs.extend((tag, k, v) for k, v in attrs)
        a = dict(attrs)
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "span" and "chip" in (a.get("class") or "").split():
            self._chip = [a["class"], ""]
        if tag not in VOID:
            self.stack.append((tag, self.getpos()))

    def handle_startendtag(self, tag, attrs):
        self.tags.add(tag)
        self.attrs.extend((tag, k, v) for k, v in attrs)
        if tag not in VOID:
            self.errors.append("self-closed non-void <%s/> at %s" % (tag, self.getpos()))

    def handle_endtag(self, tag):
        if tag in VOID:
            self.errors.append("end tag for void element </%s> at %s" % (tag, self.getpos()))
            return
        if not self.stack:
            self.errors.append("stray </%s> at %s" % (tag, self.getpos()))
            return
        top, pos = self.stack.pop()
        if top != tag:
            self.errors.append("</%s> at %s closes <%s> opened at %s" % (tag, self.getpos(), top, pos))
        if tag == "span" and self._chip is not None:
            self.chips.append(tuple(self._chip))
            self._chip = None

    def handle_data(self, d):
        if self._chip is not None:
            self._chip[1] += d


def _parse(text):
    p = StrictChecker()
    p.feed(text)
    p.close()
    return p


# ---------------------------------------------------------------- YAML schema

def test_tracker_yaml_validates(raw):
    assert rt.validate(raw) == []


def test_cli_validate_exit_zero():
    assert rt.main(["--validate", "--tracker", str(TRACKER)]) == 0


def test_required_content(data):
    phases = {p["id"]: p for p in data["phases"]}
    assert [p["id"] for p in data["phases"]] == ["P%d" % i for i in range(7)]
    assert phases["P0"]["status"] == "done" and phases["P0"]["date"] == "2026-12-08"
    assert phases["P1"]["status"] == "done"
    assert phases["P2"]["status"] == "done" and phases["P2"]["date"] == "2026-12-09"
    p0 = " ".join(phases["P0"]["details"])
    for needle in ("d50cfad", "18", "otsdaq-mu2e-config", "phone-notification-system"):
        assert needle in p0
    p1 = " ".join(phases["P1"]["details"])
    for needle in ("5721399", "768d56c", "5311a9b", "public"):
        assert needle in p1
    assert [g["id"] for g in data["gates"]] == ["G0", "G1", "G2", "G3", "G4.n", "G5"]
    want_streams = {"A0", "A1", "A2", "A3", "A4", "A5", "A6", "B", "C", "D", "E", "F", "G1", "G2",
                    "H", "I", "J", "K", "L", "M", "R", "T", "X"}
    assert {s["id"] for s in data["streams"]} == want_streams
    decisions = {d["id"]: d for d in data["decisions"]}
    assert sorted(decisions, key=lambda x: int(x[1:])) == ["D%d" % i for i in range(1, 25)]
    # D22 and D23 were defaults until the user confirmed them at the G3 canary pause (OD-16, 2026-12-10).
    for d in ("D22", "D23"):
        assert decisions[d]["status"] == "confirmed"
        assert "canary pause" in decisions[d]["note"]
    assert all(decisions[d]["status"] == "confirmed" for d in decisions)


def test_test_matrix_complete_and_valid(data):
    ids = [it["id"] for g in data["tests"] for it in g["items"]]
    for i in range(1, 24):
        assert "H-%02d" % i in ids
    for i in range(1, 11):
        assert "S-%02d" % i in ids
    for i in range(1, 7):
        assert "C-%02d" % i in ids
    assert any(i.startswith("F-W") for i in ids) and "F-VNC" in ids
    # Statuses advance as the project runs (the captain updates them at each merge): only the
    # vocabulary is fixed. Live (S), canary (C) and fleet (F) tests cannot have passed before
    # the hermetic gate G0.
    statuses = {it["id"]: it["status"] for g in data["tests"] for it in g["items"]}
    assert set(statuses.values()) <= set(rt.STATUS_TONES), statuses


def test_os_tools_known_facts(data):
    mgr = data["os_tools"]["rows"][0]
    assert mgr["host"] == "mu2e-mgr-01" and mgr["os"] == "AlmaLinux 9.9"
    v = mgr["values"]
    assert (v["bash"], v["tcsh"], v["git"], v["gh"], v["bao"], v["python3"]) == \
        ("5.1", "absent", "2.52.1", "2.104.0", "present", "3.9.25")


def test_ledger_shas(data):
    shas = {(r["repo"], c["sha"]) for r in data["ledger"] for c in r["commits"]}
    # The ledger only grows: the P0/P1 entries must stay, later phases append (captain at each merge).
    assert {("mu2edaq-main", "d50cfad"), ("mu2edaq-main", "5311a9b"),
            ("mu2edaq-bootstrap", "5721399"), ("mu2edaq-bootstrap", "768d56c")} <= shas
    for repo, sha in shas:
        assert len(sha) >= 7 and all(c in "0123456789abcdef" for c in sha), (repo, sha)


@pytest.mark.parametrize("mutate,expect", [
    (lambda d: d["phases"][0].__setitem__("status", "finished"), "unknown status"),
    (lambda d: d["ledger"][1]["commits"][0].__setitem__("sha", 5721399), "expected a non-empty string"),
    (lambda d: d["streams"][0].__setitem__("config renderer", None), "unknown key"),
    (lambda d: d["os_tools"]["rows"][0]["values"].__setitem__("bash", 5.1), "quote versions"),
    (lambda d: d["project"].__setitem__("repo", "https://github.com/Mu2e/mu2edaq-bootstrap"), "URLs are not allowed"),
    (lambda d: d["decisions"].pop(21), "missing D22"),
    (lambda d: (d["decisions"][22].__setitem__("status", "default"), d["decisions"][22].pop("note")), "needs a note"),
    (lambda d: d["streams"][1]["depends_on"].append("ZZ"), "depends_on 'ZZ'"),
    (lambda d: d["compat"]["overrides"].append(
        {"host_class": "nope", "kind": "*", "mode": "cron", "status": "n/a", "note": "x"}), "unknown host_class"),
    (lambda d: d["os_tools"]["rows"][0]["values"].pop("gh"), "values must cover exactly"),
    (lambda d: d["tests"][0]["items"].append({"id": "H-01", "covers": "dup", "status": "pending"}), "duplicate id"),
    (lambda d: d["phases"].pop(6), "missing phase P6"),
])
def test_schema_rejects(raw, mutate, expect):
    bad = copy.deepcopy(raw)
    mutate(bad)
    errors = rt.validate(bad)
    assert errors, "mutation was accepted"
    assert any(expect in e for e in errors), errors


def test_flow_mapping_comma_split_is_caught():
    text = "x: [{id: A0, name: Foundation (shared libs, config renderer), status: pending}]"
    item = yaml.safe_load(text)["x"][0]
    errors = []
    rt._check(item, {"id": "id", "name": "str", "status": "status"}, "s", errors)
    assert any("unknown key" in e for e in errors)


# ---------------------------------------------------------------- HTML

def test_html_well_formed(page):
    p = _parse(page)
    assert p.errors == []
    assert p.stack == [], "unclosed: %s" % p.stack
    assert p.doctype is not None and p.doctype.lower() == "doctype html"
    assert len(p.ids) == len(set(p.ids)), "duplicate ids"


def test_html_self_contained_no_external_urls(page):
    p = _parse(page)
    assert "script" not in p.tags
    assert not {"link", "img", "iframe", "object", "embed"} & p.tags
    assert "://" not in page
    assert not re.search(r"url\s*\(", page, re.I)
    assert "@import" not in page
    for tag, key, value in p.attrs:
        assert not key.startswith("on"), (tag, key)
        assert key not in ("src", "srcset", "action", "formaction", "data"), (tag, key)
        if key == "href":
            assert value.startswith("#"), (tag, value)
    ids = set(p.ids)
    for tag, key, value in p.attrs:
        if key == "href":
            assert value[1:] in ids, "dangling anchor %s" % value


def test_html_accessibility_basics(page):
    p = _parse(page)
    assert '<html lang="en">' in page
    assert "prefers-color-scheme:dark" in page
    assert {"main", "nav", "header", "footer", "caption"} <= p.tags
    assert page.count("<table") == page.count("<caption")
    assert '<th scope="col">' in page and '<th scope="row">' in page


def test_html_status_chips_use_known_values(page):
    p = _parse(page)
    assert p.chips
    tones = set(rt.STATUS_TONES.values()) | set(rt.TOOL_WORDS.values())
    for cls, text in p.chips:
        tone = [c for c in cls.split() if c.startswith("tone-")]
        assert len(tone) == 1 and tone[0][5:] in tones, cls
        if text in rt.STATUS_TONES:
            # a word in both vocabularies must carry one of its two tones
            allowed = {rt.STATUS_TONES[text], rt.TOOL_WORDS.get(text)}
            assert tone[0][5:] in allowed, (cls, text)
        else:
            assert text in rt.TOOL_WORDS, "unknown chip status %r" % text
            assert tone[0][5:] == rt.TOOL_WORDS[text]


def test_html_has_every_section(page, data):
    for sid, _title in rt.SECTIONS:
        assert '<section id="%s"' % sid in page
    for s in data["streams"]:
        assert ">%s</th>" % s["id"] in page
    for r in data["risks"]:
        assert ">%s</th>" % r["id"] in page


def test_render_deterministic(data):
    assert rt.render_html(data) == rt.render_html(copy.deepcopy(data))
    assert rt.render_md(data) == rt.render_md(copy.deepcopy(data))


def test_committed_outputs_are_current():
    assert rt.main(["--check", "--tracker", str(TRACKER), "--html", str(HTML_OUT), "--md", str(MD_OUT)]) == 0


def test_check_detects_stale(tmp_path):
    h, m = tmp_path / "t.html", tmp_path / "c.md"
    args = ["--tracker", str(TRACKER), "--html", str(h), "--md", str(m)]
    assert rt.main(["--check"] + args) == 1          # missing outputs are stale
    assert rt.main(args) == 0
    assert rt.main(["--check"] + args) == 0
    m.write_text(m.read_text() + "edit\n")
    assert rt.main(["--check"] + args) == 1


def test_invalid_tracker_exit_2(tmp_path, raw):
    bad = copy.deepcopy(raw)
    bad["gates"][0]["status"] = "green"
    src = tmp_path / "bad.yaml"
    src.write_text(yaml.safe_dump(bad))
    assert rt.main(["--validate", "--tracker", str(src)]) == 2


# ---------------------------------------------------------------- compatibility matrix

def test_compat_cells(data):
    c = data["compat"]
    cells = rt.compat_cells(c)
    nrows = sum(len(h["kinds"]) for h in c["host_classes"])
    assert len(cells) == nrows * len(c["modes"])
    assert cells[("mgr", "shifter", "tcsh-l")][0] == "n/a"
    assert cells[("mc2", "shifter", "tcsh-l")][0] == "pending"
    want_hc = ["mgr", "mc2", "mc1-worker", "mc1-console", "gateway", "mc1-gateway", "teststand"]
    assert [h["id"] for h in c["host_classes"]] == want_hc
    assert {k["id"] for k in c["account_kinds"]} == {"expert", "shifter", "subsystem", "console", "batch", "hwtest"}
    assert len(c["modes"]) == 9


def test_compat_markdown(data):
    md = rt.render_md(data)
    rows = [l for l in md.splitlines()
            if l.startswith("| ") and " / " in l.split("|")[1] and not l.startswith("| Host class")]
    assert len(rows) == sum(len(h["kinds"]) for h in data["compat"]["host_classes"])
    ncols = len(data["compat"]["modes"]) + 2
    for line in rows:
        assert line.count(" | ") == ncols - 1, line
    assert "## OS x tools" in md and "mu2e-mgr-01" in md
    assert "://" not in md
