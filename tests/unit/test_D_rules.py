"""H-15 (rules part): the rules table of DESIGN C.2 and the issue derivation of report/rules.py.

Every code the report can derive from a status document, from coverage or from operator-side knowledge has a
case here; the golden file pins the issues of the run1 fixtures (MU2EDAQ_UPDATE_GOLDEN=1 rewrites it).
"""

import copy
import json
import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "fixtures" / "D"))
import d_helpers as d  # noqa: E402

from mu2edaq_bootstrap.accounts import load_accounts  # noqa: E402
from mu2edaq_bootstrap.report import aggregate, rules  # noqa: E402
from mu2edaq_bootstrap.report.model import Attempt, HostInfo, RunInfo, Target, target_from_raw  # noqa: E402

GOLDEN = REPO / "tests" / "fixtures" / "D" / "golden" / "rules-run1.json"
RUN1 = REPO / "tests" / "fixtures" / "D" / "offline" / "run1" / "raw"
V091 = "v0.9.1"
C091 = "2" * 40
CTX = dict(releases={"v0.9.0": "1" * 40, V091: C091}, latest=V091)


#: config/accounts.yaml, as the CLI reads it: a target's kind (group account or not) comes from there.
ACCOUNTS = load_accounts(REPO / "config" / "accounts.yaml")


def target(status=None, account="mu2eshift", host="mu2e-mgr-01.fnal.gov", cls="mgr", **kw):
    if "kind" not in kw:
        kw["kind"] = ACCOUNTS[account].kind if account in ACCOUNTS else None
    t = Target(host=HostInfo(fqdn=host, short=host.split(".")[0], host_class=cls, groups=("DAQ Control",),
                             jump=kw.pop("jump", None), jump_user=kw.pop("jump_user", None)),
               account=account, **kw)
    t.status = status
    if status is not None and "reach" not in kw:
        t.reach = "ok"
    return t


def ctx(checks=rules.DEFAULT_CHECKS, **kw):
    args = dict(CTX)
    args.update(kw)
    return rules.EvalContext(checks=tuple(checks), **args)


def codes(t, context=None):
    return [i.code for i in rules.evaluate(t, context or ctx())]


def healthy():
    return d.clean_status(version=V091, commit=C091)


def test_rules_table_is_complete_and_sane():
    assert len(rules.RULES) == 50
    for code, rule in rules.RULES.items():
        assert rule.code == code
        assert rule.severity == {"E": "error", "W": "warn", "I": "info"}[code[0]]
        assert rule.check in rules.CHECKS + ("core",)
        assert len(rule.hint) > 20 and rule.hint.endswith("."), code
        assert rule.title


def test_make_issue_uses_the_table():
    issue = rules.make_issue("W_DRIFT", "  .bashrc\n modified ")
    assert issue.to_json() == {"code": "W_DRIFT", "severity": "warn", "detail": ".bashrc modified",
                               "hint": rules.RULES["W_DRIFT"].hint}
    with pytest.raises(KeyError):
        rules.make_issue("W_NOPE", "x")


def test_parse_checks():
    assert rules.parse_checks(None) == rules.DEFAULT_CHECKS
    assert rules.parse_checks(["all"]) == rules.DEFAULT_CHECKS
    assert rules.parse_checks(["all,keytab-kinit"]) == rules.DEFAULT_CHECKS + ("keytab-kinit",)
    assert rules.parse_checks(["ssh", "dotfiles,ssh"]) == ("dotfiles", "ssh")
    assert "ssh-probe" not in rules.parse_checks(["all"])
    with pytest.raises(ValueError):
        rules.parse_checks(["dotfile"])


def test_healthy_target_has_no_issue():
    assert codes(target(healthy())) == []


def mutate(path, value):
    def apply(doc):
        node = doc
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value
        return doc
    return apply


def with_issues(*items):
    return mutate(("issues",), list(items))


CLUSTER_TOOLS = {"name": "mu2edaq-cluster-tools", "ref": "t01.01.01", "present": True, "status": "clean", "rc": 0}


def selector(value, released=True):
    """ssh.selector set to VALUE, on a host whose packages.tsv releases mu2edaq-cluster-tools (or does not)."""
    def apply(doc):
        doc["ssh"]["selector"] = value
        if released:
            doc["packages"]["packages"].append(dict(CLUSTER_TOOLS))
        return doc
    return apply


