"""Stream A5: runtime/libexec/mu2edaq-update-check (INTERFACES 7, 9.3, 9.5; DESIGN B.10).

Against a local release remote reached through a file:// URL (no network): none, ok-verified,
ok-unverified while install.lock is held elsewhere, rejected, newest rejected but an older
candidate verified, error (unreachable remote, missing clone or pinned list, bad remote), and
timeouts of ls-remote, fetch and gpg. Also: check.lock taken without waiting, the due rules
(epochs from the file content), --force, UPDATE_MODE=off, --home, isolation of git from the
user's configuration and the clone's hooks, SIGHUP immunity and lock release on SIGTERM.
"""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A5"))
import a5_helpers as a5  # noqa: E402

pytestmark = [
    pytest.mark.shell,
    pytest.mark.skipif(bool(a5.missing_tools("gpg", "git")), reason="gpg and git are needed"),
]

DAY = 86400


@pytest.fixture(scope="module")
def keys():
    kr = a5.make_signers()
    yield kr.signers
    kr.close()


class World(object):
    """An account at v1.0.0 with a clone of the release remote and key A pinned."""

    def __init__(self, tmp_path, keys):
        self.tmp = tmp_path
        self.keys = keys
        self.rel = a5.ReleaseRepo(tmp_path / "rel")
        a = keys["A"]
        self.c100 = self.rel.commit("1.0.0", keys=a.pub, fprs=[a.fpr])
        self.rel.tag("v1.0.0", self.c100, signer=a)
        self.rel.publish()
        self.home = a5.a5_home(tmp_path, version="v1.0.0")
        self.clone = self.rel.clone(self.home / ".mu2edaq" / "bootstrap")
        a5.pin(self.home, [a])
        self.state = self.home / ".mu2edaq" / "state"
        self.log = tmp_path / "shim.log"
        self.log.write_text("")

    def release(self, version, signer="A", tag=None, **kw):
        """Commit VERSION=version and tag it (signed by keys[signer], or unsigned for None)."""
        a = self.keys["A"]
        c = self.rel.commit(kw.pop("file_version", version), keys=kw.pop("keys", a.pub),
                            fprs=kw.pop("fprs", [a.fpr]))
        name = tag or "v" + version
        obj = self.rel.tag(name, c, signer=self.keys[signer] if signer else None, **kw)
        self.rel.publish()
        return obj, c

    def env(self, **extra):
        base = {"MU2EDAQ_DOTFILES_UPDATE_REMOTE": self.rel.url}
        base.update(extra)
        return a5.helper_env(self.home, self.log, tmpdir=self.tmp / "tmpdir", **base)

    def script(self):
        return self.home / ".mu2edaq" / "current" / "libexec" / "mu2edaq-update-check"

    def check(self, *args, shell=None, timeout=120, **extra):
        return a5.run(list(shell or []) + [self.script()] + list(args), self.env(**extra), timeout=timeout)

    def latest(self):
        return a5.read_latest(self.home)

    def clone_tags(self):
        out = a5.git(self.clone, "tag", "-l", env=self.rel.env)
        return sorted(out.split())

    def locks(self):
        return sorted(p.name for p in self.state.iterdir() if ".lock" in p.name) if self.state.exists() else []


@pytest.fixture
def world(tmp_path, keys):
    return World(tmp_path, keys)


def assert_fields(fields, status, tag="-", obj="-", commit="-"):
    assert fields is not None, "state/latest was not written"
    assert fields[:4] == [status, tag, obj, commit], fields
    assert abs(int(fields[4]) - time.time()) < 120, fields
    assert fields[5] == a5.SHORT, fields


# ---------------------------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------------------------
def test_none(world):
    res = world.check()
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")
    assert_fields(world.latest(), "none")
    assert world.locks() == []
    mode = (world.state / "latest").stat().st_mode & 0o777
    assert mode == 0o644


@pytest.mark.parametrize("shell", a5.POSIX_SHELLS, ids=a5.POSIX_IDS)
def test_ok_verified(world, shell):
    obj, commit = world.release("1.1.0")
    res = world.check(shell=shell[1])
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")
    assert_fields(world.latest(), "ok-verified", "v1.1.0", obj, commit)
    assert "v1.1.0" in world.clone_tags()
    assert world.locks() == []


def test_newest_is_chosen_numerically(world):
    world.release("1.2.0")
    obj, commit = world.release("1.10.0")
    world.release("1.9.0")
    assert world.check().returncode == 0
    assert_fields(world.latest(), "ok-verified", "v1.10.0", obj, commit)


