"""Stream A5: runtime/libexec/mu2edaq-tail (DESIGN B.9 and B.11; INTERFACES 4, 5, 7, 9.3).

Without a terminal: banner (BANNER knob), lock state, integrity (full list / one line), update
notices, the detached spawn of the update check, and the rules "never prompts, never blocks,
never reads stdin". On a pseudo-terminal (helpers.layout.run_pty): the prompt comes last; a
timeout, "n" or Ctrl-C (trapped) writes state/update-snooze; "y" runs
~/.mu2edaq/current/bin/mu2edaq-dotfiles update --to TAG --from-prompt (a stub here, A4 owns the
real one); the snooze and its bypass by a newer candidate; every condition that suppresses the
prompt; tcsh and dash callers.

The homes have no login stubs (a5_helpers.strip_stubs), so the interactive test shells read no
rc file and the tail runs only when the test types it.
"""

import os
import pty
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A5"))
import a5_helpers as a5  # noqa: E402
from helpers.shims import read_shim_log  # noqa: E402

layout = a5.layout
pytestmark = pytest.mark.shell

BANNER = "mu2edaq-dotfiles v1.0.0 | mu2etest@mu2e-a5test-01 | person none | krb5 none | vault off"
TAG_OBJ = "a" * 40
TAG_COMMIT = "b" * 40
PROMPT_RE = r"install v1\.1\.0 now\? \(signature verified\) \[y/N\]"
SNOOZED_RE = r"not now; asking again in 24 h"
HAVE_PROC = os.path.exists("/proc/self/stat")

CHECK_STUB = """#!/bin/sh
# test stub of mu2edaq-update-check: records how it was started
{
  [ -t 0 ] && echo stdin-tty
  [ -t 1 ] && echo stdout-tty
  [ -t 2 ] && echo stderr-tty
  echo "args=$*"
} >"$HOME/check-started.tmp"
sleep "${A5_STUB_CHECK_SLEEP:-0}"
mv "$HOME/check-started.tmp" "$HOME/check-started"
"""

DOTFILES_STUB = """#!/bin/sh
# test stub of mu2edaq-dotfiles (stream A4 owns the real one)
printf '%s\\n' "$*" >"$HOME/dotfiles-args"
if [ -t 0 ]; then echo "STUB-UPDATE stdin=tty"; else echo "STUB-UPDATE stdin=other"; fi
exit "${A5_STUB_RC:-0}"
"""


class TailHome(object):
    """An installed account at v1.0.0, clean, with the clone present and an update-check stub."""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.home = a5.a5_home(tmp_path, version="v1.0.0")
        self.rel = layout.current_release(self.home)
        self.mu = self.home / ".mu2edaq"
        self.state = self.mu / "state"
        (self.mu / "bootstrap" / ".git").mkdir(parents=True)
        self.log = tmp_path / "shim.log"
        self.log.write_text("")
        self.put(self.rel / "libexec" / "mu2edaq-update-check", CHECK_STUB)

    def put(self, path, text, mode=0o755):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.chmod(str(path), mode)
        layout.write_manifest(self.home, self.rel)

    def dotfiles_stub(self):
        self.put(self.rel / "bin" / "mu2edaq-dotfiles", DOTFILES_STUB)

    def drift(self):
        """Modify one managed release file (not one the tail or the integrity check sources)."""
        (self.rel / "lib" / "emit.sh").write_text("# locally modified\n")

    def latest(self, status="ok-verified", tag="v1.1.0", age=0):
        return a5.write_latest(self.home, status, tag=tag, obj=TAG_OBJ if tag != "-" else "-",
                               commit=TAG_COMMIT if tag != "-" else "-", epoch=int(time.time()) - age)

    def snooze(self, tag="v1.1.0", until=None):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "update-snooze").write_text(
            "%s %d someone@%s\n" % (tag, until or int(time.time()) + 3600, a5.SHORT))

    def lock(self, host="mu2e-other-01", pid=4242, cmd="mu2edaq-dotfiles install", age=30, person="alice"):
        d = self.state / "install.lock"
        d.mkdir(parents=True, exist_ok=True)
        (d / ("owner.%s.%s" % (host, pid))).write_text(
            "host=%s\npid=%s\nstarted=%d\nperson=%s\nversion=v1.1.0\ncmd=%s\n"
            % (host, pid, int(time.time()) - age, person, cmd))

    def env(self, **extra):
        base = {"MU2EDAQ_DOTFILES_UPDATE_REMOTE": "file:///nonexistent/mu2edaq-bootstrap.git",
                "MU2EDAQ_DOTFILES_PROMPT_TIMEOUT": "2"}
        base.update(extra)
        return a5.helper_env(self.home, self.log, tmpdir=self.tmp / "tmpdir", **base)

    def tail(self, login=1, shell="bash", args=None, input=None, timeout=30, **extra):
        argv = [self.rel / "libexec" / "mu2edaq-tail"] + (
            args if args is not None else ["--shell=%s" % shell, "--login=%d" % login])
        t0 = time.monotonic()
        res = a5.run(argv, self.env(**extra), input=input, timeout=timeout)
        res.secs = time.monotonic() - t0
        return res

    def pty_env(self, **extra):
        env = self.env(**extra)
        env["TERM"] = extra.get("TERM", "xterm")
        env["PS1"] = "PS$ "
        return env

    def snoozed(self):
        p = self.state / "update-snooze"
        return p.read_text() if p.exists() else None

    def check_started(self, wait=0.0):
        deadline = time.monotonic() + wait
        p = self.home / "check-started"
        while True:
            if p.exists():
                return p.read_text()
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.1)


