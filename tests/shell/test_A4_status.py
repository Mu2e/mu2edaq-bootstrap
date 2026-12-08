"""Stream A4: status --json (INTERFACES 9.4), verify, diff and doctor.

status must be read-only (a snapshot of the home is identical before and after), must work on
a home that was never installed when it runs from a staged tree (the 14.3 "status" payload),
must carry every top-level key of 9.4 as valid JSON, and must never print a .k5login principal
or a secret value.
"""

import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A4"))
import a4_helpers as h  # noqa: E402

pytestmark = pytest.mark.shell

PRINCIPALS = ("alice@FNAL.GOV", "bob@FNAL.GOV")


@pytest.fixture(scope="module")
def a4repo(tmp_path_factory):
    repo = h.Repo(tmp_path_factory.mktemp("a4stat") / "repo")
    repo.release("0.9.0")
    return repo


def _codes(res):
    return {i["code"] for i in res.json["issues"]}


def _check_shape(doc):
    assert list(doc) == h.STATUS_KEYS, "keys out of order or missing: %s" % sorted(set(h.STATUS_KEYS) ^ set(doc))
    assert doc["schema"] == "mu2edaq-dotfiles/status/1"
    for issue in doc["issues"]:
        assert sorted(issue) == ["code", "detail", "hint", "severity"]
        assert issue["severity"] in ("error", "warn", "info")
        assert issue["code"][:2] in ("E_", "W_", "I_")
    assert doc["exit_code"] in (0, 1)
    assert {"duplicates", "malformed", "mode", "owner_ok", "present", "principals_count"} <= set(
        doc["kerberos"]["k5login"])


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
    doc = r.json
    _check_shape(doc)
    assert h.snapshot(home) == before and not (home / ".mu2edaq").exists()
    assert doc["installed"] is False and doc["version"] is None and doc["integrity"]["checked"] is False
    assert doc["safe_mode"]["reason"] == "no-runtime"
    assert doc["account"] == "mu2etest" and doc["short"] == "mu2e-trk-01" and doc["home"] == str(home)
    classes = {f["path"]: f["class"] for f in doc["legacy"]["files"]}
    assert classes == {".bashrc": "pristine", ".bash_profile": "hand-edited", ".profile": "hand-edited"}
    pristine = [f for f in doc["legacy"]["files"] if f["path"] == ".bashrc"][0]
    assert pristine["source"] == "mu2edaq-shifter-tools" and pristine["commit"] == "abc1234"
    assert doc["legacy"]["controlroom_block"] == [".bash_profile"]
    k5 = doc["kerberos"]["k5login"]
    assert (k5["present"], k5["principals_count"], k5["malformed"], k5["duplicates"]) == (True, 4, 1, 1)
    assert k5["operator_listed"] is True and k5["mode"] == "0644" and k5["owner_ok"] is True
    assert doc["secrets_scan"]["total"] == 4 and doc["secrets_scan"]["files"] == [{"path": ".profile", "count": 4}]
    assert {"W_NOT_INSTALLED", "W_LEGACY_FILES", "W_LEGACY_BLOCK", "W_SECRET_IN_DOTFILE",
            "W_K5LOGIN_MALFORMED"} <= _codes(r)
    for secret in PRINCIPALS + ("sk-fake-a4-test-0000-value", "fake-a4-pw", "plainfakeA4"):
        assert secret not in r.out and secret not in r.err
    r2 = h.run_df(home, ["status", "--json", "--no-network", "--operator-principal", "carol@FNAL.GOV"], tmp_path,
                  script=stage / "runtime" / "bin" / "mu2edaq-dotfiles")
    assert r2.json["kerberos"]["k5login"]["operator_listed"] is False
    assert "I_K5LOGIN_OPERATOR_ABSENT" in _codes(r2)


def test_status_of_an_installed_home_is_read_only(tmp_path, a4repo):
    home = h.new_home(tmp_path)
    h.clone_into(a4repo.path, home, "v0.9.0")
    assert h.install(home, tmp_path).rc == 0
    before = h.snapshot(home)
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert r.rc == 0, r
    doc = r.json
    _check_shape(doc)
    assert h.snapshot(home) == before
    assert doc["installed"] is True and doc["version"] == "v0.9.0" and doc["release_id"] == h.current_id(home)
    assert doc["commit"] == a4repo.commit_of("v0.9.0") and doc["stub_api"] == "1" and doc["host_class"] == "mc2"
    assert doc["integrity"] == {"checked": True, "state": "ok", "clean": True, "modified": [], "missing": [],
                                "unexpected": []}
    assert doc["home_id"]["valid"] is True and doc["home_stat"]["owner_ok"] is True
    assert doc["clone"]["present"] and doc["clone"]["tag"] == "v0.9.0" and doc["clone"]["detached"]
    assert doc["trust"]["signer_pinned"] is True and doc["trust"]["pinned"] == [h.TEST_FPR]
    assert doc["lock"]["install"]["state"] == "free"
    assert doc["ssh"]["config"]["managed"] is True and doc["ssh"]["config"]["parse_ok"] is True
    assert doc["ssh"]["dir_mode"] == "0700" and doc["git"]["gitconfig"]["managed"] is True
    assert doc["issues"] == [] and doc["exit_code"] == 0
    text = h.run_df(home, ["status", "--no-network"], tmp_path)
    assert text.rc == 0 and "mu2edaq-dotfiles v0.9.0" in text.out and "no issues" in text.out


