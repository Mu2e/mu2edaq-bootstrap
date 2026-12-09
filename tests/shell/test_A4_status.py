"""Stream A4: status --json (INTERFACES 9.4, field list share/schema/status-v1.json of stream D),
verify, diff and doctor.

status must be read-only (a snapshot of the home is identical before and after), must work on
a home that was never installed when it runs from a staged tree (the 14.3 "status" payload),
must carry every top-level key of 9.4 as valid JSON, and must never print a .k5login principal,
a person principal or a secret value. The full schema validation against D's file is in
test_A4_schema.py.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A4"))
import a4_helpers as h  # noqa: E402

pytestmark = pytest.mark.shell

PRINCIPALS = ("alice@FNAL.GOV", "bob@FNAL.GOV")
GROUP_PRINCIPAL = "mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV"


@pytest.fixture(scope="module")
def a4repo(tmp_path_factory):
    repo = h.Repo(tmp_path_factory.mktemp("a4stat") / "repo")
    repo.release("0.9.0")
    return repo


def _codes(res):
    return {i["code"] for i in res.json["issues"]}


def _installed(tmp_path, repo):
    home = h.new_home(tmp_path)
    h.clone_into(repo.path, home, "v0.9.0")
    r = h.install(home, tmp_path)
    assert r.rc == 0, r
    return home


def _check_shape(doc):
    assert list(doc) == h.STATUS_KEYS, "keys out of order or missing: %s" % sorted(set(h.STATUS_KEYS) ^ set(doc))
    assert doc["schema"] == "mu2edaq-dotfiles/status/1"
    codes = [i["code"] for i in doc["issues"]]
    assert len(codes) == len(set(codes)), "one issue per code: %s" % codes
    for issue in doc["issues"]:
        assert sorted(issue) == ["code", "detail", "hint", "severity"]
        assert issue["severity"] == {"E": "error", "W": "warn", "I": "info"}[issue["code"][0]]
    assert doc["exit_code"] in (0, 1)
    assert {"duplicates", "malformed", "mode", "owner_ok", "present", "principals_count"} <= set(
        doc["kerberos"]["k5login"])
    assert set(doc["kerberos"]) == {"k5login", "keytab", "ccache"}


def test_status_of_a_never_installed_home_from_a_staged_tree(tmp_path):
    stage = h.build_tree(tmp_path / "payload")
    home = h.new_home(tmp_path)
    (home / ".bashrc").write_bytes((h.LEGACY / "bashrc.pristine").read_bytes())
    (home / ".profile").write_bytes((h.LEGACY / "profile.secrets").read_bytes())
    (home / ".bash_profile").write_bytes((h.LEGACY / "bash_profile.controlroom").read_bytes())
    (home / ".k5login").write_text("\n".join(PRINCIPALS) + "\nnot a principal\n" + PRINCIPALS[0] + "\n")
    os.chmod(str(home / ".k5login"), 0o644)
    before = h.snapshot(home)
    r = h.run_df(home, ["status", "--json", "--no-network", "--source", str(stage), "--operator-principal",
                        PRINCIPALS[1]], tmp_path, script=stage / "runtime" / "bin" / "mu2edaq-dotfiles")
    assert r.rc == 1, r
    doc = json.loads(r.out)  # stdout is exactly one JSON document
    _check_shape(doc)
    assert h.snapshot(home) == before and not (home / ".mu2edaq").exists()
    assert doc["installed"] is False and doc["version"] is None and doc["integrity"]["status"] == "not-installed"
    assert doc["safe_mode"] == {"active": True, "reason": "no-runtime", "current": "missing", "files": []}
    assert doc["account"] == "mu2etest" and doc["short"] == "mu2e-trk-01" and doc["home"] == str(home)
    assert doc["host"] == "mu2e-trk-01.fnal.gov" and doc["host_class"] == "mc2"  # staged hostclass.tsv
    assert doc["home_id"] is None and doc["home_stat"]["exists"] is True
    classes = {f["path"]: f["class"] for f in doc["legacy"]["files"]}
    assert classes == {".bashrc": "pristine", ".bash_profile": "hand-edited", ".profile": "hand-edited"}
    pristine = [f for f in doc["legacy"]["files"] if f["path"] == ".bashrc"][0]
    assert pristine["source"] == "mu2edaq-shifter-tools" and pristine["commit"] == "abc1234"
    assert doc["legacy"]["controlroom_block"] == [".bash_profile"] and doc["legacy"]["helpers"] == []
    k5 = doc["kerberos"]["k5login"]
    assert (k5["present"], k5["principals_count"], k5["malformed"], k5["duplicates"]) == (True, 4, 1, 1)
    assert k5["operator_listed"] is True and k5["mode"] == "0644" and k5["owner_ok"] is True
    assert doc["secrets_scan"]["findings"] == 4 and doc["secrets_scan"]["files"] == [{"path": ".profile", "count": 4}]
    assert doc["secrets_scan"]["files_scanned"] == 3
    codes = _codes(r)
    assert {"W_NOT_INSTALLED", "W_LEGACY_FILES", "W_LEGACY_BLOCK", "W_SECRET_IN_DOTFILE",
            "W_K5LOGIN_MALFORMED"} <= codes
    # A pristine legacy file of a never-installed home is expected: only the hand-edited ones count.
    detail = [i["detail"] for i in doc["issues"] if i["code"] == "W_LEGACY_FILES"][0]
    assert ".bashrc" not in detail and ".profile" in detail
    for secret in PRINCIPALS + ("sk-fake-a4-test-0000-value", "fake-a4-pw", "plainfakeA4"):
        assert secret not in r.out and secret not in r.err
    r2 = h.run_df(home, ["status", "--json", "--no-network", "--operator-principal", "carol@FNAL.GOV"], tmp_path,
                  script=stage / "runtime" / "bin" / "mu2edaq-dotfiles")
    assert r2.json["kerberos"]["k5login"]["operator_listed"] is False
    assert "I_K5LOGIN_OPERATOR_ABSENT" in _codes(r2) and "carol" not in r2.out
    # Without --operator-principal the key is absent (9.4).
    r3 = h.run_df(home, ["status", "--json", "--no-network"], tmp_path,
                  script=stage / "runtime" / "bin" / "mu2edaq-dotfiles")
    assert "operator_listed" not in r3.json["kerberos"]["k5login"]


def _run_missing(home, args, tmp_path, script, shell, how):
    """Run mu2edaq-dotfiles for a home that does not exist, named by --home or by HOME itself (h.run_df would
    create a HOME it is given)."""
    if how == "--home":
        return h.run_df(home, args, tmp_path, script=script, shell=shell)
    env = h.base_env(tmp_path)
    env["HOME"] = str(home)
    proc = subprocess.run(list(shell) + [str(script)] + list(args), env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=240, cwd=str(tmp_path))
    return h.Run(proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace"),
                 proc.args)


@pytest.mark.parametrize("shell", h.shells(), ids=[s[0] for s in h.shells()])
@pytest.mark.parametrize("how", ["--home", "HOME"])
def test_status_describes_a_home_that_does_not_exist(tmp_path, shell, how):
    """Live baseline (mu2e-mc1-worker-05, /home over NFS): mu2ecrv and mu2ecr01..06 have a passwd entry and no home.
    status used to die with exit 4 and no document, and the report called it E_TOOL_BROKEN. status describes the
    missing home instead (INTERFACES 9.4): one document, home_stat.exists false, no issue, exit 4; read-only and
    silent on stderr, in text mode too."""
    stage = h.build_tree(tmp_path / "payload")
    script = stage / "runtime" / "bin" / "mu2edaq-dotfiles"
    parent = tmp_path / "home"
    parent.mkdir()
    home = parent / "mu2ecrv"
    before = (h.snapshot(parent), h.snapshot(stage))
    r = _run_missing(home, ["status", "--json", "--no-network", "--source", str(stage), "--operator-principal",
                            PRINCIPALS[0]], tmp_path, script, shell[1], how)
    assert r.rc == 4, r
    assert r.err == "", r
    doc = json.loads(r.out)  # stdout is exactly one JSON document
    _check_shape_nohome(doc)
    assert doc["home"] == str(home) and doc["account"] == "mu2etest" and doc["host_class"] == "mc2"
    assert doc["home_stat"] == {"exists": False, "owner": None, "owner_uid": None, "owner_ok": None, "mode": None,
                                "writable": None, "inode": None, "fs_source": None, "fs_type": None,
                                "fs_target": None, "enterable": None}
    assert doc["home_id"] is None and doc["installed"] is False and doc["version"] is None
    assert doc["integrity"]["status"] == "not-installed" and doc["issues"] == [] and doc["exit_code"] == 4
    assert doc["kerberos"]["k5login"] == {"present": False, "mode": None, "owner_ok": None, "principals_count": 0,
                                          "malformed": 0, "duplicates": 0, "operator_listed": False}
    assert doc["vault"]["reachable"] is None and doc["packages"] == {"tools": [], "packages": []}
    assert doc["git"]["version"], "git's version is a host fact: still reported"
    assert PRINCIPALS[0] not in r.out
    text = _run_missing(home, ["status", "--source", str(stage)], tmp_path, script, shell[1], how)
    assert text.rc == 4 and text.err == "", text
    assert "the home directory %s does not exist" % home in text.out, text
    assert not os.path.lexists(str(home))
    assert (h.snapshot(parent), h.snapshot(stage)) == before, "status created or changed something"


def _check_shape_nohome(doc):
    assert list(doc) == h.STATUS_KEYS, "keys out of order or missing: %s" % sorted(set(h.STATUS_KEYS) ^ set(doc))
    assert doc["schema"] == "mu2edaq-dotfiles/status/1"
    assert set(doc["kerberos"]) == {"k5login", "keytab", "ccache"}


@pytest.mark.parametrize("args", [
    ["install", "--json", "--no-packages", "--yes"], ["install", "--dry-run"], ["update", "--json"],
    ["update", "--check", "--json"], ["repair", "--yes", "--json"], ["rollback", "--yes", "--json"],
    ["uninstall", "--yes", "--json"], ["verify", "--json"], ["diff"], ["disable"], ["enable"],
    ["disable", "--host"], ["doctor", "--json"],
], ids=lambda a: "-".join(a).replace("--", ""))
def test_every_other_command_refuses_a_home_that_does_not_exist(tmp_path, args):
    """Only status describes a missing home; everything else is a precondition failure (exit 4) that creates
    nothing: never the home, never ~/.mu2edaq (disable would otherwise make ~/.mu2edaq/disable)."""
    stage = h.build_tree(tmp_path / "payload")
    parent = tmp_path / "home"
    parent.mkdir()
    home = parent / "mu2ecrv"
    before = h.snapshot(parent)
    r = h.run_df(home, args, tmp_path, script=stage / "runtime" / "bin" / "mu2edaq-dotfiles")
    assert r.rc == 4, r
    assert "home directory does not exist: %s" % home in r.err, r
    assert not os.path.lexists(str(home)) and h.snapshot(parent) == before


needs_non_root = pytest.mark.skipif(os.geteuid() == 0, reason="root enters a mode 0000 directory")


@needs_non_root
@pytest.mark.parametrize("shell", h.shells(), ids=[s[0] for s in h.shells()])
@pytest.mark.parametrize("owned", [True, False], ids=["owned", "root-owned"])
def test_status_describes_a_home_the_account_cannot_enter(tmp_path, shell, owned):
    """The MC-1 provisioning bug: /home/<acct> root:root 0750, which the account cannot enter. status used to die
    ("cannot enter", exit 4, no document) and the report said E_TOOL_BROKEN. Simulated with a mode 0000 home, and
    for "root-owned" with an account uid (id shim) that is not the owner. status describes it (INTERFACES 9.4):
    home_stat from stat of the directory itself, writable and enterable false, only the home issues, exit 4;
    read-only, silent on stderr, text mode too."""
    stage = h.build_tree(tmp_path / "payload")
    script = stage / "runtime" / "bin" / "mu2edaq-dotfiles"
    home = h.new_home(tmp_path, "mu2etem")
    (home / ".bashrc").write_text("# legacy\n")
    env = {} if owned else {"SHIM_ID_UID": str(os.getuid() + 4242)}
    before = h.snapshot(home)
    os.chmod(str(home), 0o000)
    try:
        r = h.run_df(home, ["status", "--json", "--no-network", "--source", str(stage)], tmp_path, script=script,
                     shell=shell[1], env=env)
        text = h.run_df(home, ["status", "--source", str(stage)], tmp_path, script=script, shell=shell[1], env=env)
    finally:
        os.chmod(str(home), 0o755)
    assert r.rc == 4 and r.err == "", r
    doc = json.loads(r.out)
    _check_shape_nohome(doc)
    hs = doc["home_stat"]
    assert (hs["exists"], hs["enterable"], hs["writable"], hs["mode"]) == (True, False, False, "0000"), hs
    assert hs["owner_ok"] is owned and isinstance(hs["owner_uid"], int) and hs["inode"] == os.stat(str(home)).st_ino
    assert doc["home"] == str(home) and doc["installed"] is False and doc["exit_code"] == 4
    assert doc["legacy"]["files"] == [], "nothing in the home was read"
    want = ["E_HOME_NOT_WRITABLE"] if owned else ["E_HOME_NOT_OWNED", "E_HOME_NOT_WRITABLE"]
    assert [i["code"] for i in doc["issues"]] == want, doc["issues"]
    assert "cannot enter the home (mode 0000" in [i for i in doc["issues"] if i["code"] == "E_HOME_NOT_WRITABLE"][0][
        "detail"]
    assert text.rc == 4 and text.err == "", text
    assert "the account cannot enter %s" % home in text.out and "E_HOME_NOT_WRITABLE" in text.out, text
    assert h.snapshot(home) == before, "status changed the home"


@needs_non_root
@pytest.mark.parametrize("args", [
    ["install", "--json", "--no-packages", "--yes"], ["update", "--json"], ["repair", "--yes", "--json"],
    ["rollback", "--yes", "--json"], ["uninstall", "--yes", "--json"], ["verify", "--json"], ["diff"], ["disable"],
    ["doctor", "--json"],
], ids=lambda a: "-".join(a).replace("--", ""))
def test_every_other_command_refuses_a_home_it_cannot_enter(tmp_path, args):
    stage = h.build_tree(tmp_path / "payload")
    home = h.new_home(tmp_path, "mu2etem")
    before = h.snapshot(home)
    os.chmod(str(home), 0o000)
    try:
        r = h.run_df(home, args, tmp_path, script=stage / "runtime" / "bin" / "mu2edaq-dotfiles")
    finally:
        os.chmod(str(home), 0o755)
    assert r.rc == 4 and "cannot enter %s" % home in r.err, r
    assert h.snapshot(home) == before


def test_status_of_an_installed_home_is_read_only(tmp_path, a4repo):
    home = _installed(tmp_path, a4repo)
    before = h.snapshot(home)
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert r.rc == 0, r
    doc = json.loads(r.out)
    _check_shape(doc)
    assert h.snapshot(home) == before
    assert doc["installed"] is True and doc["version"] == "v0.9.0" and doc["release_id"] == h.current_id(home)
    assert doc["commit"] == a4repo.commit_of("v0.9.0") and doc["stub_api"] == "1" and doc["host_class"] == "mc2"
    assert doc["installed_by"] == "unknown@mu2e-trk-01"
    assert doc["integrity"] == {"status": "clean", "modified": [], "missing": [], "unexpected": [],
                                "manifest_sha256_ok": True}
    assert doc["safe_mode"] == {"active": False, "reason": None, "current": "ok", "files": []}
    assert doc["home_id"]["present"] is True and doc["home_id"]["valid"] is True
    assert doc["home_stat"]["owner_ok"] is True and doc["home_stat"]["inode"] == doc["home_id"]["inode"]
    assert doc["clone"]["present"] and doc["clone"]["ok"] and doc["clone"]["tag"] == "v0.9.0"
    assert doc["clone"]["detached"] is True and doc["clone"]["head"] == doc["commit"]
    assert doc["trust"]["signer_pinned"] is True and doc["trust"]["pinned"] == [h.TEST_FPR]
    assert doc["trust"]["release"] == [h.TEST_FPR] and doc["trust"]["signer_fpr"] == h.TEST_FPR
    assert doc["lock"] == {"install": {"state": "free", "owner": None, "age_s": None},
                           "check": {"state": "free", "owner": None, "age_s": None}, "staging": []}
    ssh = doc["ssh"]
    assert ssh["config_managed"] is True and ssh["config_parse_ok"] is True and ssh["config_ok"] is True
    assert ssh["dir_mode"] == "0700" and ssh["config_mode"] == "0600" and ssh["dir_ok"] is True
    # The mc2 rows of the fixture's generated/ssh-expectations.tsv (A6 format), checked against
    # ~/.ssh/config.
    assert ssh["expectations"] == {"checked": 4, "failed": 0, "failures": []}
    assert doc["git"]["gitconfig_managed"] is True and doc["git"]["user_block"] is False
    assert set(doc["git"]) == {"version", "gitconfig_managed", "user_block", "use_config_only", "gh"}
    assert all(e["ok"] for e in doc["shells"]["syntax"]) and doc["shells"]["tcshrc"] is False
    files = {e["file"] for e in doc["shells"]["syntax"]}
    assert {".bashrc", ".bash_profile", ".profile"} <= files
    assert doc["backups"]["count"] == 0 and doc["backups"]["latest"] is None
    assert doc["issues"] == [] and doc["exit_code"] == 0
    text = h.run_df(home, ["status", "--no-network"], tmp_path)
    assert text.rc == 0 and "mu2edaq-dotfiles v0.9.0" in text.out and "no issues" in text.out
    assert "integrity: clean" in text.out


def test_status_reports_drift_update_and_stale_state(tmp_path, a4repo):
    home = _installed(tmp_path, a4repo)
    (home / ".bashrc").write_text("# edited\n")
    (home / ".tcshrc").write_text("# shadows cshrc\n")
    (home / ".vault-token").write_text("not-a-real-token-a4\n")
    state = h.mu(home) / "state"
    (state / "latest").write_text("ok-verified v0.9.5 %s %s %d mu2e-trk-02\n" % ("a" * 40, "b" * 40, time.time()))
    (state / "update-snooze").write_text("v0.9.5 %d anorman@mu2e-trk-01\n" % (time.time() + 3600))
    before = h.snapshot(home)
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert r.rc == 1, r
    doc = r.json
    _check_shape(doc)
    assert h.snapshot(home) == before
    assert doc["integrity"]["status"] == "drift"
    assert doc["integrity"]["modified"] == [".bashrc"] and doc["integrity"]["unexpected"] == [".tcshrc"]
    upd = doc["update"]
    assert upd["available"] is True and upd["check_failing"] is False and upd["latest"]["tag"] == "v0.9.5"
    assert upd["latest"]["status"] == "ok-verified" and upd["latest"]["tag_object"] == "a" * 40
    assert isinstance(upd["latest"]["checked"], int) and upd["latest"]["host"] == "mu2e-trk-02"
    assert upd["snooze"]["tag"] == "v0.9.5" and isinstance(upd["snooze"]["until"], int)
    assert upd["snooze"]["who"] == "anorman@mu2e-trk-01"
    assert doc["shells"]["tcshrc"] is True and doc["vault"]["token_file"] is True
    assert {"W_DRIFT", "W_TCSHRC_SHADOW", "W_SHARED_VAULT_TOKEN", "W_UPDATE_AVAILABLE"} <= _codes(r)
    drift = [i["detail"] for i in doc["issues"] if i["code"] == "W_DRIFT"][0]
    assert ".bashrc" in drift and ".tcshrc" not in drift  # the shadow is reported once, as W_TCSHRC_SHADOW
    assert "not-a-real-token-a4" not in r.out
    # An unverified candidate is still an available update (D.md section 2).
    (state / "latest").write_text("ok-unverified v0.9.6 - - %d mu2e-trk-02\n" % time.time())
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert r.json["update"]["available"] is True and r.json["update"]["latest"]["commit"] is None
    (state / "latest").write_text("error:network - - - %d mu2e-trk-02\n" % time.time())
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert "W_UPDATE_CHECK_FAILING" in _codes(r) and r.json["update"]["check_failing"] is True
    assert r.json["update"]["available"] is False
    (state / "latest").write_text("rejected:badsig v0.9.7 %s %s %d mu2e-trk-02\n" % ("c" * 40, "d" * 40, time.time()))
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert "E_TRUST" in _codes(r) and r.json["update"]["available"] is False
    (state / "latest").write_text("garbage\n")
    (state / "update-snooze").write_text("v0.9.5 soon\n")
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert r.json["update"]["latest"] is None and r.json["update"]["snooze"] is None


def test_status_network_checks_use_the_configured_remote(tmp_path, a4repo):
    home = _installed(tmp_path, a4repo)
    r = h.run_df(home, ["status", "--json"], tmp_path, env={"MU2EDAQ_DOTFILES_UPDATE_REMOTE": a4repo.url,
                                                           "MU2EDAQ_DOTFILES_VAULT_ADDR": "https://vault.invalid:8200"})
    doc = r.json
    assert doc["update"]["remote_checked"] is True and doc["update"]["remote_latest"] == "v0.9.0"
    assert doc["vault"]["reachable"] is False and "W_VAULT_UNREACHABLE" in _codes(r)
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path,
                 env={"MU2EDAQ_DOTFILES_VAULT_ADDR": "https://vault.invalid:8200"})
    assert r.json["vault"]["reachable"] is None and r.json["update"]["remote_checked"] is False


def test_status_strips_credentials_from_urls(tmp_path, a4repo):
    """An origin, update remote or Vault address with user:password@ never reaches the output."""
    home = _installed(tmp_path, a4repo)
    h.git(home / ".mu2edaq" / "bootstrap", "remote", "set-url", "origin",
          "https://a4user:ghp_FAKEa4token0000@github.com/Mu2e/mu2edaq-bootstrap.git")
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path,
                 env={"MU2EDAQ_DOTFILES_UPDATE_REMOTE": "https://u:pw-a4-remote@github.com/x.git",
                      "MU2EDAQ_DOTFILES_VAULT_ADDR": "https://v:pw-a4-vault@vault.invalid:8200"})
    assert r.json["clone"]["origin"] == "https://github.com/Mu2e/mu2edaq-bootstrap.git"
    assert r.json["update"]["remote"] == "https://github.com/x.git"
    assert r.json["vault"]["addr"] == "https://vault.invalid:8200"
    for word in ("ghp_FAKEa4token0000", "a4user", "pw-a4-remote", "pw-a4-vault"):
        assert word not in r.out and word not in r.err, word


def test_status_keytabs_list_known_group_principals_only(tmp_path):
    home = h.new_home(tmp_path)
    krb = home / ".krb5"
    krb.mkdir()
    (krb / "mu2eshift.keytab").write_text("2 %s\n2 alice@FNAL.GOV\n3 host/unknown.fnal.gov@FNAL.GOV\n" % GROUP_PRINCIPAL)
    os.chmod(str(krb / "mu2eshift.keytab"), 0o644)
    stage = h.build_tree(tmp_path / "payload")
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path,
                 script=stage / "runtime" / "bin" / "mu2edaq-dotfiles", env={"SHIM_ID_USER": "mu2eshift"})
    kt = r.json["kerberos"]["keytab"]
    assert kt["expected"] == "mu2eshift.keytab" and kt["present"] is True and kt["dir"] == str(krb)
    (f,) = kt["files"]
    assert f == {"name": "mu2eshift.keytab", "mode": "0644", "owner_ok": True, "principals": [GROUP_PRINCIPAL],
                 "unknown": 2}
    assert "alice" not in r.out and "unknown.fnal.gov" not in r.out
    assert {"W_KEYTAB_PERMS", "W_KEYTAB_PRINCIPAL_UNKNOWN", "W_K5LOGIN_MISSING"} <= _codes(r)
    # A group account without its keytab (and no fallback): W_KEYTAB_MISSING.
    (krb / "mu2eshift.keytab").unlink()
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path,
                 script=stage / "runtime" / "bin" / "mu2edaq-dotfiles", env={"SHIM_ID_USER": "mu2eshift"})
    assert r.json["kerberos"]["keytab"]["present"] is False and "W_KEYTAB_MISSING" in _codes(r)
    (krb / "mu2edaq.keytab").write_text("2 %s\n" % GROUP_PRINCIPAL)
    os.chmod(str(krb / "mu2edaq.keytab"), 0o600)
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path,
                 script=stage / "runtime" / "bin" / "mu2edaq-dotfiles", env={"SHIM_ID_USER": "mu2eshift"})
    assert r.json["kerberos"]["keytab"]["present"] is True and "W_KEYTAB_MISSING" not in _codes(r)


def test_status_classifies_kerberos_caches_without_printing_principals(tmp_path):
    home = h.new_home(tmp_path)
    stage = h.build_tree(tmp_path / "payload")
    script = stage / "runtime" / "bin" / "mu2edaq-dotfiles"
    uid = os.getuid()
    now = int(time.time())
    shared = tmp_path / "krb5root" / "tmp" / ("krb5cc_%d" % uid)  # the shim's view of FILE:/tmp/krb5cc_<uid>
    shared.parent.mkdir(parents=True)

    def cache(path, principal, expires):
        path.write_text("fake-krb5-ccache 1\nprincipal %s\nissued %d\nexpires %d\n" % (principal, now - 60, expires))
        os.chmod(str(path), 0o600)

    cache(shared, "alice@FNAL.GOV", now + 3600)
    ccdir = tmp_path / "ccache"  # DF_CCACHE_DIR of h.base_env
    ccdir.mkdir(exist_ok=True)
    cache(ccdir / ("krb5cc_%d_mu2e_old1" % uid), GROUP_PRINCIPAL, now - 3600)
    cache(ccdir / ("krb5cc_%d_mu2e_live" % uid), GROUP_PRINCIPAL, now + 3600)
    cache(ccdir / ("krb5cc_%d_mu2e_mine" % uid), GROUP_PRINCIPAL, now - 3600)
    env = {"KRB5CCNAME": "FILE:%s" % (ccdir / ("krb5cc_%d_mu2e_mine" % uid))}
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path, script=script, env=env)
    cc = r.json["kerberos"]["ccache"]
    assert cc["shared_present"] is True and cc["shared_has_person"] is True
    assert cc["private_count"] == 3 and cc["stale_count"] == 1  # this process's own cache is not stale
    assert {"W_CCACHE_SHARED", "W_STALE_CACHES"} <= _codes(r)
    assert "alice" not in r.out and "alice" not in r.err
    cache(shared, GROUP_PRINCIPAL, now + 3600)
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path, script=script, env=env)
    assert r.json["kerberos"]["ccache"]["shared_has_person"] is False and "W_CCACHE_SHARED" not in _codes(r)
    shared.unlink()
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path, script=script, env=env)
    assert r.json["kerberos"]["ccache"]["shared_present"] is False
    assert r.json["kerberos"]["ccache"]["shared_has_person"] is None


def test_status_ssh_expectations_use_the_accounts_config(tmp_path, a4repo):
    """A6 hand-off 1.2 item 4: the rows run against ~/.ssh/config, so ~/.ssh/config.local (read
    first) shows up as W_SSH_EXPECTATION; a config that ssh -G rejects is W_SSH_CONFIG_PARSE."""
    home = _installed(tmp_path, a4repo)
    local = home / ".ssh" / "config.local"
    local.write_text("Host calo-01\n    HostName somewhere-else\n")
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    exp = r.json["ssh"]["expectations"]
    assert exp["checked"] == 4 and exp["failed"] == 1
    assert exp["failures"] == [{"dest": "calo-01", "key": "hostname", "expected": "mu2e-calo-01",
                                "actual": "somewhere-else"}]
    assert "W_SSH_EXPECTATION" in _codes(r)
    local.write_text("Host calo-01\n    ProxyJump gw.example.invalid\n")
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert r.json["ssh"]["expectations"]["failures"] == [
        {"dest": "calo-01", "key": "proxyjump", "expected": "none", "actual": "gw.example.invalid"}]
    local.write_text("ThisIsNotAnOption yes\n")
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    ssh = r.json["ssh"]
    assert ssh["config_parse_ok"] is False and ssh["expectations"]["checked"] == 0 and ssh["detail"]
    assert "W_SSH_CONFIG_PARSE" in _codes(r)
    local.write_text("")
    os.chmod(str(home / ".ssh" / "config"), 0o644)
    (home / ".ssh" / "id_test").write_text("not a key\n")
    os.chmod(str(home / ".ssh" / "id_test"), 0o644)
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    ssh = r.json["ssh"]
    assert ssh["config_ok"] is False and ssh["keys"] == 1 and ssh["keys_perms_bad"] == 1
    assert "W_SSH_PERMS" in _codes(r)


def test_status_parse_checks_the_login_files(tmp_path, a4repo):
    home = _installed(tmp_path, a4repo)
    local = h.mu(home) / "local"
    local.mkdir(exist_ok=True)
    (local / "interactive.sh").write_text("if then fi\n")
    (local / "env.sh").write_text("export A4_OK=1\n")
    before = h.snapshot(home)
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert h.snapshot(home) == before
    syntax = {(e["shell"], e["file"]): e["ok"] for e in r.json["shells"]["syntax"]}
    assert syntax[("bash", ".mu2edaq/local/interactive.sh")] is False
    assert syntax[("bash", ".mu2edaq/local/env.sh")] is True
    assert "E_RC_SYNTAX" in _codes(r)
    detail = [i["detail"] for i in r.json["issues"] if i["code"] == "E_RC_SYNTAX"][0]
    assert ".mu2edaq/local/interactive.sh (bash -n)" in detail
    if r.json["shells"]["available"]["tcsh"]:
        (local / "interactive.sh").unlink()
        # tcsh -n finds lexical errors (an unterminated if only fails when it runs).
        (local / "interactive.csh").write_text('echo "unterminated\n')
        r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
        syntax = {(e["shell"], e["file"]): e["ok"] for e in r.json["shells"]["syntax"]}
        assert syntax[("tcsh", ".mu2edaq/local/interactive.csh")] is False and "E_RC_SYNTAX" in _codes(r)


def test_status_reports_interrupted_installs_and_locks(tmp_path, a4repo):
    home = _installed(tmp_path, a4repo)
    rel = h.mu(home) / "releases"
    (rel / "v0.9.1-20991231T000000Z.tmp").mkdir()
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert r.json["lock"]["staging"] == [".mu2edaq/releases/v0.9.1-20991231T000000Z.tmp"]
    assert "E_INSTALL_FAILED" in _codes(r)
    # A check.lock of a dead process on this host is stale too.
    p = subprocess.Popen(["/bin/sh", "-c", "exit 0"])
    p.wait()
    lock = h.mu(home) / "state" / "check.lock"
    lock.mkdir()
    (lock / ("owner.mu2e-trk-01.%d" % p.pid)).write_text(
        "host=mu2e-trk-01\npid=%d\nstarted=%d\nperson=-\nversion=-\ncmd=x\n" % (p.pid, time.time()))
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert r.json["lock"]["check"]["state"] == "stale" and "E_LOCK_STALE" in _codes(r)
    assert "check.lock" in [i["detail"] for i in r.json["issues"] if i["code"] == "E_LOCK_STALE"][0]


def test_status_of_the_supporting_packages_and_ssh_selector(tmp_path):
    packages = "mu2edaq-cluster-tools\thttps://github.com/Mu2e/mu2edaq-cluster-tools.git\tt01.01.01\t./install.sh\t-\tssh-selector --version\n"
    stage = h.build_tree(tmp_path / "payload", packages_tsv=packages)
    script = stage / "runtime" / "bin" / "mu2edaq-dotfiles"
    home = h.new_home(tmp_path)
    r = h.run_df(home, ["status", "--json", "--no-network", "--source", str(stage)], tmp_path, script=script)
    (pkg,) = r.json["packages"]["packages"]
    assert pkg["name"] == "mu2edaq-cluster-tools" and pkg["status"] == "not-installed" and pkg["present"] is False
    assert r.json["ssh"]["selector"] == {"present": False, "config": None, "ok": None}
    assert {"W_SSH_SELECTOR", "W_TOOL_MISSING"} <= _codes(r)
    bindir = home / ".local" / "bin"
    bindir.mkdir(parents=True)
    (bindir / "ssh-selector").write_text("#!/bin/sh\necho 'ssh-selector 1.1.1'\n")
    os.chmod(str(bindir / "ssh-selector"), 0o755)
    cfg = home / ".config" / "mu2edaq" / "cluster-tools" / "mu2e_daq.yaml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("hosts: {}\n")
    r = h.run_df(home, ["status", "--json", "--no-network", "--source", str(stage)], tmp_path, script=script)
    assert r.json["ssh"]["selector"] == {"present": True, "config": str(cfg), "ok": True}
    assert "W_SSH_SELECTOR" not in _codes(r)
    (bindir / "ssh-selector").write_text("#!/bin/sh\nexit 3\n")
    r = h.run_df(home, ["status", "--json", "--no-network", "--source", str(stage)], tmp_path, script=script)
    assert r.json["ssh"]["selector"]["ok"] is False and "W_SSH_SELECTOR" in _codes(r)


def test_verify_and_diff(tmp_path, a4repo):
    home = h.new_home(tmp_path)
    h.clone_into(a4repo.path, home, "v0.9.0")
    nothing = h.run_df(home, ["verify"], tmp_path)
    assert nothing.rc == 4, nothing
    assert h.install(home, tmp_path).rc == 0
    assert h.run_df(home, ["verify"], tmp_path).out == ""
    assert h.run_df(home, ["diff"], tmp_path).rc == 0
    with open(str(home / ".bashrc"), "a") as fh:
        fh.write("alias mine='true'\n")
    (home / ".logout").unlink()
    v = h.run_df(home, ["verify"], tmp_path)
    assert v.rc == 1 and v.out.splitlines() == ["modified .bashrc", "missing .logout"], v
    d = h.run_df(home, ["diff"], tmp_path)
    assert d.rc == 1 and "+alias mine='true'" in d.out and "missing: ~/.logout" in d.out, d
    d = h.run_df(home, ["diff", "~/.logout"], tmp_path)
    assert d.rc == 1 and "alias mine" not in d.out
    d = h.run_df(home, ["diff", ".profile"], tmp_path)
    assert d.rc == 0 and d.out == ""
    (h.mu(home) / "current" / "MANIFEST").write_text("garbage\n")
    v = h.run_df(home, ["verify", "--json"], tmp_path)
    assert v.rc == 1 and v.json["state"] == "manifest-corrupt", v
    st = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert st.json["integrity"]["status"] == "manifest-corrupt" and st.json["integrity"]["manifest_sha256_ok"] is False
    assert "E_MANIFEST_CORRUPT" in _codes(st)


def test_doctor(tmp_path, a4repo):
    home = h.new_home(tmp_path)
    h.clone_into(a4repo.path, home, "v0.9.0")
    assert h.install(home, tmp_path).rc == 0
    (h.mu(home) / "dotfiles.env").write_text("# comment\nMU2EDAQ_DOTFILES_BANNER=never\nexport X=1\n"
                                             "MU2EDAQ_DOTFILES_SKIP=$(evil)\n")
    (home / "bin").mkdir()
    (home / "bin" / "get_krb_principal.sh").write_text("#!/bin/sh\n")
    ccdir = tmp_path / "ccache-doctor"
    ccdir.mkdir()
    uid = os.getuid()
    now = int(time.time())
    (ccdir / ("krb5cc_%d_mu2e_old1" % uid)).write_text(
        "fake-krb5-ccache 1\nprincipal %s\nissued %d\nexpires %d\n" % (GROUP_PRINCIPAL, now - 90000, now - 3600))
    (ccdir / ("krb5cc_%d_mu2e_live" % uid)).write_text(
        "fake-krb5-ccache 1\nprincipal %s\nissued %d\nexpires %d\n" % (GROUP_PRINCIPAL, now, now + 3600))
    env = {"DF_CCACHE_DIR": str(ccdir)}
    st = h.run_df(home, ["status", "--json", "--no-network"], tmp_path, env=env)
    assert st.json["legacy"]["helpers"] == ["bin/get_krb_principal.sh"] and "W_LEGACY_FILES" in _codes(st)
    r = h.run_df(home, ["doctor", "--json"], tmp_path, env=env)
    assert r.rc == 1, r
    doc = r.json
    assert doc["schema"] == "mu2edaq-dotfiles/doctor/1" and doc["installed"] is True
    assert doc["caches"] == {"expired": 1, "cleaned": 0}
    notes = " ".join(doc["notes"])
    assert "dotfiles.env line 3" in notes and "dotfiles.env line 4" in notes and "line 2" not in notes
    assert "bin/get_krb_principal.sh" in notes
    assert "W_STALE_CACHES" in {i["code"] for i in doc["issues"]}
    r = h.run_df(home, ["doctor", "--json", "--clean-caches"], tmp_path, env=env)
    assert r.json["caches"] == {"expired": 1, "cleaned": 1}
    assert "W_STALE_CACHES" not in {i["code"] for i in r.json["issues"]}
    assert sorted(p.name for p in ccdir.iterdir()) == ["krb5cc_%d_mu2e_live" % uid]
    t = h.run_df(home, ["doctor", "--timing"], tmp_path, env=env)
    assert t.rc in (0, 1) and "Recovery:" in t.out, t