CASES = [
    # (description, mutation, expected code)
    ("home missing, expected", mutate(("home_stat", "exists"), False), "E_HOME_MISSING"),
    ("home not owned", mutate(("home_stat", "owner_ok"), False), "E_HOME_NOT_OWNED"),
    ("home not writable", mutate(("home_stat", "writable"), False), "E_HOME_NOT_WRITABLE"),
    ("nologin shell", mutate(("shells", "login_ok"), False), "E_SHELL_INVALID"),
    ("git missing", mutate(("git", "version"), None), "E_GIT_MISSING"),
    ("clone broken", mutate(("clone", "ok"), False), "E_CLONE_BROKEN"),
    ("installed commit differs from the tag", mutate(("commit",), "3" * 40), "E_TAG_MISMATCH"),
    ("clone HEAD differs from its tag", mutate(("clone", "head"), "4" * 40), "E_TAG_MISMATCH"),
    ("manifest missing", mutate(("integrity", "status"), "manifest-missing"), "E_MANIFEST_CORRUPT"),
    ("manifest sha mismatch", mutate(("integrity", "manifest_sha256_ok"), False), "E_MANIFEST_CORRUPT"),
    ("rc syntax", mutate(("shells", "syntax"), [{"shell": "tcsh", "file": ".cshrc", "ok": False}]), "E_RC_SYNTAX"),
    ("stale install lock", mutate(("lock", "install"), {"state": "stale", "owner": "x@h:1", "age_s": 4000}),
     "E_LOCK_STALE"),
    ("broken tool", mutate(("packages", "tools"), [{"name": "gh", "required": True, "found": True,
                                                    "version": "1.0", "ok": False, "min_version": "2.0"}]),
     "E_TOOL_BROKEN"),
    ("package status failed", mutate(("packages", "packages"), [{"name": "p", "ref": "t1", "present": True,
                                                                  "status": "error"}]), "E_TOOL_BROKEN"),
    ("integrity check failed", mutate(("integrity", "status"), "error"), "E_TOOL_BROKEN"),
    ("dangling current", mutate(("safe_mode", "current"), "dangling"), "E_INSTALL_FAILED"),
    ("staging left", mutate(("lock", "staging"), [".mu2edaq/releases/v0.9.1-x.tmp"]), "E_INSTALL_FAILED"),
    ("candidate rejected", mutate(("update", "latest"), {"status": "rejected:badsig", "tag": "v0.9.2",
                                                          "commit": None, "checked": 1, "host": "h"}), "E_TRUST"),
    ("signer not pinned", mutate(("trust", "signer_pinned"), False), "E_TRUST"),
    ("no pinned list", mutate(("trust", "pinned"), []), "E_TRUST"),
    ("not installed", lambda s: d.clean_status(installed=False), "W_NOT_INSTALLED"),
    ("drift", mutate(("integrity", "modified"), [".bashrc"]), "W_DRIFT"),
    ("package drift", mutate(("packages", "packages"), [{"name": "p", "ref": "t1", "present": True,
                                                          "status": "drift"}]), "W_DRIFT"),
    ("controlroom block", mutate(("legacy", "controlroom_block"), [".bash_profile"]), "W_LEGACY_BLOCK"),
    ("hand-edited legacy", mutate(("legacy", "files"), [{"path": ".profile", "class": "hand-edited",
                                                         "sha256": None}]), "W_LEGACY_FILES"),
    ("leftover pristine legacy while installed", mutate(("legacy", "files"), [
        {"path": ".aliases", "class": "pristine", "sha256": None}]), "W_LEGACY_FILES"),
    ("stale helpers", mutate(("legacy", "helpers"), ["bin/get_krb_principal.sh"]), "W_LEGACY_FILES"),
    ("keytab missing", mutate(("kerberos", "keytab", "present"), False), "W_KEYTAB_MISSING"),
    ("keytab readable by group", mutate(("kerberos", "keytab", "files"), [
        {"name": "x.keytab", "mode": "0640", "owner_ok": True, "principals": [], "unknown": 0}]), "W_KEYTAB_PERMS"),
    ("unknown keytab principals", mutate(("kerberos", "keytab", "files"), [
        {"name": "x.keytab", "mode": "0600", "owner_ok": True, "principals": [], "unknown": 2}]),
     "W_KEYTAB_PRINCIPAL_UNKNOWN"),
    ("k5login missing", mutate(("kerberos", "k5login"), {"present": False, "mode": None, "owner_ok": None,
                                                          "principals_count": 0, "malformed": 0, "duplicates": 0}),
     "W_K5LOGIN_MISSING"),
    ("k5login group-writable", mutate(("kerberos", "k5login", "mode"), "0664"), "W_K5LOGIN_PERMS"),
    ("k5login foreign owner", mutate(("kerberos", "k5login", "owner_ok"), False), "W_K5LOGIN_PERMS"),
    ("k5login malformed", mutate(("kerberos", "k5login", "malformed"), 1), "W_K5LOGIN_MALFORMED"),
    ("k5login duplicates", mutate(("kerberos", "k5login", "duplicates"), 3), "W_K5LOGIN_MALFORMED"),
    ("ssh dir mode", mutate(("ssh", "dir_ok"), False), "W_SSH_PERMS"),
    ("ssh keys mode", mutate(("ssh", "keys_perms_bad"), 1), "W_SSH_PERMS"),
    ("ssh -G fails", mutate(("ssh", "config_parse_ok"), False), "W_SSH_CONFIG_PARSE"),
    ("ssh expectation", mutate(("ssh", "expectations"), {"checked": 3, "failed": 1, "failures": [
        {"dest": "mu2e-trk-01", "key": "gssapidelegatecredentials", "expected": "no", "actual": "yes"}]}),
     "W_SSH_EXPECTATION"),
    ("ssh-selector missing", selector({"present": False, "config": None}), "W_SSH_SELECTOR"),
    ("ssh-selector config missing", selector({"present": True, "config": None}), "W_SSH_SELECTOR"),
    ("ssh-selector fails", selector({"present": True, "config": "/h/mu2e_daq.yaml", "ok": False}), "W_SSH_SELECTOR"),
    ("required tool missing", mutate(("packages", "tools"), [{"name": "gh", "required": True, "found": False,
                                                              "version": None, "ok": None}]), "W_TOOL_MISSING"),
    ("package not installed", mutate(("packages", "packages"), [{"name": "p", "ref": "t1", "present": False,
                                                                  "status": "not-installed"}]), "W_TOOL_MISSING"),
    ("secret in .profile", mutate(("secrets_scan",), {"files_scanned": 3, "findings": 1, "secrets_env": None,
                                                      "files": [{"path": ".profile", "count": 1}]}),
     "W_SECRET_IN_DOTFILE"),
    ("open secrets.env", mutate(("secrets_scan", "secrets_env"), {"present": True, "mode": "0644", "keys": 1}),
     "W_SECRET_IN_DOTFILE"),
    ("vault token file", mutate(("vault", "token_file"), True), "W_SHARED_VAULT_TOKEN"),
    ("vault unreachable", mutate(("vault", "reachable"), False), "W_VAULT_UNREACHABLE"),
    ("update check failing", mutate(("update", "check_failing"), True), "W_UPDATE_CHECK_FAILING"),
    ("backups large (bytes)", mutate(("backups", "bytes"), rules.BACKUPS_LARGE_BYTES + 1), "W_BACKUPS_LARGE"),
    ("backups large (count)", mutate(("backups", "count"), rules.BACKUPS_LARGE_COUNT + 1), "W_BACKUPS_LARGE"),
    ("home-id for another home", mutate(("home_id",), {"present": True, "valid": False,
                                                       "uuid": "0f1e2d3c-4b5a-4968-8776-655443322110",
                                                       "host": "mu2e-mgr-01", "path": "/home/other", "inode": 7,
                                                       "created": "20261201T120000Z"}), "W_HOME_ID_CONFLICT"),
    ("shared cache person", mutate(("kerberos", "ccache", "shared_has_person"), True), "W_CCACHE_SHARED"),
    ("stale caches", mutate(("kerberos", "ccache", "stale_count"), 4), "W_STALE_CACHES"),
    ("disabled", mutate(("safe_mode",), {"active": True, "reason": "file", "current": "ok"}), "W_DISABLED"),
    ("disabled on this host", mutate(("safe_mode",), {"active": True, "reason": "host-file", "current": "ok"}),
     "W_DISABLED"),
    ("tcshrc", mutate(("shells", "tcshrc"), True), "W_TCSHRC_SHADOW"),
    ("operator not listed", mutate(("kerberos", "k5login", "operator_listed"), False), "I_K5LOGIN_OPERATOR_ABSENT"),
    ("reported by status", with_issues({"code": "W_TOOL_MISSING", "severity": "warn", "detail": "uv", "hint": ""}),
     "W_TOOL_MISSING"),
]