@pytest.fixture
def th(tmp_path):
    return TailHome(tmp_path)


def bash_tail(login=1):
    return "~/.mu2edaq/current/libexec/mu2edaq-tail --shell=bash --login=%d; echo TAILDONE-$?-$((40+2))\n" % login


def bash_script(*steps, login=1):
    """READY marker, the tail, the given steps, then the TAILDONE marker and exit. The marker command is typed
    without waiting for a prompt (the terminal buffers it): the bash prompt is not ours to rely on, Debian's
    /etc/bash.bashrc sets PS1 in every interactive bash (the CI ubuntu runners never showed "PS$ ")."""
    return ([(None, "echo READY-$((1))\n"), ("READY-1", bash_tail(login))] + list(steps)
            + [("TAILDONE-0-42", "exit\n")])


def assert_snooze(th, tag="v1.1.0"):
    text = th.snoozed()
    assert text is not None, "no snooze was written"
    f = text.split()
    assert len(f) == 3 and f[0] == tag and f[2] == "%s@%s" % (a5.ACCOUNT, a5.SHORT), text
    assert abs(int(f[1]) - (time.time() + 24 * 3600)) < 120, text


# ---------------------------------------------------------------------------------------------
# Without a terminal
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("banner,login,shown", [
    ("login", 1, True), ("login", 0, False), ("always", 0, True), ("always", 1, True),
    ("never", 1, False), ("never", 0, False)])
def test_banner_knob(th, banner, login, shown):
    th.latest("none", tag="-")
    res = th.tail(login=login, MU2EDAQ_DOTFILES_BANNER=banner)
    assert res.returncode == 0 and res.stdout == ""
    assert res.stderr == (BANNER + "\n" if shown else "")


def test_banner_identity_kerberos_and_vault(th):
    th.latest("none", tag="-")
    cache = th.tmp / "klist.out"
    cache.write_text("Ticket cache: FILE:/tmp/krb5cc_1000_mu2e_x\nDefault principal: mu2etest/daq@FNAL.GOV\n")
    res = th.tail(MU2EDAQ_PERSON="anorman\x1b[31m", MU2EDAQ_PERSON_SRC="krb5-login",
                  VAULT_TOKEN="s.not-a-real-token", SHIM_KLIST_STDOUT_FILE=str(cache))
    assert res.stderr == ("mu2edaq-dotfiles v1.0.0 | mu2etest@mu2e-a5test-01 | person anorman?[31m "
                          "(krb5-login) | krb5 mu2etest/daq@FNAL.GOV | vault token\n")
    assert "s.not-a-real-token" not in res.stderr
    th.log.write_text("")
    res = th.tail(MU2EDAQ_DOTFILES_KRB="off", MU2EDAQ_DOTFILES_VAULT_LOGIN="on")
    assert res.stderr == BANNER.replace("krb5 none", "krb5 off").replace("vault off", "vault no-token") + "\n"
    assert read_shim_log(th.log, cmd="klist") == []