def test_only_strict_annotated_tags_count(world):
    """A lightweight v9.0.0, a prerelease, a t-tag and a capital-V tag are never candidates."""
    c = world.rel.commit("9.0.0")
    world.rel.lightweight("v9.0.0", c)
    world.release("8.0.0", tag="v8.0.0-rc1")
    world.release("7.0.0", tag="t07.00.00")
    world.release("6.0.0", tag="V6.0.0")
    world.rel.publish()
    assert world.check().returncode == 0
    assert_fields(world.latest(), "none")


def test_ok_unverified_while_install_lock_is_held(world):
    """install.lock held by a live install elsewhere: nothing is fetched, no prompt will follow."""
    obj, commit = world.release("1.1.0")
    owner_dir = world.state / "install.lock"
    owner_dir.mkdir(parents=True)
    owner = owner_dir / "owner.mu2e-other-01.4242"
    owner.write_text("host=mu2e-other-01\npid=4242\nstarted=%d\nperson=alice\nversion=v1.0.0\n"
                     "cmd=mu2edaq-dotfiles install\n" % int(time.time()))
    assert world.check().returncode == 0
    assert_fields(world.latest(), "ok-unverified", "v1.1.0", obj, commit)
    assert "v1.1.0" not in world.clone_tags()
    assert owner.read_text().startswith("host=mu2e-other-01")
    assert world.locks() == ["install.lock"]


def test_rejected(world):
    obj, commit = world.release("1.1.0", signer=None)
    assert world.check().returncode == 0
    assert_fields(world.latest(), "rejected:unsigned", "v1.1.0", obj, commit)


def test_rejected_unpinned_signer(world):
    obj, commit = world.release("1.1.0", signer="C", keys=world.keys["C"].pub,
                                fprs=[world.keys["C"].fpr])
    assert world.check().returncode == 0
    assert_fields(world.latest(), "rejected:unpinned", "v1.1.0", obj, commit)


def test_newest_rejected_older_verified(world):
    obj, commit = world.release("1.1.0")
    world.release("1.2.0", signer=None)
    assert world.check().returncode == 0
    assert_fields(world.latest(), "ok-verified", "v1.1.0", obj, commit)


def test_at_most_three_candidates_are_verified(world):
    first = None
    for v in ("1.1.0", "1.2.0", "1.3.0", "1.4.0"):
        obj, commit = world.release(v, signer=None)
        if v == "1.4.0":
            first = (obj, commit)
    assert world.check().returncode == 0
    assert_fields(world.latest(), "rejected:unsigned", "v1.4.0", *first)
    assert world.clone_tags() == ["v1.0.0", "v1.2.0", "v1.3.0", "v1.4.0"]


def test_dev_install_counts_as_v0(world):
    a5.set_installed(world.home, "dev-abc1234")
    obj, commit = world.rel.rev("refs/tags/v1.0.0"), world.c100
    assert world.check().returncode == 0
    assert_fields(world.latest(), "ok-verified", "v1.0.0", obj, commit)


# ---------------------------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------------------------
def test_error_unreachable_remote(world, tmp_path):
    res = world.check(MU2EDAQ_DOTFILES_UPDATE_REMOTE="file://%s/no-such-remote.git" % tmp_path)
    assert res.returncode == 0 and res.stdout == "" and "ls-remote" in res.stderr
    assert_fields(world.latest(), "error:ls-remote")


@pytest.mark.parametrize("remote", ["-uhack", "--upload-pack=false", "file:///a b"])
def test_error_bad_remote(world, remote):
    """Option-like or blank-containing remotes are refused before git sees them."""
    assert world.check(MU2EDAQ_DOTFILES_UPDATE_REMOTE=remote).returncode == 0
    assert_fields(world.latest(), "error:bad-remote")


def test_error_no_clone(world):
    obj, commit = world.release("1.1.0")
    os.rename(str(world.clone), str(world.tmp / "clone-moved"))
    assert world.check().returncode == 0
    assert_fields(world.latest(), "error:no-clone", "v1.1.0", obj, commit)


def test_error_no_pinned_list(world):
    obj, commit = world.release("1.1.0")
    (world.state / "trust-pinned" / "signers.fpr").unlink()
    assert world.check().returncode == 0
    assert_fields(world.latest(), "error:no-pinned", "v1.1.0", obj, commit)


def slowgit(world, which, secs="60"):
    return {"PATH": "%s:%s" % (a5.SLOWGIT_DIR, a5.runtime_path()), "A5_REAL_GIT": a5.GIT,
            "A5_SLOW_GIT": which, "A5_SLOW_GIT_SECS": secs, "DF_NET_TIMEOUT": "2"}