@pytest.mark.parametrize("description,change,expected", CASES, ids=[c[0] for c in CASES])
def test_status_derivations(description, change, expected):
    doc = change(healthy())
    found = codes(target(doc, expected=True))  # an account config/accounts.yaml expects on this host class
    assert expected in found, (description, found)


def test_update_available_from_the_repository_or_the_status():
    old = d.clean_status(version="v0.9.0", commit="1" * 40)
    assert codes(target(old)) == ["W_UPDATE_AVAILABLE"]
    issue = rules.evaluate(target(old), ctx())[0]
    assert issue.detail == "v0.9.0 installed, v0.9.1 released"
    old["update"]["available"] = True
    old["update"]["latest"]["tag"] = "v0.9.2"
    issue = rules.evaluate(target(old), ctx(releases={}, latest=None))[0]
    assert (issue.code, issue.detail) == ("W_UPDATE_AVAILABLE", "v0.9.0 installed, v0.9.2 released")
    dev = d.clean_status(version="dev-0123abc")
    assert "W_UPDATE_AVAILABLE" not in codes(target(dev))


def test_home_missing_where_not_expected_is_info():
    doc = healthy()
    doc["home_stat"]["exists"] = False
    assert codes(target(doc, expected=True)) == ["E_HOME_MISSING"]
    assert codes(target(doc, expected=False)) == ["I_NO_HOME"]