def test_quiet_when_clean_and_current(th):
    th.latest("none", tag="-")
    res = th.tail(login=0)
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")


def test_install_lock_held(th):
    th.latest("ok-verified")
    th.drift()
    th.lock()
    res = th.tail(login=0)
    assert res.returncode == 0
    assert res.stderr.splitlines() == [
        "mu2edaq-dotfiles: install in progress by alice@mu2e-other-01",
        "mu2edaq-dotfiles: v1.1.0 is available (signature verified): mu2edaq-dotfiles update --to v1.1.0"]


def test_install_lock_stale(th):
    th.latest("none", tag="-")
    th.drift()
    dead = subprocess.Popen(["/bin/sh", "-c", "exit 0"])
    dead.wait()
    th.lock(host=a5.SHORT, pid=dead.pid)
    res = th.tail(login=0)
    assert res.stderr.splitlines() == [
        "mu2edaq-dotfiles: previous install interrupted; run mu2edaq-dotfiles repair"]


def test_install_lock_held_by_the_update_check(th):
    """The check holds install.lock while it pre-verifies: no "install in progress", the
    integrity check still runs (only the prompt waits)."""
    th.latest("none", tag="-")
    th.drift()
    th.lock(host=a5.SHORT, pid=os.getpid(), cmd="mu2edaq-update-check", person="-")
    res = th.tail(login=0)
    assert res.stderr.splitlines() == [
        "mu2edaq-dotfiles: 1 managed file(s) differ from release v1.0.0 (mu2edaq-dotfiles verify)"]


def test_integrity_full_list_in_a_login_shell(th):
    th.latest("none", tag="-")
    th.drift()
    (th.home / ".tcshrc").write_text("echo shadow\n")
    res = th.tail(login=1, MU2EDAQ_DOTFILES_BANNER="never")
    rel = th.rel.relative_to(th.home).as_posix()
    assert res.stderr.splitlines() == [
        "mu2edaq-dotfiles: 2 managed file(s) differ from release v1.0.0:",
        "  modified %s/lib/emit.sh" % rel,
        "  unexpected .tcshrc",
        "Restore: mu2edaq-dotfiles repair (local copies are backed up) / local changes belong in ~/.mu2edaq/local/"]


def test_integrity_off_and_manifest_missing(th):
    th.latest("none", tag="-")
    th.drift()
    assert th.tail(login=0, MU2EDAQ_DOTFILES_INTEGRITY="off").stderr == ""
    (th.rel / "MANIFEST").unlink()
    assert th.tail(login=0).stderr == "mu2edaq-dotfiles: manifest missing: run mu2edaq-dotfiles repair\n"


def test_update_notice_without_a_terminal(th):
    th.latest("ok-verified")
    res = th.tail(login=0, MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="15")
    assert res.returncode == 0 and res.stdout == ""
    assert res.stderr == ("mu2edaq-dotfiles: v1.1.0 is available (signature verified): "
                          "mu2edaq-dotfiles update --to v1.1.0\n")
    assert res.secs < 5 and th.snoozed() is None


@pytest.mark.parametrize("case", ["older", "same", "mode-off", "snoozed", "unverified", "error", "none"])
def test_no_update_notice(th, case):
    if case == "older":
        th.latest("ok-verified", tag="v0.9.0")
    elif case == "same":
        th.latest("ok-verified", tag="v1.0.0")
    elif case == "unverified":
        th.latest("ok-unverified")
    elif case == "error":
        th.latest("error:ls-remote", tag="-")
    elif case == "none":
        th.latest("none", tag="-")
    else:
        th.latest("ok-verified")
    if case == "snoozed":
        th.snooze("v1.1.0")
    extra = {"MU2EDAQ_DOTFILES_UPDATE_MODE": "off"} if case == "mode-off" else {}
    res = th.tail(login=0, **extra)
    assert (res.returncode, res.stderr) == (0, "")


