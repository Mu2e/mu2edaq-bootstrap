"""Stream A4: the lifecycle commands of mu2edaq-dotfiles (INTERFACES 2, 8, 9.3, 9.5, 11).

rollback (trust is NOT rolled back), repair (drift, missing files, unexpected files, a dangling
current, a damaged release), uninstall --restore, disable/enable, update from a file:// origin,
GC retention (current + 2 previous + anything younger than 7 days), the install lock (a
concurrent install gets exit 3; a stale lock of a dead process is broken) and the atomicity of
the current swap under a concurrent reader.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A4"))
import a4_helpers as h  # noqa: E402
from helpers import layout  # noqa: E402

pytestmark = pytest.mark.shell

V091_EDITS = {
    "home/bashrc": (h.TREE / "home" / "bashrc").read_text() + "# fixture release 0.9.1\n",
    "config/release-signers.fpr": "# rotated list\n%s\n%s\n" % (h.TEST_FPR, h.OTHER_FPR),
}


@pytest.fixture(scope="module")
def a4repo(tmp_path_factory):
    repo = h.Repo(tmp_path_factory.mktemp("a4life") / "repo")
    repo.release("0.9.0")
    repo.release("0.9.1", edits=V091_EDITS)
    return repo


def _installed(tmp_path, repo, versions=("v0.9.0",), legacy=()):
    home = h.new_home(tmp_path)
    for name, src in legacy:
        (home / name).write_bytes((h.LEGACY / src).read_bytes())
    h.clone_into(repo.path, home, versions[0])
    ids = []
    for v in versions:
        r = h.install(home, tmp_path, version=v)
        assert r.rc == 0, r
        ids.append(h.current_id(home))
    return home, ids


def _history(home):
    return [line.split() for line in (h.mu(home) / "state" / "history.log").read_text().splitlines()]


# ---------------------------------------------------------------------------------------------
# rollback
# ---------------------------------------------------------------------------------------------
def test_rollback_to_previous_and_back(tmp_path, a4repo):
    home, (old, new) = _installed(tmp_path, a4repo, versions=("v0.9.0", "v0.9.1"))
    pinned = h.mu(home) / "state" / "trust-pinned" / "signers.fpr"
    pinned_before = pinned.read_bytes()
    assert h.OTHER_FPR in pinned_before.decode()
    r = h.run_df(home, ["rollback", "--yes", "--json"], tmp_path)
    assert r.rc == 0, r
    assert r.json["schema"] == "mu2edaq-dotfiles/rollback/1" and r.json["release_id"] == old
    assert h.current_id(home) == old and sorted(h.release_dirs(home)) == sorted([old, new])
    for name, dest in h.STUB_MAP:
        assert (home / dest).read_bytes() == (h.mu(home) / "releases" / old / "home" / name).read_bytes()
    assert pinned.read_bytes() == pinned_before  # rollback never changes trust-pinned (11)
    assert _history(home)[-1][1:4] == ["rollback", new, old]
    assert layout.check_manifest(home) == []
    r = h.run_df(home, ["rollback", "--to", new, "--yes"], tmp_path)
    assert r.rc == 0 and h.current_id(home) == new, r
    assert pinned.read_bytes() == pinned_before


def test_rollback_backs_up_drifted_stubs(tmp_path, a4repo):
    home, (old, new) = _installed(tmp_path, a4repo, versions=("v0.9.0", "v0.9.1"))
    (home / ".cshrc").write_text("# hand edit\n")
    r = h.run_df(home, ["rollback", "--yes", "--json"], tmp_path)
    assert r.rc == 0 and r.json["backup"], r
    assert (h.mu(home) / "backups" / r.json["backup"] / ".cshrc").read_text() == "# hand edit\n"
    assert h.run_df(home, ["verify"], tmp_path).rc == 0


def test_rollback_refusals(tmp_path, a4repo):
    home, (rid,) = _installed(tmp_path, a4repo)
    r = h.run_df(home, ["rollback", "--yes", "--json"], tmp_path)
    assert r.rc == 4 and h.current_id(home) == rid, r
    r = h.run_df(home, ["rollback", "--to", "v0.0.1-20200101T000000Z", "--yes"], tmp_path)
    assert r.rc == 4, r
    r = h.run_df(home, ["rollback", "--to", rid], tmp_path)  # not a terminal and no --yes
    assert r.rc in (2, 4), r


# ---------------------------------------------------------------------------------------------
# repair
# ---------------------------------------------------------------------------------------------
def test_repair_restores_drifted_missing_and_unexpected(tmp_path, a4repo):
    home, (rid,) = _installed(tmp_path, a4repo)
    rel = h.mu(home) / "releases" / rid
    (home / ".bashrc").write_text("# broken by hand\n")
    (home / ".profile").unlink()
    (rel / "sh.d" / "99-extra.sh").write_text("echo planted\n")
    v = h.run_df(home, ["verify", "--json"], tmp_path)
    assert v.rc == 1 and v.json["modified"] == [".bashrc"] and v.json["missing"] == [".profile"], v
    assert v.json["unexpected"] == [".mu2edaq/releases/%s/sh.d/99-extra.sh" % rid]
    r = h.run_df(home, ["repair", "--yes", "--json"], tmp_path)
    assert r.rc == 0, r
    assert sorted(r.json["restored"]) == [".bashrc", ".profile"]
    assert r.json["removed"] == [".mu2edaq/releases/%s/sh.d/99-extra.sh" % rid]
    bk = h.mu(home) / "backups" / r.json["backup"]
    assert (bk / ".bashrc").read_text() == "# broken by hand\n"
    assert (bk / ".mu2edaq" / "releases" / rid / "sh.d" / "99-extra.sh").read_text() == "echo planted\n"
    assert h.run_df(home, ["verify"], tmp_path).rc == 0 and h.current_id(home) == rid
    assert _history(home)[-1][1:4] == ["repair", rid, rid]


def test_repair_fixes_a_dangling_current(tmp_path, a4repo):
    home, (rid,) = _installed(tmp_path, a4repo)
    link = h.mu(home) / "current"
    link.unlink()
    os.symlink("releases/v9.9.9-20991231T000000Z", str(link))
    st = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert st.json["installed"] is False and st.json["safe_mode"]["reason"] == "no-runtime"
    assert st.json["safe_mode"]["current"] == "dangling"
    codes = {i["code"] for i in st.json["issues"]}
    assert "E_INSTALL_FAILED" in codes and "W_NOT_INSTALLED" not in codes
    r = h.run_df(home, ["repair", "--yes"], tmp_path)
    assert r.rc == 0, r
    assert h.current_id(home) == rid and h.run_df(home, ["verify"], tmp_path).rc == 0


def test_repair_rebuilds_a_damaged_release_from_the_clone(tmp_path, a4repo):
    home, (rid,) = _installed(tmp_path, a4repo)
    rel = h.mu(home) / "releases" / rid
    with open(str(rel / "lib" / "core.sh"), "a") as fh:
        fh.write("# tampered\n")
    r = h.run_df(home, ["repair", "--yes", "--json"], tmp_path)
    assert r.rc == 0, r
    new = h.current_id(home)
    assert new != rid and new.startswith("v0.9.0-")
    assert h.run_df(home, ["verify"], tmp_path).rc == 0
    assert "# tampered" not in (h.mu(home) / "releases" / new / "lib" / "core.sh").read_text()


def test_repair_recreates_a_missing_clone(tmp_path, a4repo):
    home, (rid,) = _installed(tmp_path, a4repo)
    shutil.rmtree(str(h.mu(home) / "bootstrap"))
    script = h.mu(home) / "current" / "bin" / "mu2edaq-dotfiles"
    r = h.run_df(home, ["repair", "--yes"], tmp_path, script=script,
                 env={"MU2EDAQ_DOTFILES_UPDATE_REMOTE": a4repo.url})
    assert r.rc == 0, r
    clone = h.mu(home) / "bootstrap"
    assert h.git(clone, "rev-parse", "HEAD").strip() == a4repo.commit_of("v0.9.0")


# ---------------------------------------------------------------------------------------------
# uninstall
# ---------------------------------------------------------------------------------------------
def test_uninstall_restore_latest_brings_back_the_legacy_files(tmp_path, a4repo):
    legacy = [(".bashrc", "bashrc.pristine"), (".profile", "profile.secrets"),
              (".bash_profile", "bash_profile.controlroom")]
    home = h.new_home(tmp_path)
    for name, src in legacy:
        (home / name).write_bytes((h.LEGACY / src).read_bytes())
        os.chmod(str(home / name), 0o640)
    before = h.snapshot(home)
    h.clone_into(a4repo.path, home, "v0.9.0")
    assert h.install(home, tmp_path).rc == 0
    assert h.install(home, tmp_path, version="v0.9.1").rc == 0
    (home / ".cshrc").write_text("# edited after install\n")  # a drifted managed file
    r = h.run_df(home, ["uninstall", "--restore", "latest", "--yes", "--json"], tmp_path)
    assert r.rc == 0, r
    assert sorted(r.json["restored"]) == sorted(name for name, _ in legacy)
    for name, src in legacy:
        assert (home / name).read_bytes() == (h.LEGACY / src).read_bytes() and h.mode(home / name) == 0o640
    for dest in (".cshrc", ".login", ".logout", ".bash_logout", ".gitconfig", ".ssh/config"):
        assert not (home / dest).exists(), dest
    assert not (h.mu(home) / "current").exists() and not (h.mu(home) / "releases").exists()
    assert (h.mu(home) / "backups" / r.json["backup"] / ".cshrc").read_text() == "# edited after install\n"
    assert (h.mu(home) / "secrets.env").is_file() and (h.mu(home) / "local" / "env.sh").is_file()
    assert _history(home)[-1][1] == "uninstall" and _history(home)[-1][3] == "-"
    after = h.snapshot(home, exclude=(".mu2edaq", ".ssh", ".gitconfig.local"))
    assert after == {k: v for k, v in before.items()}


def test_uninstall_restore_explicit_backup_and_plain_uninstall(tmp_path, a4repo):
    home, _ = _installed(tmp_path, a4repo, legacy=[(".bashrc", "bashrc.pristine")])
    (bk,) = h.backups(home)
    r = h.run_df(home, ["uninstall", "--restore", "20000101T000000Z", "--yes"], tmp_path)
    assert r.rc == 4, r
    r = h.run_df(home, ["uninstall", "--restore", "not-a-stamp", "--yes"], tmp_path)
    assert r.rc == 2, r
    r = h.run_df(home, ["uninstall", "--restore", bk, "--yes"], tmp_path)
    assert r.rc == 0 and (home / ".bashrc").read_bytes() == (h.LEGACY / "bashrc.pristine").read_bytes(), r
    home2, _ = _installed(tmp_path / "second", a4repo)
    r = h.run_df(home2, ["uninstall", "--yes"], tmp_path / "second")
    assert r.rc == 0 and not (home2 / ".bashrc").exists() and not (h.mu(home2) / "current").exists(), r


def test_uninstall_leaves_foreign_files_alone(tmp_path, a4repo):
    home, _ = _installed(tmp_path, a4repo)
    (h.mu(home) / "current").unlink()  # pretend nothing is installed any more
    (home / ".cshrc").write_text("# a user's own cshrc\n")
    r = h.run_df(home, ["uninstall", "--yes", "--json"], tmp_path)
    assert r.rc == 0, r
    assert (home / ".cshrc").read_text() == "# a user's own cshrc\n"
    assert not (home / ".bashrc").exists()  # still a stub: removed


# ---------------------------------------------------------------------------------------------
# disable / enable
# ---------------------------------------------------------------------------------------------
def test_disable_and_enable(tmp_path, a4repo):
    home, (rid,) = _installed(tmp_path, a4repo)
    r = h.run_df(home, ["disable"], tmp_path)
    assert r.rc == 0 and (h.mu(home) / "disable").exists(), r
    st = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert st.json["safe_mode"] == {"active": True, "reason": "file", "current": "ok", "files": [".mu2edaq/disable"]}
    assert "W_DISABLED" in {i["code"] for i in st.json["issues"]}
    assert h.run_df(home, ["disable", "--host"], tmp_path).rc == 0
    assert (h.mu(home) / "disable.mu2e-trk-01").exists()
    # The first kill switch of INTERFACES 3 wins: env, then disable, then disable.<host>.
    st = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert st.json["safe_mode"]["reason"] == "file"
    assert st.json["safe_mode"]["files"] == [".mu2edaq/disable", ".mu2edaq/disable.mu2e-trk-01"]
    st = h.run_df(home, ["status", "--json", "--no-network"], tmp_path, env={"MU2EDAQ_DOTFILES_DISABLE": "1"})
    assert st.json["safe_mode"]["reason"] == "env"
    assert h.run_df(home, ["enable"], tmp_path).rc == 0 and not (h.mu(home) / "disable").exists()
    st = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert st.json["safe_mode"]["reason"] == "host-file" and st.json["safe_mode"]["active"] is True
    assert h.run_df(home, ["enable", "--host"], tmp_path).rc == 0
    assert not (h.mu(home) / "disable.mu2e-trk-01").exists()
    st = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert st.json["safe_mode"] == {"active": False, "reason": None, "current": "ok", "files": []}
    actions = [line[1] for line in _history(home)]
    assert actions[-4:] == ["disable", "disable", "enable", "enable"]
    # The kill switch works while an install holds the lock.
    lock = h.mu(home) / "state" / "install.lock"
    lock.mkdir()
    (lock / "owner.otherhost.4242").write_text("host=otherhost\npid=4242\nstarted=%d\n" % time.time())
    assert h.run_df(home, ["disable"], tmp_path).rc == 0


# ---------------------------------------------------------------------------------------------
# update
# ---------------------------------------------------------------------------------------------
def test_update_from_the_clones_origin(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    home = h.new_home(tmp_path)
    h.clone_into(repo.path, home, "v0.9.0")
    assert h.install(home, tmp_path).rc == 0
    old = h.current_id(home)
    script = h.mu(home) / "current" / "bin" / "mu2edaq-dotfiles"
    r = h.run_df(home, ["update", "--json"], tmp_path, script=script)
    assert r.rc == 0, r
    assert h.current_id(home) == old
    repo.release("0.9.1", edits=V091_EDITS)  # a new signed tag appears upstream
    r = h.run_df(home, ["update", "--check", "--json"], tmp_path, script=script)
    assert r.rc == 0, r
    assert r.json == {"schema": "mu2edaq-dotfiles/update-check/1", "ok": True, "exit_code": 0, "error": None,
                      "installed": "v0.9.0", "candidate": "v0.9.1", "available": True, "verified": True,
                      "signer_fpr": h.TEST_FPR}
    assert h.current_id(home) == old
    r = h.run_df(home, ["update", "--from-prompt", "--json"], tmp_path, script=script)
    assert r.rc == 0 and r.json["command"] == "update" and r.json["version"] == "v0.9.1", r
    new = h.current_id(home)
    assert new.startswith("v0.9.1-") and _history(home)[-1][1:4] == ["update", old, new]
    # The clone is left detached at the installed tag (2).
    clone = h.mu(home) / "bootstrap"
    assert h.git(clone, "rev-parse", "HEAD").strip() == repo.commit_of("v0.9.1")


def test_update_without_clone_or_network(tmp_path, a4repo):
    home, _ = _installed(tmp_path, a4repo)
    script = h.mu(home) / "current" / "bin" / "mu2edaq-dotfiles"
    h.git(h.mu(home) / "bootstrap", "remote", "set-url", "origin", "file://" + str(tmp_path / "gone"))
    r = h.run_df(home, ["update", "--json"], tmp_path, script=script)
    assert r.rc == 5, r
    shutil.rmtree(str(h.mu(home) / "bootstrap"))
    r = h.run_df(home, ["update", "--json"], tmp_path, script=script)
    assert r.rc == 4 and "clone missing" in r.json["error"], r


# ---------------------------------------------------------------------------------------------
# GC (retention, INTERFACES 2)
# ---------------------------------------------------------------------------------------------
def _fake_release(home, src_id, new_id):
    rel = h.mu(home) / "releases"
    shutil.copytree(str(rel / src_id), str(rel / new_id), symlinks=True)


def _stamp(days_ago):
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(time.time() - days_ago * 86400))


def test_gc_keeps_current_two_previous_and_young_releases(tmp_path, a4repo):
    home, (a,) = _installed(tmp_path, a4repo)
    o10, o20, o30 = ("v0.8.%d-%s" % (n, _stamp(d)) for n, d in ((3, 10), (2, 20), (1, 30)))
    for rid in (o10, o20, o30):
        _fake_release(home, a, rid)
    young = "v0.8.4-" + _stamp(2)
    _fake_release(home, a, young)
    rel = h.mu(home) / "releases"
    leftover = "v0.8.9-%s.tmp" % _stamp(40)
    (rel / leftover).mkdir()
    os.symlink("v0.8.9-nowhere", str(rel / "v0.8.8-20200101T000000Z"))
    _fake_release(home, a, "custom-release")
    r = h.install(home, tmp_path, version="v0.9.1")
    assert r.rc == 0, r
    b = h.current_id(home)
    # Others by age: a (now), young (2 d), o10, o20, o30. Two previous: a, young; young also < 7 d.
    # Staging leftovers and stray symlinks go; an id without a UTC stamp is never removed.
    assert sorted(h.release_dirs(home)) == sorted([a, b, young, "custom-release"])
    assert sorted(r.json["gc_removed"]) == sorted([o10, o20, o30, leftover])


def test_gc_keeps_two_previous_even_when_old(tmp_path, a4repo):
    home, (a,) = _installed(tmp_path, a4repo)
    o10, o20, o30 = ("v0.8.%d-%s" % (n, _stamp(d)) for n, d in ((3, 10), (2, 20), (1, 30)))
    for rid in (o10, o20, o30):
        _fake_release(home, a, rid)
    r = h.install(home, tmp_path, version="v0.9.1")
    assert r.rc == 0, r
    b = h.current_id(home)
    # Others: a (now), o10, o20, o30 -> keep a and o10 (two previous), drop o20 and o30.
    assert sorted(h.release_dirs(home)) == sorted([a, b, o10])
    assert sorted(r.json["gc_removed"]) == sorted([o20, o30])
    assert h.run_df(home, ["rollback", "--to", o10, "--yes"], tmp_path).rc == 0


# ---------------------------------------------------------------------------------------------
# Lock (9.5)
# ---------------------------------------------------------------------------------------------
def test_concurrent_installs_one_gets_exit_3(tmp_path, a4repo):
    home = h.new_home(tmp_path)
    h.clone_into(a4repo.path, home, "v0.9.0")
    script = h.script_in(home)
    argv = ["/bin/sh", str(script), "install", "--version", "v0.9.0", "--trust-fingerprint", h.TEST_FPR,
            "--json", "--no-packages", "--home", str(home)]
    env = h.base_env(tmp_path, extra={"STUB_VERIFY_SLEEP": "6"})
    first = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    lock = h.mu(home) / "state" / "install.lock"
    deadline = time.time() + 30
    while time.time() < deadline and not list(lock.glob("owner.*")):
        time.sleep(0.05)
    assert list(lock.glob("owner.*")), "the first install never took the lock"
    second = h.install(home, tmp_path)
    out, err = first.communicate(timeout=120)
    assert second.rc == 3, second
    assert second.json["exit_code"] == 3 and "lock" in second.json["error"]
    assert first.returncode == 0, err.decode()
    assert json.loads(out.decode())["changed"] is True
    assert not lock.exists() and h.current_id(home)


def test_stale_lock_of_a_dead_process_is_broken(tmp_path, a4repo):
    home = h.new_home(tmp_path)
    h.clone_into(a4repo.path, home, "v0.9.0")
    p = subprocess.Popen(["/bin/sh", "-c", "exit 0"])
    p.wait()
    lock = h.mu(home) / "state" / "install.lock"
    lock.mkdir(parents=True)
    (lock / ("owner.mu2e-trk-01.%d" % p.pid)).write_text(
        "host=mu2e-trk-01\npid=%d\nstarted=%d\nperson=-\nversion=-\ncmd=x\n" % (p.pid, time.time()))
    st = h.run_df(home, ["status", "--json", "--no-network"], tmp_path)
    assert st.json["lock"]["install"]["state"] == "stale"
    assert "E_LOCK_STALE" in {i["code"] for i in st.json["issues"]}
    r = h.install(home, tmp_path)
    assert r.rc == 0, r
    assert not lock.exists()


def test_live_lock_on_another_host_blocks(tmp_path, a4repo):
    home = h.new_home(tmp_path)
    h.clone_into(a4repo.path, home, "v0.9.0")
    lock = h.mu(home) / "state" / "install.lock"
    lock.mkdir(parents=True)
    (lock / "owner.otherhost.4242").write_text(
        "host=otherhost\npid=4242\nstarted=%d\nperson=bob\nversion=v0.9.0\ncmd=x\n" % time.time())
    for args in (["install", "--version", "v0.9.0", "--trust-fingerprint", h.TEST_FPR, "--json"],
                 ["repair", "--yes", "--json"], ["uninstall", "--yes", "--json"], ["install", "--packages-only"]):
        r = h.run_df(home, args, tmp_path)
        assert r.rc in (3, 4), r
        if args[0] == "install" and "--json" in args:
            assert r.rc == 3 and "bob@otherhost" in r.json["error"], r
    assert h.current_id(home) is None


# ---------------------------------------------------------------------------------------------
# Atomic swap of current
# ---------------------------------------------------------------------------------------------
def _swap_under_reader(root, swap_cmd):
    """Run ``swap_cmd`` (a sh script) while two threads lstat() and stat() ``root/current`` in a
    loop. Returns (shell result, Counter of "<call>:<errno name>" failures)."""
    import collections
    import errno
    failures = collections.Counter()
    stop = threading.Event()

    def reader(fn, name):
        while not stop.is_set():
            try:
                fn(str(root / "current"))
            except OSError as exc:
                failures["%s:%s" % (name, errno.errorcode.get(exc.errno, exc.errno))] += 1

    threads = [threading.Thread(target=reader, args=(os.lstat, "lstat")),
               threading.Thread(target=reader, args=(os.stat, "stat"))]
    for t in threads:
        t.start()
    try:
        res = subprocess.run(["/bin/sh", "-c", swap_cmd], env={"PATH": h.BASE_PATH}, timeout=300,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    finally:
        stop.set()
        for t in threads:
            t.join()
    return res, failures


def test_current_swap_is_atomic_under_a_reader(tmp_path):
    """df_swap_link renames a new symlink over current (GNU mv -T, BSD mv -h): the name never
    disappears. On Linux nothing a reader does through the link ever fails. macOS APFS has one
    kernel quirk, also seen with a bare rename(2) (Python os.replace): while the link is being
    replaced, resolving it can fail with EINVAL (never ENOENT); lstat() never fails."""
    root = tmp_path / "mu"
    (root / "releases" / "a").mkdir(parents=True)
    (root / "releases" / "b").mkdir(parents=True)
    os.symlink("releases/a", str(root / "current"))
    lib = h.REPO_ROOT / "runtime" / "lib"
    script = (". %s; . %s; i=0; while [ $i -lt 400 ]; do "
              "df_swap_link releases/b %s/current || exit 1; df_swap_link releases/a %s/current || exit 1; "
              "i=$((i + 1)); done" % (lib / "common.sh", lib / "install.sh", root, root))
    res, failures = _swap_under_reader(root, script)
    assert res.returncode == 0, res.stderr.decode()
    assert os.readlink(str(root / "current")) == "releases/a"
    assert sorted(p.name for p in root.iterdir()) == ["current", "releases"]
    assert not any(k.startswith("lstat:") for k in failures), failures
    assert "stat:ENOENT" not in failures, failures
    if sys.platform.startswith("linux"):
        assert not failures, failures
    else:
        assert set(failures) <= {"stat:EINVAL"}, failures
    # Control: a non-atomic swap (remove, then link) is seen by the same reader.
    control = ("i=0; while [ $i -lt 200 ]; do rm -f %s/current; ln -s releases/b %s/current; "
               "rm -f %s/current; ln -s releases/a %s/current; i=$((i + 1)); done" % (root, root, root, root))
    res, failures = _swap_under_reader(root, control)
    assert res.returncode == 0 and failures["lstat:ENOENT"] > 0, failures