def test_ls_remote_timeout(world):
    world.release("1.1.0")
    t0 = time.monotonic()
    res = world.check(**slowgit(world, "ls-remote"))
    secs = time.monotonic() - t0
    assert res.returncode == 0 and "timed out" in res.stderr
    assert_fields(world.latest(), "error:timeout")
    assert secs < 15, secs
    assert world.locks() == []


def test_fetch_timeout(world):
    obj, commit = world.release("1.1.0")
    t0 = time.monotonic()
    res = world.check(**slowgit(world, "fetch"))
    assert time.monotonic() - t0 < 15
    assert res.returncode == 0
    assert_fields(world.latest(), "error:timeout", "v1.1.0", obj, commit)
    assert world.locks() == []


def test_gpg_timeout_is_an_error_not_a_rejection(world):
    obj, commit = world.release("1.1.0")
    t0 = time.monotonic()
    res = world.check(SHIM_GPG_SLEEP="30", DF_TRUST_TIMEOUT="2")
    assert time.monotonic() - t0 < 30
    assert res.returncode == 0
    fields = world.latest()
    assert fields[0] in ("error:timeout", "error:gnupg-init"), fields
    assert fields[1:4] == ["v1.1.0", obj, commit]


@pytest.mark.slow
def test_http_remote_that_never_answers(world):
    """A real git-remote-http talking to a server that accepts and never answers is killed with
    its process group when DF_NET_TIMEOUT expires."""
    import socket
    import threading
    helper = subprocess.run([a5.GIT, "--exec-path"], stdout=subprocess.PIPE).stdout.decode().strip()
    if not os.path.exists(os.path.join(helper, "git-remote-http")):
        pytest.skip("git-remote-http is not installed")
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    conns = []
    stop = threading.Event()

    def serve():
        srv.settimeout(0.2)
        while not stop.is_set():
            try:
                conns.append(srv.accept()[0])
            except OSError:
                pass

    th = threading.Thread(target=serve, daemon=True)
    th.start()
    try:
        url = "http://127.0.0.1:%d/mu2edaq-bootstrap.git" % srv.getsockname()[1]
        t0 = time.monotonic()
        res = world.check(MU2EDAQ_DOTFILES_UPDATE_REMOTE=url, DF_NET_TIMEOUT="2", timeout=60)
        secs = time.monotonic() - t0
    finally:
        stop.set()
        th.join(5)
        for c in conns:
            c.close()
        srv.close()
    assert res.returncode == 0
    assert_fields(world.latest(), "error:timeout")
    assert secs < 15, secs
    assert conns, "git never connected"


# ---------------------------------------------------------------------------------------------
# Locks and due rules
# ---------------------------------------------------------------------------------------------
def test_check_lock_busy_exits_at_once(world):
    world.release("1.1.0")
    lock = world.state / "check.lock"
    lock.mkdir(parents=True)
    (lock / "owner.mu2e-other-01.4242").write_text(
        "host=mu2e-other-01\npid=4242\nstarted=%d\nperson=-\nversion=v1.0.0\ncmd=mu2edaq-update-check\n"
        % int(time.time()))
    t0 = time.monotonic()
    res = world.check("--force")
    assert time.monotonic() - t0 < 10
    assert res.returncode == 3 and res.stdout == ""
    assert world.latest() is None
    assert (lock / "owner.mu2e-other-01.4242").exists()


@pytest.mark.parametrize("status,age_h,interval,retry,due", [
    ("ok-verified", 23, None, None, False),
    ("ok-verified", 25, None, None, True),
    ("none", 2, "1", None, True),
    ("rejected:unsigned", 2, None, None, False),
    ("error:ls-remote", 1, None, None, False),
    ("error:ls-remote", 5, None, None, True),
    ("error:fetch", 2, None, "1", True),
    ("ok-unverified", -25, None, None, True),        # checked-epoch a day in the future
])
def test_due_rules(world, status, age_h, interval, retry, due):
    epoch = int(time.time()) - age_h * 3600
    tag = "-" if status in ("none",) or status.startswith("error:") else "v1.0.5"
    a5.write_latest(world.home, status, tag=tag, obj="-", commit="-", epoch=epoch, host="mu2e-other-01")
    before = (world.state / "latest").read_text()
    extra = {}
    if interval:
        extra["MU2EDAQ_DOTFILES_UPDATE_INTERVAL_H"] = interval
    if retry:
        extra["MU2EDAQ_DOTFILES_UPDATE_RETRY_H"] = retry
    assert world.check(**extra).returncode == 0
    after = (world.state / "latest").read_text()
    if due:
        assert_fields(world.latest(), "none")
    else:
        assert after == before


def test_due_rules_read_the_content_not_the_mtime(world):
    """A fresh mtime does not make an old result fresh."""
    a5.write_latest(world.home, "none", epoch=int(time.time()) - 3 * DAY)
    os.utime(str(world.state / "latest"), None)
    assert world.check().returncode == 0
    assert_fields(world.latest(), "none")