def nohome(home="/home/mu2ecrv"):
    """The document status prints for a home that does not exist (exit 4, INTERFACES 9.4): nothing found anywhere,
    as on mu2e-mc1-worker-05 for mu2ecrv and mu2ecr01..06 (live baseline)."""
    doc = d.clean_status(version=None, commit=None)
    doc["home"] = home
    doc["home_stat"] = {"exists": False, "owner": None, "owner_uid": None, "owner_ok": None, "mode": None,
                        "writable": None, "inode": None, "fs_source": None, "fs_type": None, "fs_target": None}
    doc["home_id"] = None
    doc["installed"] = False
    for key in ("release_id", "installed_at", "installed_by", "stub_api"):
        doc[key] = None
    doc["safe_mode"] = {"active": True, "reason": "no-runtime", "current": "missing", "files": []}
    doc["integrity"] = {"status": "not-installed", "modified": [], "missing": [], "unexpected": [],
                        "manifest_sha256_ok": None}
    doc["kerberos"]["k5login"].update(present=False, mode=None, owner_ok=None, principals_count=0)
    doc["kerberos"]["keytab"].update(present=False, files=[])
    doc["ssh"].update(dir_ok=None, config_ok=None, config_managed=False, config_parse_ok=None)
    doc["packages"] = {"tools": [], "packages": []}
    doc["trust"] = {"pinned": [], "release": [], "signer_fpr": None, "signer_pinned": None}
    doc["issues"] = []
    doc["exit_code"] = 4
    return doc


def test_a_missing_home_gives_only_the_home_code():
    """A status of a home that does not exist was E_TOOL_BROKEN before (status died, exit 4, no document). Now it is
    I_NO_HOME where accounts.yaml does not expect the account on the host class (mu2ecrv on mc1-worker) and
    E_HOME_MISSING where it does (mu2ebatch on mc1-worker); nothing else of the empty document is reported (no
    W_NOT_INSTALLED, W_K5LOGIN_MISSING ...), even when an older status listed issues; host facts still apply."""
    w05 = "mu2e-mc1-worker-05.fnal.gov"
    doc = nohome()
    assert d.validate(doc, "status-v1") == []
    crv = target(doc, account="mu2ecrv", host=w05, cls="mc1-worker", expected=False)
    batch = target(nohome("/home/mu2ebatch"), account="mu2ebatch", host=w05, cls="mc1-worker", expected=True)
    assert codes(crv) == ["I_NO_HOME"]
    assert rules.evaluate(crv, ctx())[0].detail == "/home/mu2ecrv does not exist; the account is not expected on " \
                                                   "mc1-worker hosts"
    assert codes(batch) == ["E_HOME_MISSING"]
    doc["issues"] = [rules.make_issue("W_NOT_INSTALLED", "not installed").to_json()]
    assert codes(target(doc, account="mu2ecrv", host=w05, cls="mc1-worker", expected=False)) == ["I_NO_HOME"]
    host_facts = {w05: {"os": "AlmaLinux 9.9", "vault.health": "unreachable", "vault.reason": "refused",
                        "vault.curl_rc": "7", "vault.addr": "https://mu2e-mgr-01.fnal.gov:8200"}}
    assert codes(crv, ctx(host_facts=host_facts)) == ["W_VAULT_UNREACHABLE", "I_NO_HOME"]
    assert codes(target(nohome(), account="mu2ecrv", host=w05, cls="mc1-worker", expected=False),
                 ctx(checks=("dotfiles",))) == []
    for t, symbol in ((crv, "-"), (batch, "x")):
        t.issues = rules.evaluate(t, ctx())
        assert aggregate.symbol_of(t) == symbol


def test_a_home_the_account_cannot_enter_gives_only_the_home_codes():
    """The MC-1 provisioning bug (root:root 0750): status describes the home it cannot enter (enterable false, exit
    4) and the report gives E_HOME_NOT_OWNED and E_HOME_NOT_WRITABLE, never E_TOOL_BROKEN, and nothing derived from
    the empty rest of the document."""
    w05 = "mu2e-mc1-worker-05.fnal.gov"
    doc = nohome("/home/mu2etem")
    doc["home_stat"] = {"exists": True, "owner": "root", "owner_uid": 0, "owner_ok": False, "mode": "0750",
                        "writable": False, "inode": 4242, "fs_source": "mu2e-mc1-worker-17.fnal.gov:/nfshome",
                        "fs_type": "nfs4", "fs_target": "/home", "enterable": False}
    doc["issues"] = [rules.make_issue("E_HOME_NOT_OWNED", "status's own").to_json()]
    assert d.validate(doc, "status-v1") == []
    t = target(doc, account="mu2etem", host=w05, cls="mc1-worker")
    issues = rules.evaluate(t, ctx())
    assert [i.code for i in issues] == ["E_HOME_NOT_OWNED", "E_HOME_NOT_WRITABLE"]
    assert issues[0].detail == "/home/mu2etem is owned by root, not mu2etem"
    assert issues[1].detail.startswith("/home/mu2etem cannot even be entered by mu2etem (mode 0750, owner root)")
    t.issues = issues
    assert aggregate.symbol_of(t) == "x"
    own = dict(doc, home_stat=dict(doc["home_stat"], owner="mu2etem", owner_uid=48100, owner_ok=True, mode="0000"))
    assert codes(target(own, account="mu2etem", host=w05, cls="mc1-worker")) == ["E_HOME_NOT_WRITABLE"]
    enterable = dict(doc, home_stat=dict(doc["home_stat"], enterable=True))
    found = codes(target(enterable, account="mu2etem", host=w05, cls="mc1-worker"))
    assert "W_NOT_INSTALLED" in found, "an enterable home is evaluated in full"


