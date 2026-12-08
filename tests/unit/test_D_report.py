"""H-15 and H-17 offline: mu2edaq-dotfiles-report --from-dir, --compare, outputs, exit codes, usage.

The report runs as a subprocess with an operator HOME under tmp_path (so no real ~/.config file is read) and
SOURCE_DATE_EPOCH, so the text output is byte-for-byte reproducible: tests/fixtures/D/golden/*.txt
(MU2EDAQ_UPDATE_GOLDEN=1 rewrites them). The H-17 fixtures (person principals, e-mail addresses, tokens) are made
up at run time and never committed.
"""

import html.parser
import json
import os
import re
import secrets
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "fixtures" / "D"))
import d_helpers as d  # noqa: E402
import make_fixtures  # noqa: E402

OFFLINE = REPO / "tests" / "fixtures" / "D" / "offline"
GOLDEN = REPO / "tests" / "fixtures" / "D" / "golden"
EPOCH = "1796760000"  # 2026-12-08T22:40:00Z
GROUP_PRINCIPAL = "mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV"


@pytest.fixture
def env(tmp_path):
    return d.operator_env(tmp_path, extra={"SOURCE_DATE_EPOCH": EPOCH})


def report(env, *args):
    return d.run_report(list(args), env)


def golden(name, text):
    path = GOLDEN / name
    if os.environ.get("MU2EDAQ_UPDATE_GOLDEN") == "1":
        path.write_text(text)
    assert text == path.read_text(), "differs from %s (MU2EDAQ_UPDATE_GOLDEN=1 to accept)" % path


# --------------------------------------------------------------------------------------------------------------
# fixtures are current
# --------------------------------------------------------------------------------------------------------------
def test_committed_offline_fixtures_match_the_generator(tmp_path):
    make_fixtures.write(tmp_path)
    for run in ("run1", "run2"):
        made = {p.name: p.read_text() for p in (tmp_path / run / "raw").glob("*.json")}
        committed = {p.name: p.read_text() for p in (OFFLINE / run / "raw").glob("*.json")}
        assert made == committed, run


def test_offline_fixtures_are_valid_status_documents():
    schema = d.schema("status-v1")
    for path in sorted(OFFLINE.glob("run*/raw/*@*.json")):
        status = json.loads(path.read_text())["status"]
        if status is not None:
            assert d.jsonschema_lite.validate(status, schema) == [], path.name


# --------------------------------------------------------------------------------------------------------------
# golden outputs (H-15)
# --------------------------------------------------------------------------------------------------------------
def test_from_dir_golden_text_json_and_html(env, tmp_path):
    out = tmp_path / "out1"
    rc, stdout, stderr = report(env, "--from-dir", OFFLINE / "run1", "--run-id", "golden-run1", "--out", out)
    assert rc == 3, stderr  # incomplete coverage: unreachable, denied and broken targets
    golden("run1.txt", stdout)
    assert (out / "report.txt").read_text() == stdout
    doc = json.loads((out / "report.json").read_text())
    assert d.validate(doc, "fleet-report-v1") == []
    assert doc["summary"]["exit_code"] == 3
    assert doc["run"]["mode"] == "from-dir" and doc["run"]["id"] == "golden-run1"
    assert [t["key"] for t in doc["targets"]] == sorted(
        (t["key"] for t in doc["targets"]), key=lambda k: (k.split("@")[1], k))  # hosts sorted
    check_html((out / "report.html").read_text(), doc)
    # domains: mgr-01 and its NFS client share every home; the marker names the mu2eshift domain
    domains = {x["id"]: x for x in doc["domains"]}
    shift = domains["marker:0f1e2d3c-4b5a-4968-8776-655443322110"]
    assert shift["members"] == ["mu2e-mgr-01.fnal.gov", "mu2e-trk-01.fnal.gov"]
    assert shift["primary"] == "mu2e-mgr-01.fnal.gov" and shift["consistent"] is True
    assert domains["nfs:mu2e-mgr-01.fnal.gov:1342177401"]["members"] == ["mu2e-mgr-01.fnal.gov",
                                                                         "mu2e-trk-01.fnal.gov"]