def test_force_and_dotfiles_env(world):
    a5.write_latest(world.home, "none", epoch=int(time.time()) - 60, host="mu2e-other-01")
    obj, commit = world.release("1.1.0")
    assert world.check().returncode == 0
    assert world.latest()[5] == "mu2e-other-01"                 # not due: untouched
    assert world.check("--force").returncode == 0
    assert_fields(world.latest(), "ok-verified", "v1.1.0", obj, commit)
    # dotfiles.env is honoured like at login (UPDATE_INTERVAL_H=0: always due)
    (world.home / ".mu2edaq" / "dotfiles.env").write_text("MU2EDAQ_DOTFILES_UPDATE_INTERVAL_H=0\n")
    a5.write_latest(world.home, "none", epoch=int(time.time()) - 60, host="mu2e-other-01")
    assert world.check().returncode == 0
    assert world.latest()[0] == "ok-verified"


def test_update_mode_off(world):
    world.release("1.1.0")
    assert world.check(MU2EDAQ_DOTFILES_UPDATE_MODE="off").returncode == 0
    assert world.latest() is None and world.locks() == []
    assert world.check("--force", MU2EDAQ_DOTFILES_UPDATE_MODE="off").returncode == 0
    assert world.latest()[0] == "ok-verified"


def test_home_option(world, tmp_path):
    obj, commit = world.release("1.1.0")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    env = world.env(HOME=str(elsewhere))
    res = a5.run([world.script(), "--home", str(world.home)], env)
    assert res.returncode == 0, res.stderr
    assert_fields(world.latest(), "ok-verified", "v1.1.0", obj, commit)
    assert not (elsewhere / ".mu2edaq").exists()
    assert (world.home / ".mu2edaq" / "gnupg" / "gpg.conf").is_file()


def test_git_runs_isolated(world, tmp_path):
    """A url.insteadOf in ~/.gitconfig or /etc/gitconfig-style GIT_CONFIG_* variables, GIT_DIR,
    and a reference-transaction hook in the clone change nothing."""
    obj, commit = world.release("1.1.0")
    (world.home / ".gitconfig").write_text('[url "file:///nonexistent/"]\n\tinsteadOf = %s\n' % world.rel.url)
    marker = tmp_path / "hook-ran"
    hook = world.clone / ".git" / "hooks" / "reference-transaction"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\ntouch %s\n" % marker)
    hook.chmod(0o755)
    res = world.check(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="url.file:///nowhere/.insteadOf",
                      GIT_CONFIG_VALUE_0=world.rel.url, GIT_DIR=str(tmp_path / "nowhere"),
                      GIT_SSH_COMMAND="false", DISPLAY=":99")
    assert res.returncode == 0, res.stderr
    assert_fields(world.latest(), "ok-verified", "v1.1.0", obj, commit)
    assert not marker.exists()


def test_command_line(world):
    for args in (["--bogus"], ["--home"], ["extra"]):
        res = world.check(*args)
        assert res.returncode == 2 and "usage:" in res.stderr, args
    res = world.check("--help")
    assert res.returncode == 0 and res.stdout.startswith("usage: mu2edaq-update-check")
    res = world.check("--version")
    assert (res.returncode, res.stdout) == (0, "mu2edaq-update-check v1.0.0\n")
    assert world.latest() is None


# ---------------------------------------------------------------------------------------------
# Detached behaviour
# ---------------------------------------------------------------------------------------------
def start(world, **extra):
    return subprocess.Popen([str(world.script())], env=world.env(**extra), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def wait_for(path, secs=20.0):
    deadline = time.monotonic() + secs
    while time.monotonic() < deadline:
        if path.exists():
            return True
        time.sleep(0.1)
    return False


def test_survives_sighup(world):
    env = slowgit(world, "ls-remote", secs="3")
    env["DF_NET_TIMEOUT"] = "10"
    proc = start(world, **env)
    try:
        assert wait_for(world.state / "check.lock", 10)
        time.sleep(0.5)
        os.kill(proc.pid, signal.SIGHUP)
        assert proc.wait(timeout=30) == 0
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
    # the slow "ls-remote" exits 0 with no output after 3 s: nothing newer
    assert_fields(world.latest(), "none")
    assert world.locks() == []


def test_sigterm_releases_the_lock(world):
    proc = start(world, **slowgit(world, "ls-remote", secs="30"))
    try:
        assert wait_for(world.state / "check.lock", 10)
        time.sleep(0.5)
        os.kill(proc.pid, signal.SIGTERM)
        rc = proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
    assert rc != 0
    assert world.locks() == []