def test_coverage_issues():
    absent = target(None, absent=True, expected=True, reach="ok")
    issues = rules.evaluate(absent, ctx())
    assert [i.code for i in issues] == ["I_ACCOUNT_ABSENT"]
    assert "expects it on mgr hosts" in issues[0].detail
    jump = target(None, reach="jump_down", jump="g2gateway01.fnal.gov", jump_user="mu2edaq")
    issue = rules.evaluate(jump, ctx())[0]
    assert issue.code == "E_UNREACHABLE" and "g2gateway01.fnal.gov" in issue.detail
    denied = target(None, reach="auth_denied", attempts=[Attempt("login", "mu2eshift", "auth_denied", 255),
                                                         Attempt("root", "root", "auth_denied", 255)])
    assert codes(denied) == ["E_AUTH_DENIED"]
    assert "login, root" in rules.evaluate(denied, ctx())[0].detail
    broken = target(None, reach="ok", error="mu2edaq-dotfiles status printed invalid JSON (exit 2)")
    issue = rules.evaluate(broken, ctx())[0]
    assert (issue.code, issue.detail) == ("E_TOOL_BROKEN", "mu2edaq-dotfiles status printed invalid JSON (exit 2)")
    for reach in ("timeout", "dns", "refused", "unreachable", "error", "throttled", "skipped"):
        assert codes(target(None, reach=reach)) == ["E_UNREACHABLE"], reach


def test_throttled_attempts_give_i_throttled():
    """Contract 1.6: an attempt the host's new-connection rate limit refused is info I_THROTTLED; a target whose
    attempts were all throttled is E_UNREACHABLE as well, never E_AUTH_DENIED or a root-path note."""
    recovered = target(healthy(), attempts=[Attempt("login", "mu2etrk", "throttled", 255),
                                            Attempt("login", "mu2etrk", "ok", 0)])
    assert codes(recovered) == ["I_THROTTLED"]
    issue = rules.evaluate(recovered, ctx())[0]
    assert issue.severity == "info" and "refused 1 session(s)" in issue.detail and "after the backoff" in issue.detail
    gave_up = target(None, reach="throttled", attempts=[Attempt("login", "mu2etrk", "throttled", 255)] * 3)
    assert codes(gave_up) == ["E_UNREACHABLE", "I_THROTTLED"]
    unreachable = rules.evaluate(gave_up, ctx())[0]
    assert "rate limit" in unreachable.detail


def test_root_path_used_after_a_denied_login():
    t = target(healthy(), mode="root", attempts=[Attempt("login", "mu2eshift", "auth_denied", 255),
                                                 Attempt("root", "root", "ok", 0)])
    assert codes(t) == ["I_ROOT_PATH_USED"]


def test_status_issues_are_normalised():
    doc = healthy()
    doc["issues"] = [{"code": "W_DRIFT", "severity": "error", "detail": "from status", "hint": ""},
                     {"code": "W_MADE_UP", "severity": "warn", "detail": "x", "hint": "y"}]
    context = ctx()
    issues = rules.evaluate(target(doc), context)
    assert [(i.code, i.severity, i.detail, i.hint) for i in issues] == [
        ("W_DRIFT", "warn", "from status", rules.RULES["W_DRIFT"].hint)]
    assert any("W_MADE_UP" in w for w in context.warnings)


def test_status_detail_wins_over_derived_detail():
    doc = healthy()
    doc["integrity"]["modified"] = [".bashrc"]
    doc["issues"] = [{"code": "W_DRIFT", "severity": "warn", "detail": "status says .bashrc", "hint": "h"}]
    (issue,) = rules.evaluate(target(doc), ctx())
    assert (issue.detail, issue.hint) == ("status says .bashrc", "h")


def test_checks_filter_issues():
    doc = healthy()
    doc["kerberos"]["k5login"]["present"] = False
    doc["integrity"]["modified"] = [".bashrc"]
    doc["vault"]["token_file"] = True
    assert codes(target(doc), ctx()) == ["W_DRIFT", "W_K5LOGIN_MISSING", "W_SHARED_VAULT_TOKEN"]
    assert codes(target(doc), ctx(checks=("dotfiles",))) == ["W_DRIFT"]
    assert codes(target(doc), ctx(checks=("kerberos", "vault"))) == ["W_K5LOGIN_MISSING", "W_SHARED_VAULT_TOKEN"]