def test_snooze_of_an_older_tag_does_not_cover_a_newer_candidate(th):
    th.latest("ok-verified", tag="v1.2.0")
    th.snooze("v1.1.0")
    assert "v1.2.0 is available" in th.tail(login=0).stderr
    th.snooze("v1.3.0")             # covers v1.2.0 (a newer candidate ignores, an older one obeys)
    assert th.tail(login=0).stderr == ""
    th.snooze("v1.2.0", until=int(time.time()) - 10)      # expired
    assert "v1.2.0 is available" in th.tail(login=0).stderr


def test_rejected_notice_only_in_login_shells(th):
    th.latest("rejected:unpinned")
    assert th.tail(login=0).stderr == ""
    res = th.tail(login=1, MU2EDAQ_DOTFILES_BANNER="never")
    assert res.stderr == ("mu2edaq-dotfiles: SECURITY: release tag v1.1.0 was rejected (unpinned) and is "
                          "not offered; tell the DAQ experts\n")


def test_clone_missing(th):
    """Without the clone the notice (or the prompt) becomes "clone missing" in every shell
    (DESIGN B.11), for a verified candidate and for the check's own error:no-clone."""
    os.rename(str(th.mu / "bootstrap"), str(th.tmp / "bootstrap-moved"))
    msg = ("mu2edaq-dotfiles: v1.1.0 is available, but the clone ~/.mu2edaq/bootstrap is missing: "
           "run mu2edaq-dotfiles repair\n")
    for status in ("ok-verified", "error:no-clone"):
        th.latest(status)
        assert th.tail(login=0).stderr == msg
        assert th.tail(login=1, MU2EDAQ_DOTFILES_BANNER="never").stderr == msg
    th.latest("error:no-clone", tag="v1.0.0")              # not newer: nothing to say
    assert th.tail(login=1, MU2EDAQ_DOTFILES_BANNER="never").stderr == ""
    os.rename(str(th.tmp / "bootstrap-moved"), str(th.mu / "bootstrap"))
    th.latest("error:no-clone")                            # the clone is back: quiet until the next check
    assert th.tail(login=1, MU2EDAQ_DOTFILES_BANNER="never").stderr == ""


def test_spawns_the_check_detached_when_due(th):
    """No state/latest yet: the check starts detached (stdio not the caller's), and the tail
    does not wait for it."""
    res = th.tail(login=0, A5_STUB_CHECK_SLEEP="3")
    assert res.returncode == 0 and res.secs < 2.5, res.secs
    assert th.check_started() is None
    started = th.check_started(wait=15)
    assert started is not None, "the update check was not started"
    assert started.splitlines() == ["args="]


@pytest.mark.parametrize("status,age_h,mode,spawn", [
    ("none", 1, "prompt", False), ("none", 25, "prompt", True), ("none", 25, "notify", True),
    ("none", 25, "off", False), ("error:ls-remote", 3, "prompt", False),
    ("error:ls-remote", 5, "prompt", True)])
def test_spawn_only_when_due(th, status, age_h, mode, spawn):
    th.latest(status, tag="-", age=age_h * 3600)
    th.tail(login=0, MU2EDAQ_DOTFILES_UPDATE_MODE=mode)
    assert (th.check_started(wait=3 if spawn else 1) is not None) == spawn


def test_never_reads_stdin(th):
    """printf PAYLOAD | (tail; cat) prints PAYLOAD: the tail consumed nothing."""
    th.latest("ok-verified")
    th.drift()
    script = "%s --shell=bash --login=1; cat" % a5.sq(th.rel / "libexec" / "mu2edaq-tail")
    res = a5.run(["/bin/sh", "-c", script], th.env(), input=b"PAYLOAD-LINE-1\nPAYLOAD-LINE-2\n", timeout=30)
    assert res.stdout == "PAYLOAD-LINE-1\nPAYLOAD-LINE-2\n"