def test_compare_golden(env, tmp_path):
    out1 = tmp_path / "out1"
    assert report(env, "--from-dir", OFFLINE / "run1", "--run-id", "golden-run1", "--out", out1)[0] == 3
    rc, stdout, stderr = report(env, "--from-dir", OFFLINE / "run2", "--run-id", "golden-run2", "--compare",
                                out1 / "report.json", "--out", tmp_path / "out2")
    assert rc == 3, stderr
    golden("run2-compare.txt", stdout)
    doc = json.loads((tmp_path / "out2" / "report.json").read_text())
    assert d.validate(doc, "fleet-report-v1") == []
    changes = doc["summary"]["changes"]
    assert changes["against"] == "golden-run1" and doc["run"]["compare"] == "golden-run1"
    assert changes["added"] == ["mu2edaq@mu2e-dcs-01.fnal.gov"]
    assert changes["removed"] == ["mu2edaq@mu2edaq04.fnal.gov", "mu2eshift@mu2edaq04.fnal.gov",
                                  "mu2etrk@mu2edaq04.fnal.gov"]
    by_key = {c["key"]: c for c in changes["changed"]}
    assert by_key["mu2eshift@mu2e-mgr-01.fnal.gov"]["version"] == ["v0.9.0", "v0.9.1"]
    assert by_key["mu2eshift@mu2e-mgr-01.fnal.gov"]["resolved_issues"] == ["W_UPDATE_AVAILABLE"]
    assert by_key["mu2edaq@mu2e-mc1-worker-05.fnal.gov"]["symbol"] == ["~", "."]
    assert "<h2>Changes since run golden-run1</h2>" in (tmp_path / "out2" / "report.html").read_text()


def test_json_on_stdout(env):
    rc, stdout, stderr = report(env, "--from-dir", OFFLINE / "run2", "--json", "--fail-on", "never")
    assert rc == 0, stderr
    doc = json.loads(stdout)
    assert doc["schema"] == "mu2edaq-dotfiles/fleet-report/1"
    assert d.validate(doc, "fleet-report-v1") == []


def test_raw_records_round_trip(env, tmp_path):
    """--out DIR/raw is a valid --from-dir input and reproduces the same targets."""
    report(env, "--from-dir", OFFLINE / "run1", "--run-id", "a", "--out", tmp_path / "a")
    report(env, "--from-dir", tmp_path / "a", "--run-id", "a", "--out", tmp_path / "b")
    first = json.loads((tmp_path / "a" / "report.json").read_text())
    second = json.loads((tmp_path / "b" / "report.json").read_text())
    for doc in (first, second):
        for t in doc["targets"]:
            t["collector"]["via"] = "file"
    assert first["targets"] == second["targets"]
    assert first["summary"] == second["summary"]
    assert first["domains"] == second["domains"]
    assert sorted(p.name for p in (tmp_path / "b" / "raw").iterdir()) == sorted(
        p.name for p in (OFFLINE / "run1" / "raw").iterdir())


def test_stale_raw_records_are_removed_from_a_reused_out_dir(env, tmp_path):
    out = tmp_path / "out"
    report(env, "--from-dir", OFFLINE / "run1", "--out", out)
    assert (out / "raw" / "mu2edaq@mu2edaq04.fnal.gov.json").exists()
    (out / "raw" / "notes.txt").write_text("operator notes\n")
    report(env, "--from-dir", OFFLINE / "run2", "--out", out)
    assert not (out / "raw" / "mu2edaq@mu2edaq04.fnal.gov.json").exists()
    assert (out / "raw" / "mu2edaq@mu2e-dcs-01.fnal.gov.json").exists()
    assert (out / "raw" / "notes.txt").exists()  # only raw records are pruned
    assert oct(out.stat().st_mode & 0o777) == "0o700"