def test_status_reports_drift_update_and_stale_state(tmp_path, a4repo):
    home = h.new_home(tmp_path)
    h.clone_into(a4repo.path, home, "v0.9.0")
    assert h.install(home, tmp_path).rc == 0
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
    assert doc["integrity"]["modified"] == [".bashrc"] and doc["integrity"]["unexpected"] == [".tcshrc"]
    assert doc["update"]["available"] is True and doc["update"]["latest"]["tag"] == "v0.9.5"
    assert doc["update"]["snooze"]["tag"] == "v0.9.5"
    assert {"W_DRIFT", "W_TCSHRC_SHADOW", "W_SHARED_VAULT_TOKEN", "W_UPDATE_AVAILABLE"} <= _codes(r)
    assert "not-a-real-token-a4" not in r.out
    (state / "latest").write_text("error:network - - - %d mu2e-trk-02\n" % time.time())
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert "W_UPDATE_CHECK_FAILING" in _codes(r)


def test_status_network_checks_use_the_configured_remote(tmp_path, a4repo):
    home = h.new_home(tmp_path)
    h.clone_into(a4repo.path, home, "v0.9.0")
    assert h.install(home, tmp_path).rc == 0
    r = h.run_df(home, ["status", "--json"], tmp_path, env={"MU2EDAQ_DOTFILES_UPDATE_REMOTE": a4repo.url,
                                                           "MU2EDAQ_DOTFILES_VAULT_ADDR": "https://vault.invalid:8200"})
    doc = r.json
    assert doc["update"]["remote_checked"] is True and doc["update"]["remote_latest"] == "v0.9.0"
    assert doc["vault"]["reachable"] is False and "W_VAULT_UNREACHABLE" in _codes(r)


def test_status_keytabs_list_group_principals_only(tmp_path, a4repo):
    home = h.new_home(tmp_path)
    krb = home / ".krb5"
    krb.mkdir()
    (krb / "mu2eshift.keytab").write_text("2 mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV\n2 alice@FNAL.GOV\n")
    os.chmod(str(krb / "mu2eshift.keytab"), 0o644)
    stage = h.build_tree(tmp_path / "payload")
    r = h.run_df(home, ["status", "--json", "--no-network"], tmp_path,
                 script=stage / "runtime" / "bin" / "mu2edaq-dotfiles", env={"SHIM_ID_USER": "mu2eshift"})
    (kt,) = r.json["kerberos"]["keytab"]["files"]
    assert kt["principals"] == ["mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV"] and kt["other_count"] == 1
    assert kt["mode"] == "0644" and kt["mode_ok"] is False
    assert "alice@FNAL.GOV" not in r.out
    assert {"W_KEYTAB_PERMS", "W_K5LOGIN_MISSING"} <= _codes(r)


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


def test_doctor(tmp_path, a4repo):
    home = h.new_home(tmp_path)
    h.clone_into(a4repo.path, home, "v0.9.0")
    assert h.install(home, tmp_path).rc == 0
    (h.mu(home) / "dotfiles.env").write_text("# comment\nMU2EDAQ_DOTFILES_BANNER=never\nexport X=1\n"
                                             "MU2EDAQ_DOTFILES_SKIP=$(evil)\n")
    (home / "bin").mkdir()
    (home / "bin" / "get_krb_principal.sh").write_text("#!/bin/sh\n")
    ccdir = tmp_path / "ccache"
    ccdir.mkdir()
    uid = os.getuid()
    now = int(time.time())
    (ccdir / ("krb5cc_%d_mu2e_old1" % uid)).write_text(
        "fake-krb5-ccache 1\nprincipal mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV\nissued %d\nexpires %d\n" % (now - 90000, now - 3600))
    (ccdir / ("krb5cc_%d_mu2e_live" % uid)).write_text(
        "fake-krb5-ccache 1\nprincipal mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV\nissued %d\nexpires %d\n" % (now, now + 3600))
    env = {"DF_CCACHE_DIR": str(ccdir)}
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
    assert sorted(p.name for p in ccdir.iterdir()) == ["krb5cc_%d_mu2e_live" % uid]
    t = h.run_df(home, ["doctor", "--timing"], tmp_path, env=env)
    assert t.rc in (0, 1) and "Recovery:" in t.out, t