def run_on_pty_without_ctty(argv, env, timeout=30):
    """Run argv with stdin and stdout on a pty slave that is NOT its controlling terminal.

    The session leader is dash, holding the slave opened with O_NOCTTY; argv runs as its child,
    as the tail always does (a child of the interactive shell, never a session leader). bash
    itself must not lead the session: as a session leader with a terminal on stdin it acquires
    that terminal at start-up (measured on EL9 and macOS). Returns (rc, stderr, secs, has_ctty);
    has_ctty tells whether /dev/tty could be opened anyway in this setup (the test then skips)."""
    dash = a5.which("dash")
    if not dash:
        pytest.skip("dash is needed as a session leader that does not acquire a terminal")
    lead = [dash, "-c", '"$@"; exit $?', "dash"]
    master, slave = pty.openpty()
    name = os.ttyname(slave)
    os.close(slave)

    def pre():
        os.setsid()
        fd = os.open(name, os.O_RDWR | os.O_NOCTTY)
        os.dup2(fd, 0)
        os.dup2(fd, 1)
        if fd > 2:
            os.close(fd)

    def drain():
        # A pty whose master is never read can block the slave's last close (macOS).
        while True:
            try:
                if not os.read(master, 4096):
                    return
            except OSError:
                return

    try:
        probe = subprocess.run(lead + ["/bin/sh", "-c", ": </dev/tty"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               preexec_fn=pre, timeout=10)
        t0 = time.monotonic()
        proc = subprocess.Popen(lead + [str(a) for a in argv], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env, preexec_fn=pre)
        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        _, err = proc.communicate(timeout=timeout)
        secs = time.monotonic() - t0
    finally:
        os.close(master)
    return proc.returncode, err.decode(), secs, probe.returncode == 0


@pytest.mark.pty
def test_terminal_without_controlling_tty_never_prompts(th):
    """stdin and stdout are a pty, but the process has no controlling terminal (/dev/tty fails):
    no prompt, no wait, no snooze."""
    th.latest("ok-verified")
    rc, err, secs, has_ctty = run_on_pty_without_ctty(
        [th.rel / "libexec" / "mu2edaq-tail", "--shell=bash", "--login=0"],
        th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="15"))
    if has_ctty:
        pytest.skip("/dev/tty stayed reachable without a controlling terminal on this platform")
    assert rc == 0 and secs < 5, secs
    assert err == ("mu2edaq-dotfiles: v1.1.0 is available (signature verified): "
                   "mu2edaq-dotfiles update --to v1.1.0\n")
    assert th.snoozed() is None


@pytest.mark.parametrize("what", ["garbage", "fifo", "no-state", "bad-snooze", "huge-numbers"])
def test_damaged_state_never_blocks(th, what):
    if what == "garbage":
        th.state.mkdir(parents=True, exist_ok=True)
        (th.state / "latest").write_text("ok-verified v1.1.0\x00 $(touch /nonexistent/x) `id`\n")
    elif what == "fifo":
        th.state.mkdir(parents=True, exist_ok=True)
        os.mkfifo(str(th.state / "latest"))
        os.mkfifo(str(th.state / "update-snooze"))
    elif what == "no-state":
        import shutil
        shutil.rmtree(str(th.state))
    elif what == "bad-snooze":
        th.latest("ok-verified")
        th.snooze("v1.1.0", until=10 ** 15)
        (th.state / "update-snooze").write_text("v1.1.0 999999999999999999999 x@y\n")
    else:
        a5.write_latest(th.home, "ok-verified", tag="v1.1.0", obj=TAG_OBJ, commit=TAG_COMMIT,
                        epoch=99999999999999)
    res = th.tail(login=1, timeout=20)
    assert res.returncode == 0 and res.secs < 10


def test_no_gpg_and_no_network_at_login(th):
    th.latest("ok-verified")
    th.tail(login=1)
    assert read_shim_log(th.log, cmd=("gpg", "curl", "ssh", "kinit", "kdestroy", "bao")) == []


def test_command_line(th):
    for args in (["--shell=zsh", "--login=1"], ["--login=2"], ["--bogus"], ["--shell"]):
        res = th.tail(args=args)
        assert res.returncode == 2 and "usage:" in res.stderr, args
    res = th.tail(args=["--help"])
    assert res.returncode == 0 and res.stdout.startswith("usage: mu2edaq-tail")
    res = th.tail(args=["--version"])
    assert (res.returncode, res.stdout) == (0, "mu2edaq-tail v1.0.0\n")
    th.latest("none", tag="-")
    res = th.tail(args=["--shell", "csh", "--login", "0"])
    assert (res.returncode, res.stderr) == (0, "")