def test_opt_in_and_network_facts():
    t = target(healthy(), facts={"kinit": "failed", "ssh_probe.mu2e-trk-01": "auth_denied", "sessions": "3"})
    host_facts = {t.host.fqdn: {"os": "AlmaLinux 9.9", "vault.health": "unreachable",
                                "vault.addr": "https://mu2e-mgr-01.fnal.gov:8200"}}
    assert codes(t, ctx(host_facts=host_facts)) == ["W_VAULT_UNREACHABLE", "I_ACTIVE_SESSIONS"]
    found = codes(t, ctx(checks=rules.DEFAULT_CHECKS + rules.OPT_IN_CHECKS, host_facts=host_facts))
    assert found == ["W_KEYTAB_KINIT_FAILED", "W_SSH_EXPECTATION", "W_VAULT_UNREACHABLE", "I_ACTIVE_SESSIONS"]
    no_net = codes(t, ctx(checks=tuple(c for c in rules.DEFAULT_CHECKS if c != "network"), host_facts=host_facts))
    assert "W_VAULT_UNREACHABLE" not in no_net


@pytest.mark.parametrize("reason, rc, words", [
    ("refused", 7, ("Port 8200/tcp on mu2e-mgr-01.fnal.gov refuses", "firewalld", "network ACL")),
    ("timeout", 28, ("port 8200/tcp of mu2e-mgr-01.fnal.gov", "drops the packets", "firewalld")),
    ("tls", 60, ("does not trust the certificate", "update-ca-trust")),
    ("dns", 6, ("mu2e-mgr-01.fnal.gov does not resolve on mu2e-trk-01", "resolv.conf")),
    ("other:56", 56, ("curl exited 56",)),
])
def test_vault_unreachable_says_why_and_who_fixes_it(reason, rc, words):
    """Live baseline: Vault "ok" on mu2e-mgr-01 itself, "unreachable" from trk-01, mu2egateway01, mc1-worker-05 and
    mc1-cr-01. The detail carries the collector's reason and curl's exit status; the hint is the reason's: the
    network path (firewalld on the server or an ACL) for refused and timeout, the host's CA trust for tls, its
    resolver for dns."""
    trk = "mu2e-trk-01.fnal.gov"
    t = target(healthy(), host=trk, cls="mc2")
    facts = {"os": "AlmaLinux 9.9", "vault.addr": "https://mu2e-mgr-01.fnal.gov:8200", "vault.health": "unreachable",
             "vault.reason": reason, "vault.curl_rc": str(rc)}
    (issue,) = [i for i in rules.evaluate(t, ctx(host_facts={trk: facts})) if i.code == "W_VAULT_UNREACHABLE"]
    assert issue.detail == "https://mu2e-mgr-01.fnal.gov:8200 not reachable from mu2e-trk-01: %s (curl exit %d)" % (
        reason, rc)
    for word in words:
        assert word in issue.hint, (word, issue.hint)
    assert issue.hint != rules.RULES["W_VAULT_UNREACHABLE"].hint and issue.hint.endswith(".")
    assert rules.vault_reason(facts) == (reason, rc)


def test_vault_reason_without_a_reason_or_when_reachable():
    """A collector before 1.6 (report) sends no reason: the old detail and the table's hint. A reason is only read
    for an unreachable or erroring probe, and a malformed one is ignored."""
    trk = "mu2e-trk-01.fnal.gov"
    old = {"vault.addr": "https://mu2e-mgr-01.fnal.gov:8200", "vault.health": "unreachable"}
    (issue,) = rules.evaluate(target(healthy(), host=trk, cls="mc2"), ctx(host_facts={trk: old}))
    assert issue.detail == "https://mu2e-mgr-01.fnal.gov:8200 not reachable from mu2e-trk-01"
    assert issue.hint == rules.RULES["W_VAULT_UNREACHABLE"].hint
    assert rules.vault_reason(old) == (None, None)
    assert rules.vault_reason({"vault.health": "ok", "vault.reason": "tls", "vault.curl_rc": "60"}) == (None, None)
    assert rules.vault_reason({"vault.health": "error", "vault.reason": "http:404", "vault.curl_rc": "0"}) == (
        "http:404", 0)
    assert rules.vault_reason({"vault.health": "unreachable", "vault.reason": "tls; rm -rf /",
                               "vault.curl_rc": "x"}) == (None, None)


def test_host_record_carries_the_vault_reason():
    trk, mgr = "mu2e-trk-01.fnal.gov", "mu2e-mgr-01.fnal.gov"
    a = target(healthy(), host=trk, cls="mc2", facts={"os": "AlmaLinux 9.9", "vault.addr": "https://v:8200",
                                                       "vault.health": "unreachable", "vault.reason": "refused",
                                                       "vault.curl_rc": "7"})
    b = target(healthy(), host=mgr, cls="mgr", facts={"os": "AlmaLinux 9.9", "vault.addr": "https://v:8200",
                                                       "vault.health": "ok"})
    hosts = {h["fqdn"]: h for h in aggregate._host_records([a, b])}
    assert hosts[trk]["vault"] == {"addr": "https://v:8200", "health": "unreachable", "reason": "refused",
                                   "curl_rc": 7}
    assert hosts[mgr]["vault"] == {"addr": "https://v:8200", "health": "ok", "reason": None, "curl_rc": None}
    schema = d.schema("fleet-report-v1")
    host_schema = schema["definitions"]["host_record"]["properties"]["vault"]
    for h in hosts.values():
        assert d.jsonschema_lite.validate(h["vault"], host_schema) == []
    bad = dict(hosts[trk]["vault"], reason="firewall")
    assert d.jsonschema_lite.validate(bad, host_schema)


