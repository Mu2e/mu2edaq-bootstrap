"""Stream A4: the real "mu2edaq-dotfiles status --json" against stream D's schema
share/schema/status-v1.json, and INSTALLED.json against D's share/schema/installed-v1.json
(D.md section 2 and request D-4).

The schemas are read from this repository once D is merged, before that from D's worktree, or
from $MU2EDAQ_TEST_SCHEMA_DIR (a directory mounted into a test container); the tests skip when
none exists (tests/fixtures/A4/a4_schema.py). Each status document is produced by the real
installer in a scenario that reaches a different set of optional fields and nulls: a
never-installed home seen from a staged tree (the report's 14.3 payload), a clean install, an
install with every kind of finding, a dangling current and a corrupt MANIFEST. For each: stdout
is exactly one JSON document, the document validates, status changed nothing in the home, and
no principal other than a group service principal appears.
"""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A4"))
import a4_helpers as h  # noqa: E402
import a4_schema as js  # noqa: E402

pytestmark = pytest.mark.shell

STATUS_SCHEMA = js.schema_path("status-v1.json")
INSTALLED_SCHEMA = js.schema_path("installed-v1.json")
need_status = pytest.mark.skipif(STATUS_SCHEMA is None, reason="share/schema/status-v1.json (stream D) not found")
need_installed = pytest.mark.skipif(INSTALLED_SCHEMA is None,
                                    reason="share/schema/installed-v1.json (stream D) not found")

GROUP = "mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV"
PERSONS = ("alice@FNAL.GOV", "bob@FNAL.GOV", "carol@FNAL.GOV")
SECRETS = ("sk-fake-a4-test-0000-value", "fake-a4-pw", "plainfakeA4", "not-a-real-token-a4")
#: user@REALM with an upper-case realm (a Kerberos principal shape); group principals have a "/".
PRINCIPAL_RE = re.compile(r"[A-Za-z0-9._/+-]+@[A-Z0-9][A-Z0-9.-]*[A-Z0-9]")
PACKAGES = ("pkgx\tfile:///nonexistent/pkgx\tt01.00.00\t./install.sh\t-\t-\n"
            "pkgy\thttps://github.com/Mu2e/pkgy.git\t-\t./install.sh\t-\t-\n")
TOOLS = "nosuchtool-a4\t1\t-\tnone\t-\t-\t-\t-\nsh\t1\t-\tnone\t-\t-\t-\t-\ngit\t1\t2.0\tnone\t-\t-\t-\t-\n"


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    r = h.Repo(tmp_path_factory.mktemp("a4schema") / "repo")
    r.release("0.9.0", tools_tsv=TOOLS, packages_tsv=PACKAGES)
    return r


def _status(home, tmp_path, script=None, extra=(), env=None):
    r = h.run_df(home, ["status", "--json", "--no-network"] + list(extra), tmp_path, script=script, env=env)
    assert r.rc in (0, 1), r
    doc = json.loads(r.out)  # the whole of stdout: exactly one JSON document
    assert isinstance(doc, dict) and doc["exit_code"] == r.rc
    return r, doc


def _no_foreign_principals(r):
    for stream in (r.out, r.err):
        for token in PRINCIPAL_RE.findall(stream):
            assert "/" in token.split("@")[0], "a non-group principal in the output: %r" % token
        for word in PERSONS + SECRETS:
            assert word not in stream, word


def _valid(doc):
    errors = js.validate(doc, js.load(STATUS_SCHEMA))
    assert errors == [], "\n".join(errors)


def _fake_cache(path, principal, expires):
    path.parent.mkdir(parents=True, exist_ok=True)
    now = int(time.time())
    path.write_text("fake-krb5-ccache 1\nprincipal %s\nissued %d\nexpires %d\n" % (principal, now - 60, now + expires))
    os.chmod(str(path), 0o600)


def _person_material(home, tmp_path):
    """Principals, secrets and caches that status must count or classify, never print."""
    (home / ".k5login").write_text("%s\n%s\nnot a principal\n%s\n" % (PERSONS[0], GROUP, PERSONS[0]))
    krb = home / ".krb5"
    krb.mkdir(exist_ok=True)
    (krb / "mu2etest.keytab").write_text("2 %s\n2 %s\n" % (GROUP, PERSONS[1]))
    os.chmod(str(krb / "mu2etest.keytab"), 0o640)
    uid = os.getuid()
    _fake_cache(tmp_path / "krb5root" / "tmp" / ("krb5cc_%d" % uid), PERSONS[2], 3600)
    _fake_cache(tmp_path / "ccache" / ("krb5cc_%d_mu2e_old" % uid), GROUP, -3600)
    (home / ".vault-token").write_text(SECRETS[3] + "\n")