@pytest.mark.slow
@pytest.mark.skipif(bool(a5.missing_tools("gpg", "git")), reason="gpg and git are needed")
def test_spawned_real_update_check_end_to_end(tmp_path):
    """The tail starts the real mu2edaq-update-check, which verifies a newer release from a
    file:// remote; the next login shows the prompt condition (here: the notice)."""
    kr = a5.make_signers()
    try:
        a = kr.signers["A"]
        relrepo = a5.ReleaseRepo(tmp_path / "rel")
        c = relrepo.commit("1.0.0", keys=a.pub, fprs=[a.fpr])
        relrepo.tag("v1.0.0", c, signer=a)
        c = relrepo.commit("1.1.0", keys=a.pub, fprs=[a.fpr])
        obj = relrepo.tag("v1.1.0", c, signer=a)
        relrepo.publish()
        home = a5.a5_home(tmp_path, version="v1.0.0")
        relrepo.clone(home / ".mu2edaq" / "bootstrap")
        a5.pin(home, [a])
        log = tmp_path / "shim.log"
        log.write_text("")
        env = a5.helper_env(home, log, tmpdir=tmp_path / "tmpdir", MU2EDAQ_DOTFILES_UPDATE_REMOTE=relrepo.url)
        tail = layout.current_release(home) / "libexec" / "mu2edaq-tail"
        res = a5.run([tail, "--shell=bash", "--login=0"], env, timeout=30)
        assert (res.returncode, res.stderr) == (0, "")
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and a5.read_latest(home) is None:
            time.sleep(0.2)
        fields = a5.read_latest(home)
        assert fields is not None and fields[:4] == ["ok-verified", "v1.1.0", obj, c], fields
        res = a5.run([tail, "--shell=bash", "--login=0"], env, timeout=30)
        assert res.stderr == ("mu2edaq-dotfiles: v1.1.0 is available (signature verified): "
                              "mu2edaq-dotfiles update --to v1.1.0\n")
    finally:
        kr.close()


# ---------------------------------------------------------------------------------------------
# On a terminal (bash)
# ---------------------------------------------------------------------------------------------
@pytest.mark.pty
def test_prompt_timeout_writes_the_snooze(th):
    th.latest("ok-verified")
    tr = layout.run_pty("bash", th.home, bash_script((PROMPT_RE, None), (SNOOZED_RE, None)),
                        env=th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="1"), timeout=30)
    assert tr.rc == 0
    assert_snooze(th)
    # the prompt is the last thing the tail prints before its snooze message
    after = str(tr).split("[y/N]", 1)[1]
    assert re.match(r"\s*\nmu2edaq-dotfiles: not now; asking again in 24 h", after), after


@pytest.mark.pty
@pytest.mark.parametrize("answer", ["n\n", "\n", "nope\n", "N\n"])
def test_prompt_no_writes_the_snooze(th, answer):
    th.latest("ok-verified")
    layout.run_pty("bash", th.home, bash_script((PROMPT_RE, answer), (SNOOZED_RE, None)),
                   env=th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="15"), timeout=30)
    assert_snooze(th)


@pytest.mark.pty
@pytest.mark.parametrize("answer", ["y\n", "Y\n", "yes\n"])
def test_prompt_yes_runs_the_update(th, answer):
    th.latest("ok-verified")
    th.dotfiles_stub()
    tr = layout.run_pty("bash", th.home, bash_script(
        (PROMPT_RE, answer), ("STUB-UPDATE stdin=tty", None),
        (r"updated to v1\.1\.0; start a new shell to use it \(exec bash -l\)", None)),
        env=th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="15"), timeout=30)
    assert tr.rc == 0
    assert (th.home / "dotfiles-args").read_text() == "update --to v1.1.0 --from-prompt\n"
    assert th.snoozed() is None