def test_issues_sorted_by_severity_then_table_order():
    doc = healthy()
    doc["shells"]["tcshrc"] = True
    doc["clone"]["ok"] = False
    doc["kerberos"]["k5login"]["operator_listed"] = False
    assert codes(target(doc)) == ["E_CLONE_BROKEN", "W_TCSHRC_SHADOW", "I_K5LOGIN_OPERATOR_ABSENT"]


def test_target_severity():
    assert rules.target_severity([]) == "ok"
    assert rules.target_severity([rules.make_issue("I_SHARED_HOME", "x"),
                                  rules.make_issue("W_DRIFT", "y")]) == "warn"


def evaluate_run1():
    targets = []
    for path in sorted(RUN1.glob("*@*.json")):
        t = target_from_raw(json.loads(path.read_text()))
        if t.account in ACCOUNTS:  # as "--from-dir" does: kind and expected from config/accounts.yaml
            t.kind = ACCOUNTS[t.account].kind
            t.expected = ACCOUNTS[t.account].expected(t.host.host_class or "")
        targets.append(t)
    run_doc = json.loads((RUN1 / "_run.json").read_text())
    run = RunInfo(id="x", started_at="2026-12-08T15:00:00Z", repo=run_doc["repo"])
    context = aggregate.build_context(targets, run, rules.DEFAULT_CHECKS)
    aggregate.evaluate_all(targets, context)
    return {t.key: {"symbol": t.symbol, "severity": t.severity,
                    "issues": [[i.code, i.detail] for i in t.issues]} for t in targets}


def test_k5login_and_keytab_missing_only_for_group_accounts():
    """A4 hand-off R12: status gates W_K5LOGIN_MISSING and W_KEYTAB_MISSING on the group accounts of
    generated/accounts.tsv (rendered from config/accounts.yaml); the report agrees: a personal or unknown
    account without a .k5login or keytab is not flagged."""
    doc = healthy()
    doc["kerberos"]["k5login"] = {"present": False, "mode": None, "owner_ok": None, "principals_count": 0,
                                  "malformed": 0, "duplicates": 0}
    doc["kerberos"]["keytab"]["present"] = False
    group = codes(target(copy.deepcopy(doc), account="mu2eshift"))
    assert {"W_K5LOGIN_MISSING", "W_KEYTAB_MISSING"} <= set(group)
    other = codes(target(copy.deepcopy(doc), account="xpersonal"))
    assert "W_K5LOGIN_MISSING" not in other and "W_KEYTAB_MISSING" not in other
    # Without a .k5login nothing else is judged about it either, also with --operator-principal (status:
    # operator_listed false when there is no .k5login; I_K5LOGIN_OPERATOR_ABSENT only with one, A4 R12).
    doc["kerberos"]["k5login"]["operator_listed"] = False
    for account in ("mu2eshift", "xpersonal"):
        assert "I_K5LOGIN_OPERATOR_ABSENT" not in codes(target(copy.deepcopy(doc), account=account)), account


def test_ssh_selector_only_where_cluster_tools_is_released():
    """INTERFACES 17.1 OD-11 (A4 hand-off 2.4): status raises W_SSH_SELECTOR only when generated/packages.tsv
    releases mu2edaq-cluster-tools; the report applies the same condition to the status's package list."""
    missing = {"present": False, "config": None, "ok": None}
    assert "W_SSH_SELECTOR" in codes(target(selector(missing)(healthy())))
    assert "W_SSH_SELECTOR" not in codes(target(selector(missing, released=False)(healthy())))
    unreleased = selector(missing)(healthy())
    unreleased["packages"]["packages"][-1]["ref"] = None  # listed, but status: not-released
    unreleased["packages"]["packages"][-1]["status"] = "not-released"
    assert "W_SSH_SELECTOR" not in codes(target(unreleased))
    # A status that raised it itself (an older one, or one that judged it expected) is still reported.
    doc = selector(missing, released=False)(healthy())
    doc["issues"] = [{"code": "W_SSH_SELECTOR", "severity": "warn", "detail": "ssh-selector is not installed",
                      "hint": ""}]
    assert "W_SSH_SELECTOR" in codes(target(doc))


def test_tcshrc_is_reported_once_as_shadow_not_as_drift():
    """A4 hand-off 2.4: ~/.tcshrc is an integrity finding but status reports it once, as W_TCSHRC_SHADOW; the
    report leaves it out of W_DRIFT too, and real drift next to it is still drift."""
    doc = healthy()
    doc["integrity"]["status"] = "drift"
    doc["integrity"]["unexpected"] = [".tcshrc"]
    doc["shells"]["tcshrc"] = True
    found = codes(target(copy.deepcopy(doc)))
    assert "W_TCSHRC_SHADOW" in found and "W_DRIFT" not in found
    doc["integrity"]["modified"] = [".bashrc"]
    t = target(copy.deepcopy(doc))
    issues = {i.code: i.detail for i in rules.evaluate(t, ctx())}
    assert "W_TCSHRC_SHADOW" in issues and issues["W_DRIFT"] == "1 modified: .bashrc"