def test_bare_status_documents(env, tmp_path):
    src = tmp_path / "status"
    good = d.clean_status(host="mu2e-trk-01.fnal.gov", account="mu2etrk", version="v0.9.1", commit="2" * 40)
    good["host_class"] = "mc2"
    d.write_json(src / "a.json", good)
    d.write_json(src / "b.json", d.clean_status(host="mu2e-mgr-01.fnal.gov", account="mu2eshift"))
    d.write_json(src / "junk.json", {"hello": 1})
    (src / "broken.json").write_text("{not json")
    rc, stdout, stderr = report(env, "--from-dir", src, "--json")
    doc = json.loads(stdout)
    assert [t["key"] for t in doc["targets"]] == ["mu2eshift@mu2e-mgr-01.fnal.gov", "mu2etrk@mu2e-trk-01.fnal.gov"]
    assert all(t["collected"] and t["collector"]["via"] == "file" for t in doc["targets"])
    assert any("junk.json" in w for w in doc["run"]["warnings"])
    assert any("broken.json" in w for w in doc["run"]["warnings"])
    assert doc["repo"]["latest"] is None  # no _run.json: the latest release is unknown offline
    assert doc["summary"]["by_severity"] == {"error": 0, "warn": 0, "info": 0}
    assert rc == 0, stderr  # skipped files are run warnings; they do not change the exit code


# --------------------------------------------------------------------------------------------------------------
# exit codes (DESIGN C.2) and --fail-on
# --------------------------------------------------------------------------------------------------------------
def _dir_with(tmp_path, name, docs):
    target = tmp_path / name / "raw"
    for doc in docs:
        d.write_json(target / ("%s.json" % doc["key"]), doc)
    d.write_json(target / "_run.json", make_fixtures.run_file(name))
    return tmp_path / name


def healthy(host="mu2e-mgr-01.fnal.gov", account="mu2eshift"):
    return d.clean_status(host=host, account=account, version="v0.9.1", commit="2" * 40)


@pytest.mark.parametrize("fail_on,clean,warn,error,incomplete", [
    ("warn", 0, 1, 2, 3), ("error", 0, 0, 2, 3), ("never", 0, 0, 0, 0)])
def test_exit_codes(env, tmp_path, fail_on, clean, warn, error, incomplete):
    ok = d.raw_record(healthy(), "mu2e-mgr-01.fnal.gov", "mu2eshift")
    warned = healthy(account="mu2edaq")
    warned["vault"]["token_file"] = True
    warning = d.raw_record(warned, "mu2e-mgr-01.fnal.gov", "mu2edaq")
    broken = healthy(account="mu2etrk")
    broken["clone"]["ok"] = False
    erroring = d.raw_record(broken, "mu2e-mgr-01.fnal.gov", "mu2etrk")
    down = d.raw_record(None, "mu2edaq04.fnal.gov", "mu2edaq", reach="timeout", host_class="teststand")
    absent = d.raw_record(None, "mu2e-trk-01.fnal.gov", "mu2edaq", absent=True)
    cases = [(clean, [ok, absent]), (warn, [ok, warning]), (error, [ok, warning, erroring]),
             (incomplete, [ok, warning, erroring, down])]
    for index, (expected, docs) in enumerate(cases):
        rc, stdout, stderr = report(env, "--from-dir", _dir_with(tmp_path, "c%d" % index, docs), "--fail-on", fail_on)
        assert rc == expected, (fail_on, index, stdout, stderr)


def test_fail_on_from_the_environment_and_the_command_line(env, tmp_path):
    warned = healthy()
    warned["vault"]["token_file"] = True
    src = _dir_with(tmp_path, "w", [d.raw_record(warned, "mu2e-mgr-01.fnal.gov", "mu2eshift")])
    assert report(env, "--from-dir", src)[0] == 1
    env_error = dict(env, MU2EDAQ_DOTFILES_REPORT_FAIL_ON="error")
    assert d.run_report(["--from-dir", src], env_error)[0] == 0
    assert d.run_report(["--from-dir", src, "--fail-on", "warn"], env_error)[0] == 1  # command line wins
    (Path(env["HOME"]) / ".config" / "mu2edaq" / "bootstrap").mkdir(parents=True)
    (Path(env["HOME"]) / ".config" / "mu2edaq" / "bootstrap" / "fleet.yaml").write_text(
        "report:\n  fail_on: never\n  checks: [dotfiles]\n")
    rc, stdout, _ = report(env, "--from-dir", src)
    assert rc == 0 and "checks dotfiles," in stdout  # YAML layer
    rc, stdout, _ = report(env, "--show-config")
    assert rc == 0 and "report_fail_on" in stdout and "fleet.yaml:report.fail_on" in stdout