@pytest.mark.pty
def test_prompt_yes_update_fails(th):
    th.latest("ok-verified")
    th.dotfiles_stub()
    layout.run_pty("bash", th.home, bash_script(
        (PROMPT_RE, "y\n"), (r"update to v1\.1\.0 failed \(exit 3\); mu2edaq-dotfiles status", None)),
        env=th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="15", A5_STUB_RC="3"), timeout=30)
    assert th.snoozed() is None


@pytest.mark.pty
def test_prompt_yes_without_mu2edaq_dotfiles(th):
    th.latest("ok-verified")
    stub = th.rel / "bin" / "mu2edaq-dotfiles"
    if stub.exists():
        stub.unlink()
        layout.write_manifest(th.home, th.rel)
    layout.run_pty("bash", th.home, bash_script(
        (PROMPT_RE, "y\n"),
        (r"cannot update: \S+/\.mu2edaq/current/bin/mu2edaq-dotfiles is missing; run "
         r"~/\.mu2edaq/bootstrap/runtime/bin/mu2edaq-dotfiles repair", None)),
        env=th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="15"), timeout=30)


@pytest.mark.pty
def test_ctrl_c_is_trapped_and_snoozes(th):
    """Ctrl-C at the prompt snoozes at once (well before PROMPT_TIMEOUT) and the shell carries on.
    The question is printed by the child that reads the answer, so a Ctrl-C sent as soon as the
    question is visible always reaches a reader with the default SIGINT disposition."""
    th.latest("ok-verified")
    t0 = time.monotonic()
    tr = layout.run_pty("bash", th.home, bash_script((PROMPT_RE, "\x03"), (SNOOZED_RE, None)),
                        env=th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="20"), timeout=40)
    assert time.monotonic() - t0 < 12
    assert tr.rc == 0
    assert_snooze(th)


@pytest.mark.pty
@pytest.mark.parametrize("key", ["\x1a", "\x1c"], ids=["ctrl-z", "ctrl-backslash"])
def test_ctrl_z_and_ctrl_backslash_are_ignored_at_the_prompt(th, key):
    th.latest("ok-verified")
    tr = layout.run_pty("bash", th.home, bash_script((PROMPT_RE, key), (None, "n\n"), (SNOOZED_RE, None)),
                        env=th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="15"), timeout=30)
    assert "Stopped" not in str(tr) and "Quit" not in str(tr)
    assert_snooze(th)


@pytest.mark.pty
def test_snooze_is_respected_and_a_newer_candidate_ignores_it(th):
    th.latest("ok-verified")
    th.snooze("v1.1.0")
    tr = layout.run_pty("bash", th.home, bash_script(),
                        env=th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="15"), timeout=30)
    assert "now?" not in str(tr) and "is available" not in str(tr)
    th.latest("ok-verified", tag="v1.2.0")
    layout.run_pty("bash", th.home, bash_script((r"install v1\.2\.0 now\?", "n\n"), (SNOOZED_RE, None)),
                   env=th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="15"), timeout=30)
    assert_snooze(th, "v1.2.0")


@pytest.mark.pty
@pytest.mark.parametrize("case", ["NO_PROMPT", "INSIDE_EMACS", "TERM=dumb", "notify", "lock", "clone"])
def test_conditions_that_suppress_the_prompt(th, case):
    th.latest("ok-verified")
    extra = {"MU2EDAQ_DOTFILES_PROMPT_TIMEOUT": "15"}
    expect = r"v1\.1\.0 is available \(signature verified\): mu2edaq-dotfiles update --to v1\.1\.0"
    if case == "NO_PROMPT":
        extra["MU2EDAQ_DOTFILES_NO_PROMPT"] = "1"
    elif case == "INSIDE_EMACS":
        extra["INSIDE_EMACS"] = "29.1,term:0.96"
    elif case == "TERM=dumb":
        extra["TERM"] = "dumb"
    elif case == "notify":
        extra["MU2EDAQ_DOTFILES_UPDATE_MODE"] = "notify"
    elif case == "lock":
        th.lock()
        expect = r"install in progress by alice@mu2e-other-01"
    else:
        os.rename(str(th.mu / "bootstrap"), str(th.tmp / "bootstrap-moved"))
        expect = r"the clone ~/\.mu2edaq/bootstrap is missing: run mu2edaq-dotfiles repair"
    t0 = time.monotonic()
    tr = layout.run_pty("bash", th.home, bash_script((expect, None)), env=th.pty_env(**extra), timeout=30)
    assert time.monotonic() - t0 < 10
    assert "now?" not in str(tr)
    assert th.snoozed() is None