def test_status_issues_one_per_code_with_merged_details():
    """Status emits one issue per code with its details joined by "; " (A4 hand-off 2.4); a status that repeats
    a code still yields one issue, with every distinct detail; the status's detail wins over a derived one."""
    doc = healthy()
    doc["issues"] = [
        {"code": "W_LEGACY_FILES", "severity": "warn", "detail": ".bashrc hand-edited", "hint": ""},
        {"code": "W_LEGACY_FILES", "severity": "warn", "detail": "~/bin/get_krb_principal.sh", "hint": ""},
        {"code": "W_LEGACY_FILES", "severity": "warn", "detail": ".bashrc hand-edited", "hint": ""},
    ]
    issues = [i for i in rules.evaluate(target(doc), ctx()) if i.code == "W_LEGACY_FILES"]
    assert len(issues) == 1
    assert issues[0].detail == ".bashrc hand-edited; ~/bin/get_krb_principal.sh"


def test_golden_rules_on_the_run1_fixtures():
    result = evaluate_run1()
    if os.environ.get("MU2EDAQ_UPDATE_GOLDEN") == "1":
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    expected = json.loads(GOLDEN.read_text())
    assert result == expected
    symbols = {v["symbol"] for v in result.values()}
    assert symbols == {".", "u", "d", "x", "~", "N", "-"}  # the fixtures exercise every matrix symbol


def test_a_home_domain_over_two_ssh_classes_is_flagged():
    """One install writes one ~/.ssh for every host of a home domain, so a domain whose hosts map to different ssh
    classes is W_DOMAIN_MIXED_SSH_CLASS on every member (deploy refuses it, E_DOMAIN_MIXED_SSH_CLASS). With the
    repo's rules (captain 2026-12-09) mgr-01 and mu2egateway01 share ssh class mc2 and are not flagged; a host of
    ssh class gateway (mu2edaq-gateway) or mc1 on mgr-01's home is."""
    mgr, gw, dgw = "mu2e-mgr-01.fnal.gov", "mu2egateway01.fnal.gov", "mu2edaq-gateway.fnal.gov"

    def member(host, cls):
        doc = d.clean_status(host=host, account="mu2edaq", inode=4242, fs_source="%s:/home" % mgr, fs_type="nfs4")
        if host == mgr:
            doc["home_stat"].update(fs_source="/dev/mapper/almalinux-home", fs_type="xfs")
        return target(doc, account="mu2edaq", host=host, cls=cls)

    def flagged(*hosts_classes):
        ts = [member(h, c) for h, c in hosts_classes]
        aggregate.evaluate_all(ts, ctx())
        return {t.host.short: [i for i in t.issues if i.code == "W_DOMAIN_MIXED_SSH_CLASS"] for t in ts}

    same = flagged((mgr, "mgr"), (gw, "gateway"))
    assert same == {"mu2e-mgr-01": [], "mu2egateway01": []}, same
    mixed = flagged((mgr, "mgr"), (dgw, "gateway"))
    for short, found in mixed.items():
        assert len(found) == 1 and found[0].severity == "warn", (short, found)
        assert "mu2e-mgr-01 mc2" in found[0].detail and "mu2edaq-gateway gateway" in found[0].detail
    ts = [member(mgr, "mgr"), member("mu2e-mc1-worker-05.fnal.gov", "mc1-worker")]
    aggregate.evaluate_all(ts, ctx(), ssh_class_of=lambda short, cls: "one")
    assert not [i for t in ts for i in t.issues if i.code == "W_DOMAIN_MIXED_SSH_CLASS"], "the rules are injectable"
    aggregate.evaluate_all(ts, ctx())  # the repo's rules: mgr is mc2, mc1-worker is mc1
    assert all("W_DOMAIN_MIXED_SSH_CLASS" in [i.code for i in t.issues] for t in ts)
    assert aggregate.evaluate_all(ts, ctx(checks=("dotfiles",))) and not [
        i for t in ts for i in t.issues if i.code == "W_DOMAIN_MIXED_SSH_CLASS"], "a home check issue"


def test_every_derivable_code_is_covered_by_a_case():
    covered = {c[2] for c in CASES} | {"W_UPDATE_AVAILABLE", "I_NO_HOME", "I_ACCOUNT_ABSENT", "E_UNREACHABLE",
                                       "E_AUTH_DENIED", "I_ROOT_PATH_USED", "W_KEYTAB_KINIT_FAILED",
                                       "I_ACTIVE_SESSIONS", "I_SHARED_HOME", "I_THROTTLED", "W_DOMAIN_MIXED_SSH_CLASS"}
    assert covered == set(rules.RULES), sorted(set(rules.RULES) - covered)


def test_evaluate_does_not_modify_the_status():
    doc = healthy()
    doc["integrity"]["modified"] = [".bashrc"]
    before = copy.deepcopy(doc)
    rules.evaluate(target(doc), ctx())
    assert doc == before