@need_status
def test_never_installed_home_from_a_staged_tree(tmp_path):
    stage = h.build_tree(tmp_path / "payload", tools_tsv=TOOLS, packages_tsv=PACKAGES)
    home = h.new_home(tmp_path)
    (home / ".bashrc").write_bytes((h.LEGACY / "bashrc.pristine").read_bytes())
    (home / ".profile").write_bytes((h.LEGACY / "profile.secrets").read_bytes())
    (home / ".bash_profile").write_bytes((h.LEGACY / "bash_profile.controlroom").read_bytes())
    (home / ".tcshrc").write_text("set prompt='%n> '\n")
    (home / "bin").mkdir()
    (home / "bin" / "get_krb_principal.sh").write_text("#!/bin/sh\n")
    _person_material(home, tmp_path)
    before = h.snapshot(home)
    r, doc = _status(home, tmp_path, script=stage / "runtime" / "bin" / "mu2edaq-dotfiles",
                     extra=["--source", str(stage), "--operator-principal", PERSONS[1]])
    _valid(doc)
    assert h.snapshot(home) == before
    _no_foreign_principals(r)
    assert doc["installed"] is False and doc["home_id"] is None and doc["kerberos"]["k5login"]["operator_listed"] is False
    assert doc["kerberos"]["ccache"]["shared_has_person"] is True and doc["kerberos"]["keytab"]["files"][0]["unknown"] == 1


@need_status
@pytest.mark.parametrize("operator", [False, True], ids=["plain", "operator-principal"])
def test_a_home_that_does_not_exist(tmp_path, operator):
    """The document status prints for a missing home (exit 4, INTERFACES 9.4) is a valid status/1 document."""
    stage = h.build_tree(tmp_path / "payload", tools_tsv=TOOLS, packages_tsv=PACKAGES)
    home = tmp_path / "home" / "mu2ecrv"
    extra = ["--operator-principal", PERSONS[1]] if operator else []
    r = h.run_df(home, ["status", "--json", "--no-network", "--source", str(stage)] + extra, tmp_path,
                 script=stage / "runtime" / "bin" / "mu2edaq-dotfiles")
    assert r.rc == 4 and r.err == "", r
    doc = json.loads(r.out)
    _valid(doc)
    _no_foreign_principals(r)
    assert doc["home_stat"]["exists"] is False and doc["exit_code"] == 4 and doc["issues"] == []
    assert ("operator_listed" in doc["kerberos"]["k5login"]) is operator
    assert not os.path.lexists(str(home))


@need_status
@pytest.mark.skipif(os.geteuid() == 0, reason="root enters a mode 0000 directory")
def test_a_home_the_account_cannot_enter(tmp_path):
    """The document for a home the account cannot enter (exit 4, home_stat.enterable false, INTERFACES 9.4)."""
    stage = h.build_tree(tmp_path / "payload", tools_tsv=TOOLS, packages_tsv=PACKAGES)
    home = h.new_home(tmp_path)
    os.chmod(str(home), 0o000)
    try:
        r = h.run_df(home, ["status", "--json", "--no-network", "--source", str(stage), "--operator-principal",
                            PERSONS[1]], tmp_path, script=stage / "runtime" / "bin" / "mu2edaq-dotfiles",
                     env={"SHIM_ID_UID": str(os.getuid() + 1)})
    finally:
        os.chmod(str(home), 0o755)
    assert r.rc == 4 and r.err == "", r
    doc = json.loads(r.out)
    _valid(doc)
    _no_foreign_principals(r)
    assert doc["home_stat"]["enterable"] is False and doc["home_stat"]["mode"] == "0000"
    bad = json.loads(r.out)
    bad["home_stat"]["enterable"] = "no"
    assert js.validate(bad, js.load(STATUS_SCHEMA)), "enterable is a boolean or null"


@need_status
def test_clean_install(tmp_path, repo):
    home = h.new_home(tmp_path)
    h.clone_into(repo.path, home, "v0.9.0")
    assert h.install(home, tmp_path).rc == 0
    r, doc = _status(home, tmp_path)
    _valid(doc)
    _no_foreign_principals(r)
    r, doc = _status(home, tmp_path, extra=["--operator-principal", PERSONS[0]])
    _valid(doc)
    assert "operator_listed" in doc["kerberos"]["k5login"]