def test_checks_limit_the_report(env, tmp_path):
    doc = healthy()
    doc["vault"]["token_file"] = True
    doc["integrity"]["modified"] = [".bashrc"]
    src = _dir_with(tmp_path, "k", [d.raw_record(doc, "mu2e-mgr-01.fnal.gov", "mu2eshift")])
    rc, stdout, _ = report(env, "--from-dir", src, "--checks", "vault", "--json")
    out = json.loads(stdout)
    (target,) = out["targets"]
    assert [i["code"] for i in target["issues"]] == ["W_SHARED_VAULT_TOKEN"]
    assert target["dotfiles"] is None and target["kerberos"] is None and target["vault_token"]["file"] is True
    assert out["run"]["checks"] == ["vault"]


@pytest.mark.parametrize("args,message", [
    (["--bogus"], "unrecognized arguments"),
    (["--local", "--from-dir", "x"], "mutually exclusive"),
    (["--from-dir", "OFFLINE1", "--hosts", "mu2e-*"], "selection options do not apply"),
    (["--from-dir", "/nonexistent/mu2edaq-report"], "no such directory"),
    (["--from-dir", "OFFLINE1", "--checks", "dotfile"], "unknown check"),
    (["--from-dir", "OFFLINE1", "--compare", "OFFLINE1/raw/_run.json"], "is not a mu2edaq-dotfiles/fleet-report/1"),
    (["--from-dir", "OFFLINE1", "--fail-on", "sometimes"], "invalid choice"),
    (["--from-dir", "OFFLINE1", "--run-id", "a b"], "--run-id"),
    (["--from-dir", "OFFLINE1", "--ssh-probe-dest", "-oProxyCommand=x"], "--ssh-probe-dest"),
    (["--from-dir", "OFFLINE1", "--access", "sometimes"], "invalid choice"),
])
def test_usage_errors_exit_64(env, args, message):
    args = [a.replace("OFFLINE1", str(OFFLINE / "run1")) for a in args]
    rc, stdout, stderr = report(env, *args)
    assert rc == 64, (stdout, stderr)
    assert message in stderr
    assert stdout == ""


def test_configuration_errors_exit_64_before_any_session(env, tmp_path):
    inventory = d.write_inventory(tmp_path / "inv.yaml", [("mu2e-mgr-01.fnal.gov", "DAQ Control", None)])
    base = ["--inventory", inventory, "--source", d.STUB_TREE, "--skip-release-check", "--hosts", "mu2e-mgr-01"]
    for extra, message in ((["--per-jump", "9"], "per_jump must be at most 8"),
                           (["--parallel", "0"], "Limits.total must be a positive integer")):
        rc, stdout, stderr = report(env, *(base + extra))
        assert rc == 64 and message in stderr, (extra, stderr)
    (Path(env["HOME"]) / ".config" / "mu2edaq" / "bootstrap").mkdir(parents=True)
    (Path(env["HOME"]) / ".config" / "mu2edaq" / "bootstrap" / "fleet.yaml").write_text(
        "access_order:\n  mgr: [login, sudo]\n")
    rc, stdout, stderr = report(env, *base)
    assert rc == 64 and "unknown access mode 'sudo'" in stderr, stderr


def test_version_and_help(env):
    rc, stdout, _ = report(env, "--version")
    assert rc == 0 and stdout.startswith("mu2edaq-dotfiles-report ")
    rc, stdout, _ = report(env, "--help")
    assert rc == 0
    for option in ("--local", "--from-dir", "--compare", "--checks", "--out", "--fail-on", "--all-accounts",
                   "--access", "--jump-user", "--per-jump", "--operator-principal"):
        assert option in stdout, option


# --------------------------------------------------------------------------------------------------------------
# HTML (H-15)
# --------------------------------------------------------------------------------------------------------------
URL_ATTRS = {"src", "href", "action", "formaction", "srcset", "poster", "data", "background", "cite", "longdesc",
             "manifest", "xlink:href", "ping", "icon", "codebase", "archive", "usemap"}
LOADING_TAGS = {"link", "img", "iframe", "frame", "object", "embed", "base", "audio", "video", "source", "track",
                "form", "applet", "portal", "picture"}
VOID = {"meta", "br", "input", "hr", "wbr", "img", "link", "col", "area", "base", "embed", "param", "source", "track"}