@pytest.mark.pty
def test_prompt_counts_locally_modified_files_and_comes_last(th):
    th.latest("ok-verified", age=25 * 3600)        # due: the check is spawned before the prompt
    th.drift()
    tr = layout.run_pty("bash", th.home, bash_script(
        (r"install v1\.1\.0 now\? \(signature verified; 1 locally modified file will be backed up\) \[y/N\]",
         "n\n"), (SNOOZED_RE, None)),
        env=th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="15"), timeout=30)
    text = str(tr)
    assert text.index(BANNER) < text.index("managed file(s) differ") < text.index("now?")
    # spawned before the prompt, detached from the terminal (no stdio on the tty)
    assert th.check_started(wait=10) == "args=\n"


@pytest.mark.pty
def test_full_integrity_list_once_per_terminal_session(th):
    """Two login tails in one terminal session: the full list, then one line (Linux, where the
    session id is known); without /proc every login tail shows the full list."""
    th.latest("none", tag="-")
    th.drift()
    tr = layout.run_pty("bash", th.home, [
        (None, "echo READY-$((1))\n"), ("READY-1", bash_tail(1)), ("TAILDONE-0-42", bash_tail(1)),
        ("TAILDONE-0-42", "exit\n")], env=th.pty_env(MU2EDAQ_DOTFILES_BANNER="never"), timeout=30)
    text = str(tr)
    full = text.count("Restore: mu2edaq-dotfiles repair")
    one = text.count("differ from release v1.0.0 (mu2edaq-dotfiles verify)")
    if HAVE_PROC:
        assert (full, one) == (1, 1), text
        assert len(list((th.state / "tty").iterdir())) == 1
    else:
        assert (full, one) == (2, 0), text


# ---------------------------------------------------------------------------------------------
# tcsh and dash callers
# ---------------------------------------------------------------------------------------------
TCSH_TAIL = "~/.mu2edaq/current/libexec/mu2edaq-tail --shell=csh --login=1; echo TAILDONE-$status\n"


@pytest.mark.pty
@pytest.mark.csh
def test_tcsh_ctrl_c_and_yes(th):
    th.latest("ok-verified")
    th.dotfiles_stub()
    env = th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="20")
    start = [(None, "set prompt='PS$ '\n"), ("PS\\$ ", "echo READY-`expr 0 + 1`\n"), ("READY-1", TCSH_TAIL)]
    t0 = time.monotonic()
    layout.run_pty("tcsh", th.home, start + [(PROMPT_RE, "\x03"), (SNOOZED_RE, None),
                                              ("TAILDONE-0", "exit\n")], env=env, timeout=40)
    assert time.monotonic() - t0 < 15
    assert_snooze(th)
    (th.state / "update-snooze").unlink()
    layout.run_pty("tcsh", th.home, start + [
        (PROMPT_RE, "y\n"), (r"updated to v1\.1\.0; start a new shell to use it \(exec tcsh -l\)", None),
        ("TAILDONE-0", "exit\n")], env=env, timeout=40)
    assert (th.home / "dotfiles-args").read_text() == "update --to v1.1.0 --from-prompt\n"


@pytest.mark.pty
def test_dash_prompt(th):
    th.latest("ok-verified")
    if not a5.which("dash"):
        pytest.skip("dash is not installed")
    tail = "~/.mu2edaq/current/libexec/mu2edaq-tail --shell=sh --login=1; echo TAILDONE-$?-$((40+2))\n"
    layout.run_pty("dash", th.home, [("PS\\$ ", "echo READY-$((1))\n"), ("READY-1", tail),
                                     (PROMPT_RE, "\x03"), (SNOOZED_RE, None), ("TAILDONE-0-42", "exit\n")],
                   env=th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="20"), timeout=40)
    assert_snooze(th)
