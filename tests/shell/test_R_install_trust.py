"""Stream R-FIX: what the installer verifies is what it installs, and how a verification fails
(review installer-trust-2; INTERFACES 17.1 OD-4; contract 1.4).

* The installer verified refs/tags/TAG, then re-resolved TAG by name and archived that commit.
  A concurrent `update` (force-fetch of every v* tag, without install.lock) or a deploy transport
  could move the ref inside the verification window, and an unsigned commit was activated with
  "verified": true. The verifier now answers `ok <fpr> <tag object> <commit>`; the installer
  archives exactly that commit and stops (exit 6) when the ref moved meanwhile. `update` takes
  install.lock before it fetches.
* OD-4: a verification that fails for an environment reason (timeout, no gpg, clone, pinned list,
  tag or commit) exits 4; only a trust failure exits 6.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A4"))
import a4_helpers as h  # noqa: E402

pytestmark = [pytest.mark.shell]


def _home(tmp_path, repo, tag="v0.9.0"):
    home = h.new_home(tmp_path)
    h.clone_into(repo.path, home, tag)
    return home


def test_a_tag_moved_during_verification_installs_nothing(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    good = repo.release("0.9.0")
    # M: same VERSION, one more file; an unsigned (here: lightweight) v0.9.0 on origin points at it.
    evil = repo.release("0.9.0", edits={"runtime/EVIL_MARKER": "evil\n"}, tag=False)
    h.git(repo.path, "tag", "evil-0.9.0", evil)
    h.git(repo.path, "tag", "-d", "v0.9.0")
    h.git(repo.path, "tag", "-a", "v0.9.0", "-m", "v0.9.0", good)
    home = _home(tmp_path, repo)
    clone = home / ".mu2edaq" / "bootstrap"
    # Inside the verifier, after it resolved the objects: what another host's update would do.
    hook = "git -C '%s' tag -f v0.9.0 %s >/dev/null 2>&1" % (clone, evil)
    r = h.install(home, tmp_path, env={"STUB_VERIFY_HOOK": hook})
    assert r.rc == 6, r
    assert "changed during the verification" in r.json["error"], r.json["error"]
    assert h.current_id(home) is None and h.release_dirs(home) == []


def test_the_installed_commit_is_the_verified_one(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    good = repo.release("0.9.0")
    home = _home(tmp_path, repo)
    r = h.install(home, tmp_path)
    assert r.rc == 0 and r.json["commit"] == good, r


def test_update_takes_the_lock_before_it_fetches(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    home = _home(tmp_path, repo)
    assert h.install(home, tmp_path).rc == 0
    repo.release("0.9.1")
    lock = h.mu(home) / "state" / "install.lock"
    lock.mkdir()
    (lock / "owner.otherhost.1").write_text("host=otherhost\npid=1\nstarted=9999999999\nperson=x\nversion=v0.9.1\n"
                                             "cmd=mu2edaq-dotfiles install\n")
    r = h.run_df(home, ["update", "--yes", "--json", "--no-packages"], tmp_path,
                 script=h.mu(home) / "current" / "bin" / "mu2edaq-dotfiles",
                 env={"MU2EDAQ_DOTFILES_UPDATE_REMOTE": repo.url})
    assert r.rc == 3, r
    tags = h.git(home / ".mu2edaq" / "bootstrap", "tag", "-l", "v*").split()
    assert "v0.9.1" not in tags, "nothing was fetched while another process held install.lock"


ENV_VERIFIER = """#!/bin/sh
echo "reject %s"
exit 4
"""


@pytest.mark.parametrize("reason", ["timeout", "no-gpg", "no-commit"])
def test_an_environment_failure_of_the_verifier_is_exit_4(reason, tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0", edits={"runtime/libexec/mu2edaq-verify-tag": ENV_VERIFIER % reason})
    home = _home(tmp_path, repo)
    r = h.install(home, tmp_path)
    assert r.rc == 4, r
    assert reason in r.json["error"] and "not a rejection" in r.json["error"], r.json["error"]
    assert h.current_id(home) is None


def test_a_trust_failure_stays_exit_6(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0", verifier="reject")
    home = _home(tmp_path, repo)
    r = h.install(home, tmp_path)
    assert r.rc == 6 and "rejected" in r.json["error"], r


# installer-trust-8 ------------------------------------------------------------------------------
# install without --version and update without --to chose the highest v* ref even when it was
# lightweight or unsigned: one stray tag made every plain update exit 6. They now take the newest
# annotated release tag that verifies, as mu2edaq-update-check does (at most 3 candidates).

def _stray(repo, tmp_path):
    repo.release("0.9.0")
    repo.release("0.9.1")
    home = _home(tmp_path, repo)
    assert h.install(home, tmp_path).rc == 0
    h.git(repo.path, "tag", "v9.9.9", "v0.9.1^{commit}")   # lightweight, on origin
    return home


def test_update_skips_a_stray_lightweight_tag(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    home = _stray(repo, tmp_path)
    tool = h.mu(home) / "current" / "bin" / "mu2edaq-dotfiles"
    env = {"MU2EDAQ_DOTFILES_UPDATE_REMOTE": repo.url}
    r = h.run_df(home, ["update", "--check", "--json"], tmp_path, script=tool, env=env)
    assert r.rc == 0 and r.json["candidate"] == "v0.9.1" and r.json["verified"] is True, r
    r = h.run_df(home, ["update", "--yes", "--json", "--no-packages"], tmp_path, script=tool, env=env)
    assert r.rc == 0 and r.json["version"] == "v0.9.1", r


def test_install_without_version_skips_a_stray_tag(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    repo.release("0.9.1")
    h.git(repo.path, "tag", "v9.9.9", "v0.9.1^{commit}")
    home = _home(tmp_path, repo)
    r = h.run_df(home, ["install", "--json", "--no-packages", "--trust-fingerprint", h.TEST_FPR], tmp_path)
    assert r.rc == 0 and r.json["version"] == "v0.9.1", r


def test_update_reports_the_newest_rejection_when_nothing_verifies(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    home = _home(tmp_path, repo)
    assert h.install(home, tmp_path).rc == 0
    repo.release("0.9.1", verifier="reject")
    # The installed release's verifier decides: make it reject, as a bad signature would.
    tool = h.mu(home) / "current" / "bin" / "mu2edaq-dotfiles"
    verifier = h.mu(home) / "current" / "libexec" / "mu2edaq-verify-tag"
    os.chmod(str(verifier), 0o755)
    verifier.write_text((h.HERE / "verify-tag-reject").read_text())
    r = h.run_df(home, ["update", "--check", "--json"], tmp_path, script=tool,
                 env={"MU2EDAQ_DOTFILES_UPDATE_REMOTE": repo.url})
    assert r.rc == 6 and "BADSIG" in r.json["error"] and r.json["candidate"] == "v0.9.1", r


# installer-trust-5 ------------------------------------------------------------------------------
# repair re-created a missing clone and checked out the installed tag BY NAME, unverified: the
# work tree was whatever origin's tag named, and the recovery text told people to run it. It now
# checks out only the commit the installed verifier accepts and that is the installed commit.

def _repair_setup(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    good = repo.release("0.9.0")
    home = _home(tmp_path, repo)
    assert h.install(home, tmp_path).rc == 0
    shutil.rmtree(str(home / ".mu2edaq" / "bootstrap"))
    return repo, good, home


def test_repair_reclones_and_checks_out_the_verified_installed_commit(tmp_path):
    repo, good, home = _repair_setup(tmp_path)
    vlog = tmp_path / "verify.log"
    r = h.run_df(home, ["repair", "--yes", "--json"], tmp_path, script=h.mu(home) / "current" / "bin" / "mu2edaq-dotfiles",
                 env={"MU2EDAQ_DOTFILES_UPDATE_REMOTE": repo.url, "STUB_VERIFY_LOG": str(vlog)})
    assert r.rc == 0, r
    assert vlog.read_text().count("argv:") == 1, "the installed verifier checked the re-cloned tag"
    assert h.git(home / ".mu2edaq" / "bootstrap", "rev-parse", "HEAD").strip() == good


def test_repair_never_checks_out_a_replaced_tag(tmp_path):
    repo, good, home = _repair_setup(tmp_path)
    evil = repo.release("0.9.0", edits={"runtime/EVIL_MARKER": "x\n"}, tag=False)
    h.git(repo.path, "tag", "-f", "v0.9.0", evil)            # lightweight, unsigned
    r = h.run_df(home, ["repair", "--yes", "--json"], tmp_path, script=h.mu(home) / "current" / "bin" / "mu2edaq-dotfiles",
                 env={"MU2EDAQ_DOTFILES_UPDATE_REMOTE": repo.url})
    assert r.rc == 6 and "without a checkout" in r.err, r
    clone = home / ".mu2edaq" / "bootstrap"
    assert not (clone / "runtime").exists(), "no work tree of unverified code"


# installer-trust-6 ------------------------------------------------------------------------------
# An install killed right after the swap (before step 10) left no trust pin, no history line and
# no home-id, and the rerun took the no-op path, which returned before them: every later update
# check then ended in error:no-pinned and status said E_TRUST.

def test_a_rerun_after_a_kill_at_trust_pins_trust_and_records_history(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    home = _home(tmp_path, repo)
    r = h.install(home, tmp_path, env={"DF_TEST_KILL_AT": "trust"})
    assert r.rc == -9, r
    state = h.mu(home) / "state"
    assert not (state / "trust-pinned" / "signers.fpr").exists()
    r = h.install(home, tmp_path)
    assert r.rc == 0 and r.json["changed"] is False, r
    assert h.TEST_FPR in (state / "trust-pinned" / "signers.fpr").read_text()
    assert (state / "home-id").is_file()
    assert h.current_id(home) in (state / "history.log").read_text()
    # Another rerun is a plain no-op again: no new history line, the pin untouched.
    lines = (state / "history.log").read_text()
    r = h.install(home, tmp_path)
    assert r.rc == 0 and r.json["trust_pinned_updated"] is False and (state / "history.log").read_text() == lines


def test_an_upgrade_killed_at_trust_pins_the_rotated_list_on_rerun(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    repo.release("0.9.1", edits={"config/release-signers.fpr": "%s\n%s\n" % (h.TEST_FPR, h.OTHER_FPR)})
    home = _home(tmp_path, repo)
    assert h.install(home, tmp_path).rc == 0
    h.git(home / ".mu2edaq" / "bootstrap", "fetch", "-q", "origin", "+refs/tags/*:refs/tags/*")
    assert h.install(home, tmp_path, version="v0.9.1", env={"DF_TEST_KILL_AT": "trust"}).rc == -9
    r = h.install(home, tmp_path, version="v0.9.1")
    assert r.rc == 0, r
    assert h.OTHER_FPR in (h.mu(home) / "state" / "trust-pinned" / "signers.fpr").read_text()


# BS-004 (mega-review, docs/package.yaml) --------------------------------------------------------
# state/trust-pinned missing or empty: every update check ends as error:no-pinned and status says
# E_TRUST. On an account whose release is already the newest the way out is an identical reinstall
# with an out-of-band --trust-fingerprint (INTERFACES 11, OD-1); it takes the no-op path, which
# must still pin, by the rule of an activation: the verified signer is pinned (here through the
# flag), so the release's own trust/ list becomes the pinned list.

def _damage_trust(pinned, damage):
    if damage == "missing":
        shutil.rmtree(str(pinned))
    elif damage == "no-files":
        for name in ("signers.fpr", "release-signers.asc"):
            if (pinned / name).exists():
                (pinned / name).unlink()
    elif damage == "empty-file":
        (pinned / "signers.fpr").write_text("")
    else:
        (pinned / "signers.fpr").write_text("# a list without a fingerprint\n")


@pytest.mark.parametrize("damage", ["missing", "no-files", "empty-file", "comments-only"])
@pytest.mark.parametrize("tool", ["clone", "current"])
def test_an_identical_reinstall_repins_a_missing_or_empty_trust_list(damage, tool, tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    home = _home(tmp_path, repo)
    first = h.install(home, tmp_path)
    assert first.rc == 0 and first.json["trust_pinned_updated"] is True, first
    state = h.mu(home) / "state"
    pinned = state / "trust-pinned"
    want = {name: (pinned / name).read_bytes() for name in ("signers.fpr", "release-signers.asc")}
    history = (state / "history.log").read_text()
    _damage_trust(pinned, damage)
    script = None if tool == "clone" else h.mu(home) / "current" / "bin" / "mu2edaq-dotfiles"
    r = h.install(home, tmp_path, script=script)
    assert r.rc == 0, r
    assert r.json["changed"] is False and r.json["release_id"] == first.json["release_id"], r.json
    assert r.json["trust_pinned_updated"] is True and "--trust-fingerprint" in r.json["pinned_from"], r.json
    assert {name: (pinned / name).read_bytes() for name in want} == want
    assert h.mode(pinned) & 0o777 == 0o750
    # Still a no-op: no new release, no backup, no history line (one names this release already).
    assert h.release_dirs(home) == [first.json["release_id"]] and (state / "history.log").read_text() == history
    st = h.run_df(home, ["status", "--json", "--no-network"], tmp_path, script=script)
    assert st.json["trust"]["pinned"] == [h.TEST_FPR], st
    assert "E_TRUST" not in [i["code"] for i in st.json["issues"]], st.json["issues"]


def test_an_identical_reinstall_without_a_fingerprint_cannot_pin(tmp_path):
    """Nothing in the home vouches for a signer once trust-pinned is gone (the installed release's
    own list is the candidate's kind of data): the reinstall needs --trust-fingerprint, and
    without it changes nothing."""
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    home = _home(tmp_path, repo)
    assert h.install(home, tmp_path).rc == 0
    pinned = h.mu(home) / "state" / "trust-pinned"
    shutil.rmtree(str(pinned))
    before = h.snapshot(home)
    r = h.run_df(home, ["install", "--version", "v0.9.0", "--json", "--no-packages"], tmp_path)
    assert r.rc == 6 and "no pinned release signers" in r.json["error"], r
    assert not pinned.exists() and h.snapshot(home) == before


def test_an_intact_trust_list_is_left_alone_by_an_identical_reinstall(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    home = _home(tmp_path, repo)
    assert h.install(home, tmp_path).rc == 0
    signers = h.mu(home) / "state" / "trust-pinned" / "signers.fpr"
    before = (signers.read_bytes(), signers.stat().st_mtime_ns)
    r = h.install(home, tmp_path)
    assert r.rc == 0 and r.json["changed"] is False and r.json["trust_pinned_updated"] is False, r
    assert (signers.read_bytes(), signers.stat().st_mtime_ns) == before