class _Checker(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.errors = []
        self.tags = []
        self.styles = []
        self.scripts = []
        self.metas = []
        self.text = []
        self._in = None
        self.doctype = None

    def handle_decl(self, decl):
        self.doctype = decl

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        for name, value in attrs:
            if name.lower() in URL_ATTRS or name.lower().startswith("on") and "http" in (value or ""):
                self.errors.append("attribute %s=%r on <%s>" % (name, value, tag))
            if value and re.search(r"^\s*(javascript:|data:|//)", value, re.I):
                self.errors.append("URL-like attribute value %r" % value)
        if tag in LOADING_TAGS:
            self.errors.append("loading element <%s>" % tag)
        if tag == "script" and dict(attrs).get("src") is not None:
            self.errors.append("external script")
        if tag == "meta":
            self.metas.append(dict(attrs))
        if tag in ("style", "script"):
            self._in = tag
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        self._in = None
        if not self.stack or self.stack[-1] != tag:
            self.errors.append("unbalanced </%s> (open: %s)" % (tag, self.stack[-3:]))
        else:
            self.stack.pop()

    def handle_data(self, data):
        if self._in == "style":
            self.styles.append(data)
        elif self._in == "script":
            self.scripts.append(data)
        else:
            self.text.append(data)


def check_html(text, doc):
    parser = _Checker()
    parser.feed(text)
    parser.close()
    assert parser.errors == []
    assert parser.stack == [], "unclosed: %s" % parser.stack
    assert parser.doctype and parser.doctype.lower() == "doctype html"
    # no external URL at all, not even as text
    assert "://" not in text
    assert not re.search(r"""(?:src|href)\s*=""", text, re.I)
    css = "\n".join(parser.styles)
    js = "\n".join(parser.scripts)
    assert css and js
    assert "url(" not in css and "@import" not in css
    for forbidden in ("fetch(", "XMLHttpRequest", "import(", "sendBeacon", "WebSocket", "EventSource", "new Image",
                      ".src", "location.href", "window.open", "eval("):
        assert forbidden not in js, forbidden
    csp = [m for m in parser.metas if m.get("http-equiv", "").lower() == "content-security-policy"]
    assert csp and "default-src 'none'" in csp[0]["content"]
    assert not [m for m in parser.metas if m.get("http-equiv", "").lower() == "refresh"]
    # light and dark themes
    assert "prefers-color-scheme: dark" in css
    assert ':root[data-theme="dark"]' in css and ':root:not([data-theme="light"])' in css
    assert 'id="theme-toggle"' in text
    # server-side rendered: every target and every matrix row is there without any script
    body = "\n".join(parser.text)
    for target in doc["targets"]:
        assert target["key"] in body
    for row in doc["summary"]["matrix"]["rows"]:
        assert row["group"] in body
    assert "<noscript>" in text
    for section in ("Group &times; account matrix", "Issues", "Targets (", "Hosts (", "Home domains"):
        assert section in text


def test_html_strips_url_schemes():
    from mu2edaq_bootstrap.report.render_html import strip_schemes

    assert strip_schemes("https://github.com/Mu2e/x.git and ssh://g@h/x") == "github.com/Mu2e/x.git and g@h/x"


# --------------------------------------------------------------------------------------------------------------
# H-17 offline: dirty inputs, clean outputs
# --------------------------------------------------------------------------------------------------------------
def dirty_material():
    tag = secrets.token_hex(4)
    return {
        "person": "zz%s@FNAL.GOV" % tag,
        "person_instance": "zz%s/root@FNAL.GOV" % tag,
        "email": "zz%s.person@fnal.gov" % tag,
        "api_key": "sk-%s" % secrets.token_hex(16),
        "vault_token": "hvs.%s" % secrets.token_hex(20),
        "gh_token": "ghp_%s" % secrets.token_hex(20),
        "plain": "plainsecret%s" % secrets.token_hex(8),
        "name": "Zz%s Person" % tag,
    }


def dirty_status(m):
    doc = healthy()
    doc["kerberos"]["k5login"]["principals"] = [m["person"], m["person_instance"]]
    doc["kerberos"]["keytab"]["files"][0]["principals"] = [GROUP_PRINCIPAL, m["person"]]
    doc["kerberos"]["ccache"]["principal"] = m["person"]
    doc["kerberos"]["tickets"] = [m["person_instance"]]
    doc["git"]["user_email"] = m["email"]
    doc["git"]["user_name"] = m["name"]
    doc["vault"]["token"] = m["vault_token"]
    doc["secrets_scan"]["files"] = [{"path": ".profile", "count": 2, "names": ["LITELLM_API_KEY"],
                                     "values": [m["api_key"]]}]
    doc["secrets_scan"]["findings"] = 2
    doc["secrets_scan"]["secrets_env"]["values"] = {"X_TOKEN": m["gh_token"]}
    doc["issues"] = [{"code": "W_SECRET_IN_DOTFILE", "severity": "warn",
                      "detail": "export LITELLM_API_KEY=%s in .profile (by %s)" % (m["plain"], m["person"]),
                      "hint": "rotate %s; ask %s" % (m["gh_token"], m["email"]), "raw": m["api_key"]}]
    doc["legacy"]["files"] = [{"path": ".profile", "class": "hand-edited", "sha256": None,
                               "note": "PASSWORD=%s" % m["plain"]}]
    return doc


def scan(text, m):
    return [key for key, value in m.items() if value in text]


def test_h17_no_principal_or_secret_in_any_offline_output(env, tmp_path):
    m = dirty_material()
    record = d.raw_record(dirty_status(m), "mu2e-mgr-01.fnal.gov", "mu2eshift",
                          facts={"hostname": "mu2e-mgr-01.fnal.gov", "note": "ticket of %s" % m["person"],
                                 "sessions": "1"})
    record["stderr"] = "debug: API_TOKEN=%s user %s" % (m["api_key"], m["person"])
    failed = d.raw_record(None, "mu2e-trk-01.fnal.gov", "mu2eshift", reach="ok",
                          error="kinit %s failed with %s; GITHUB_TOKEN=%s" % (m["person"], m["vault_token"],
                                                                              m["plain"]))
    bare = dirty_status(m)
    bare["host"], bare["short"], bare["account"] = "mu2e-dcs-01.fnal.gov", "mu2e-dcs-01", "mu2edcs"
    src = tmp_path / "dirty" / "raw"
    d.write_json(src / "mu2eshift@mu2e-mgr-01.fnal.gov.json", record)
    d.write_json(src / "mu2eshift@mu2e-trk-01.fnal.gov.json", failed)
    d.write_json(src / "status-dcs.json", bare)
    d.write_json(src / "_run.json", make_fixtures.run_file("dirty"))
    out = tmp_path / "out"
    rc, stdout, stderr = report(env, "--from-dir", tmp_path / "dirty", "--out", out)
    assert rc in (1, 2, 3), stderr
    outputs = {"stdout": stdout, "stderr": stderr}
    for path in sorted(out.rglob("*")):
        if path.is_file():
            outputs[str(path.relative_to(out))] = path.read_text()
    rc, stdout, stderr = report(env, "--from-dir", tmp_path / "dirty", "--json")
    outputs["json-stdout"] = stdout
    assert set(outputs) >= {"report.json", "report.txt", "report.html", "raw/_run.json",
                            "raw/mu2eshift@mu2e-mgr-01.fnal.gov.json", "raw/mu2edcs@mu2e-dcs-01.fnal.gov.json"}
    leaks = {name: scan(text, m) for name, text in outputs.items() if scan(text, m)}
    assert leaks == {}
    doc = json.loads(outputs["report.json"])
    assert d.validate(doc, "fleet-report-v1") == []
    shift = [t for t in doc["targets"] if t["key"] == "mu2eshift@mu2e-mgr-01.fnal.gov"][0]
    assert shift["kerberos"]["keytab"]["files"][0]["principals"] == [GROUP_PRINCIPAL]  # kept: a group principal
    assert shift["kerberos"]["keytab"]["files"][0]["unknown"] == 1  # the person entry is only counted
    assert sorted(shift["kerberos"]["k5login"]) == ["duplicates", "malformed", "mode", "owner_ok", "present",
                                                    "principals_count"]
    assert "<principal>" in outputs["report.txt"] or "<principal>" in outputs["report.json"]