@need_status
def test_install_with_every_kind_of_finding(tmp_path, repo):
    home = h.new_home(tmp_path)
    (home / ".bashrc").write_bytes((h.LEGACY / "bashrc.pristine").read_bytes())
    (home / ".aliases").write_text("alias ll='ls -l'\n")
    h.clone_into(repo.path, home, "v0.9.0")
    assert h.install(home, tmp_path).rc == 0
    rid = h.current_id(home)
    _person_material(home, tmp_path)
    mu = h.mu(home)
    (home / ".bash_profile").write_text("# edited by hand\n")
    (home / ".tcshrc").write_text("# shadow\n")
    (mu / "releases" / rid / "sh.d" / "99-planted.sh").write_text(": planted\n")
    (mu / "releases" / "v0.9.1-20991231T000000Z.tmp").mkdir()
    (mu / "disable").write_text("")
    (mu / "disable.mu2e-trk-01").write_text("")
    (mu / "local").mkdir(exist_ok=True)
    (mu / "local" / "interactive.sh").write_text("if then fi\n")
    (mu / "secrets.env").write_text("A4_TOKEN='%s'\n" % SECRETS[0])
    os.chmod(str(mu / "secrets.env"), 0o644)
    state = mu / "state"
    (state / "latest").write_text("ok-unverified v0.9.5 - - %d mu2e-trk-02\n" % time.time())
    (state / "update-snooze").write_text("v0.9.5 %d anorman@mu2e-trk-01\n" % (time.time() + 600))
    p = subprocess.Popen(["/bin/sh", "-c", "exit 0"])
    p.wait()
    (state / "check.lock").mkdir()
    (state / "check.lock" / ("owner.mu2e-trk-01.%d" % p.pid)).write_text(
        "host=mu2e-trk-01\npid=%d\nstarted=%d\nperson=-\nversion=-\ncmd=x\n" % (p.pid, time.time()))
    (home / ".ssh" / "config.local").write_text("Host calo-01\n    HostName elsewhere\n")
    (home / ".ssh" / "id_a4").write_text("not a key\n")
    os.chmod(str(home / ".ssh" / "id_a4"), 0o644)
    (home / ".gitconfig.local").write_text("[user]\n\tname = Someone\n")
    gh = home / ".config" / "gh"
    gh.mkdir(parents=True)
    (gh / "hosts.yml").write_text("github.com: {}\n")
    before = h.snapshot(home)
    r, doc = _status(home, tmp_path, extra=["--operator-principal", PERSONS[0]],
                     env={"KRB5CCNAME": "FILE:/nonexistent/krb5cc_a4"})
    _valid(doc)
    assert h.snapshot(home) == before
    _no_foreign_principals(r)
    codes = {i["code"] for i in doc["issues"]}
    assert {"W_DRIFT", "W_TCSHRC_SHADOW", "E_INSTALL_FAILED", "E_LOCK_STALE", "W_DISABLED", "E_RC_SYNTAX",
            "W_SECRET_IN_DOTFILE", "W_UPDATE_AVAILABLE", "W_SSH_EXPECTATION", "W_SSH_PERMS", "W_CCACHE_SHARED",
            "W_STALE_CACHES", "W_K5LOGIN_MALFORMED", "W_KEYTAB_PERMS", "W_KEYTAB_PRINCIPAL_UNKNOWN",
            "W_SHARED_VAULT_TOKEN", "W_TOOL_MISSING", "W_LEGACY_FILES"} <= codes, codes
    assert doc["git"]["user_block"] is True and doc["git"]["gh"]["hosts_yml"] is True
    assert doc["legacy"]["files"] == [] or all(f["path"] == ".aliases" for f in doc["legacy"]["files"])


@need_status
def test_dangling_current_and_corrupt_manifest(tmp_path, repo):
    home = h.new_home(tmp_path)
    h.clone_into(repo.path, home, "v0.9.0")
    assert h.install(home, tmp_path).rc == 0
    rid = h.current_id(home)
    (h.mu(home) / "releases" / rid / "MANIFEST").write_text("garbage\n")
    r, doc = _status(home, tmp_path)
    _valid(doc)
    assert doc["integrity"]["status"] == "manifest-corrupt"
    link = h.mu(home) / "current"
    link.unlink()
    os.symlink("releases/v9.9.9-20991231T000000Z", str(link))
    r, doc = _status(home, tmp_path, env={"MU2EDAQ_DOTFILES_DISABLE": "1"})
    _valid(doc)
    assert doc["safe_mode"]["current"] == "dangling" and doc["safe_mode"]["reason"] == "env"


@need_installed
def test_installed_json_validates(tmp_path, repo):
    """D-4: empty SIGNER_FPR and DEPLOY_RUN are JSON null, never ""."""
    schema = js.load(INSTALLED_SCHEMA)
    home = h.new_home(tmp_path)
    h.clone_into(repo.path, home, "v0.9.0")
    assert h.install(home, tmp_path, extra_args=["--deploy-run", "20261208T150405Z-r1"]).rc == 0
    doc = json.loads((h.mu(home) / "current" / "INSTALLED.json").read_text())
    assert js.validate(doc, schema) == []
    assert doc["deploy_run"] == "20261208T150405Z-r1" and doc["signer_fpr"] == h.TEST_FPR
    # A dev install from a git working tree: no signer, no deploy run.
    dev = h.new_home(tmp_path, "mu2edev")
    r = h.run_df(dev, ["install", "--source", str(repo.path), "--allow-unsigned-dev", "--json", "--no-packages"],
                 tmp_path, script=repo.path / "runtime" / "bin" / "mu2edaq-dotfiles")
    assert r.rc == 0, r
    doc = json.loads((h.mu(dev) / "current" / "INSTALLED.json").read_text())
    assert doc["signer_fpr"] is None and doc["deploy_run"] is None and doc["version"].startswith("dev-")
    assert js.validate(doc, schema) == []


@need_installed
def test_installed_json_of_a_plain_tree_has_a_null_commit(tmp_path):
    """A dev install from a plain tree (no git) has no commit: A4 writes null, which
    installed-v1.json allows for exactly that case (A4 hand-off R11, reconciled by stream X)."""
    tree = h.build_tree(tmp_path / "plain")
    home = h.new_home(tmp_path)
    r = h.run_df(home, ["install", "--source", str(tree), "--allow-unsigned-dev", "--json", "--no-packages"],
                 tmp_path, script=tree / "runtime" / "bin" / "mu2edaq-dotfiles")
    assert r.rc == 0, r
    doc = json.loads((h.mu(home) / "current" / "INSTALLED.json").read_text())
    assert doc["commit"] is None and doc["signer_fpr"] is None
    assert js.validate(doc, js.load(INSTALLED_SCHEMA)) == []
    doc["commit"] = ""  # an empty string is still not a commit
    assert [e.split(":")[0] for e in js.validate(doc, js.load(INSTALLED_SCHEMA))] == ["/commit"]


@need_status
def test_the_validator_catches_contract_breaks(tmp_path):
    """The validator is not a rubber stamp: each break of the contract is caught."""
    stage = h.build_tree(tmp_path / "payload")
    home = h.new_home(tmp_path)
    _r, doc = _status(home, tmp_path, script=stage / "runtime" / "bin" / "mu2edaq-dotfiles",
                      extra=["--operator-principal", PERSONS[0]])
    schema = js.load(STATUS_SCHEMA)
    assert js.validate(doc, schema) == []
    breaks = [
        lambda d: d.update(extra_key=1),
        lambda d: d.pop("ssh"),
        lambda d: d["kerberos"]["keytab"].update(files=[{"name": "x.keytab", "mode": "0600", "owner_ok": True,
                                                         "principals": [PERSONS[0]], "unknown": 0}]),
        lambda d: d["kerberos"]["k5login"].update(operator_listed=None),
        lambda d: d["kerberos"].update(realm="FNAL.GOV"),
        lambda d: d["issues"].append({"code": "W_DRIFT", "severity": "error", "detail": "", "hint": ""}),
        lambda d: d["vault"].update(token_env=True),
        lambda d: d.update(version="0.9.0"),
    ]
    for brk in breaks:
        bad = json.loads(json.dumps(doc))
        brk(bad)
        assert js.validate(bad, schema), "not caught: %s" % brk
    if INSTALLED_SCHEMA is not None:
        inst = {"schema": "mu2edaq-dotfiles/installed/1", "version": "v0.9.0", "commit": "1" * 40,
                "release_id": "v0.9.0-20261208T150405Z", "installed_at": "2026-12-08T15:04:05Z",
                "installed_by": "unknown@mu2e-trk-01", "account": "mu2etest", "host_class": "mc2", "stub_api": "1",
                "signer_fpr": None, "deploy_run": None, "manifest_sha256": "f" * 64}
        assert js.validate(inst, js.load(INSTALLED_SCHEMA)) == []
        assert js.validate(dict(inst, signer_fpr=""), js.load(INSTALLED_SCHEMA))
        assert js.validate(dict(inst, deploy_run=""), js.load(INSTALLED_SCHEMA))
