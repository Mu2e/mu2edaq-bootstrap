"""Self-tests of run_shell and run_pty (stream E; INTERFACES section 15)."""

import os
import re
import time

import pytest

from helpers import layout
from helpers.layout import PtyTimeout, Result, ShellTimeout, run_pty, run_shell

pytestmark = pytest.mark.shell

SH_FAMILY = ["bash", "sh", "posix", "dash"]
ALL_KINDS = SH_FAMILY + ["tcsh"]


@pytest.fixture
def home(tmp_home):
    """A HOME whose rc files announce themselves on stderr."""
    for name in (".profile", ".bash_profile", ".bashrc"):
        (tmp_home / name).write_text("echo READ%s >&2\n" % name)
    (tmp_home / ".cshrc").write_text("echo READ.cshrc > /dev/stderr\n")
    (tmp_home / ".login").write_text("echo READ.login > /dev/stderr\n")
    return tmp_home


def reads(result):
    return re.findall(r"READ(\.\w+)", result.err)


# --- run_shell basics ------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ALL_KINDS)
def test_every_kind_runs_a_command(kind, tmp_home):
    r = run_shell(kind, tmp_home, "echo ok; exit 3")
    assert isinstance(r, Result) and isinstance(r, tuple) and len(r) == 4
    rc, out, err, secs = r
    assert (rc, out, err) == (3, "ok\n", "")
    assert 0 < secs < 10


def test_kinds_are_what_they_claim(tmp_home):
    assert run_shell("bash", tmp_home, 'echo "${BASH_VERSION:+bash}"').out == "bash\n"
    assert "posix" in run_shell("posix", tmp_home, 'echo "$SHELLOPTS"').out
    assert "posix" not in run_shell("bash", tmp_home, 'echo "$SHELLOPTS"').out
    assert run_shell("tcsh", tmp_home, "echo $?tcsh").out == "1\n"
    if os.path.realpath(layout.shell_path("dash")).endswith("dash"):
        assert run_shell("dash", tmp_home, 'echo "${BASH_VERSION:-none}"').out == "none\n"


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_environment_is_env_i(kind, tmp_home, monkeypatch):
    leaks = {"MU2EDAQ_LEAK_CHECK": "leaked", "KRB5CCNAME": "FILE:/tmp/krb5cc_leak", "SSH_AUTH_SOCK": "/leak"}
    for key, val in leaks.items():
        monkeypatch.setenv(key, val)
    r = run_shell(kind, tmp_home, "env", env={"EXTRA": "x y", "TERM": None})
    env = dict(line.split("=", 1) for line in r.out.splitlines() if "=" in line)
    assert not set(leaks) & set(env), "nothing of the pytest process leaks in"
    assert env["HOME"] == str(tmp_home)
    assert env["USER"] == env["LOGNAME"] == "mu2etest"
    assert env["PATH"] == layout.BASE_PATH
    assert env["EXTRA"] == "x y"
    assert "TERM" not in env
    # Shells add their own (PWD, SHLVL, _) and tcsh exports HOST, GROUP ... plus whatever the
    # system rc files export (EL /etc/csh.cshrc -> profile.d sets DEBUGINFOD_*): not checked.
    assert run_shell(kind, tmp_home, "echo $TERM" if kind != "tcsh" else 'echo "$TERM"').out == "dumb\n"


def test_cwd_is_home_and_stdin_is_passed(tmp_home):
    r = run_shell("bash", tmp_home, "pwd -P; cat", stdin=b"PAYLOAD\x00bytes\n")
    assert r.out == "%s\nPAYLOAD\x00bytes\n" % os.path.realpath(str(tmp_home))
    assert run_shell("sh", tmp_home, "cat", stdin="text\n").out == "text\n"
    assert run_shell("sh", tmp_home, "cat").out == "", "default stdin is empty (EOF)"


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_commands_from_stdin_when_cmd_is_none(kind, tmp_home):
    r = run_shell(kind, tmp_home, None, stdin=b"echo from-stdin\n")
    assert (r.rc, r.out) == (0, "from-stdin\n")


def test_b14_stdin_survives_bashrc(home):
    """B.14 #2: printf PAYLOAD | bash -c '. ~/.bashrc; cat' prints PAYLOAD in time."""
    r = run_shell("bash", home, ". ~/.bashrc; cat", stdin=b"PAYLOAD", timeout=5)
    assert (r.rc, r.out) == (0, "PAYLOAD")


def test_output_is_decoded_losslessly_enough(tmp_home):
    r = run_shell("sh", tmp_home, r"printf 'caf\303\251 \377\n'")
    assert r.out == "café \\xff\n"


def test_unknown_kind(tmp_home):
    with pytest.raises(ValueError):
        run_shell("zsh", tmp_home, "true")


# --- login and interactive -------------------------------------------------------------------------

@pytest.mark.parametrize("kind, login_file", [("bash", ".bash_profile"), ("sh", ".profile"),
                                              ("dash", ".profile")])
def test_login_reads_the_profile(kind, login_file, home):
    assert login_file not in reads(run_shell(kind, home, "true"))
    expected = [login_file]
    if kind == "dash" and "SURVIVED" not in run_shell("dash", home, ". /etc/profile; echo SURVIVED").out:
        # EL9: /etc/profile.d/lang.sh has bash-only syntax; dash aborts in /etc/profile and never
        # reaches ~/.profile (a platform fact the .profile stub tests must live with).
        expected = []
    assert reads(run_shell(kind, home, "true", login=True)) == expected


def test_bash_posix_mode_startup_files(home):
    """bash --posix: a login shell reads no profile at all (bash 3.2 and 5.x alike). An
    interactive one reads only $ENV on bash >= 4, but ~/.bashrc on macOS bash 3.2."""
    assert reads(run_shell("posix", home, "true", login=True)) == []
    (home / ".shrc").write_text("echo READ.shrc >&2\n")
    r = run_shell("posix", home, "true", interactive=True, env={"ENV": str(home / ".shrc")})
    assert reads(r) == ([".shrc"] if layout.find_bash()[1] >= (4,) else [".bashrc"])


def test_bash_interactive_reads_bashrc_only_when_non_login(home):
    r = run_shell("bash", home, 'case $- in *i*) echo interactive;; esac', interactive=True)
    assert (r.rc, r.out) == (0, "interactive\n")
    assert reads(r) == [".bashrc"]
    assert reads(run_shell("bash", home, "true", interactive=True, login=True)) == [".bash_profile"]


@pytest.mark.parametrize("kind", ["sh", "posix", "dash"])
def test_sh_interactive_flag(kind, tmp_home):
    r = run_shell(kind, tmp_home, 'case $- in *i*) echo interactive;; esac', interactive=True)
    assert (r.rc, r.out, r.err) == (0, "interactive\n", "")


@pytest.mark.csh
def test_tcsh_login_via_argv0_and_interactive(home):
    plain = run_shell("tcsh", home, "echo $?loginsh $?prompt")
    assert (plain.out, reads(plain)) == ("0 0\n", [".cshrc"])
    login = run_shell("tcsh", home, "echo $?loginsh $?prompt", login=True)
    assert (login.out, reads(login)) == ("1 0\n", [".cshrc", ".login"])
    inter = run_shell("tcsh", home, "echo $?loginsh $?prompt", interactive=True, login=True)
    assert "1 1" in inter.out
    assert "no access to tty" not in inter.out + inter.err, "job-control noise is stripped"
    assert reads(inter) == [".cshrc", ".login"]


def test_strip_jobctl_noise():
    text = ("bash: cannot set terminal process group (-1): Inappropriate ioctl for device\n"
            "bash: no job control in this shell\nkeep 1\n"
            "/bin/dash: 0: can't access tty; job control turned off\n"
            "Warning: no access to tty (Bad file descriptor).\nThus no job control in this shell.\nkeep 2\n")
    assert layout.strip_jobctl_noise(text) == "keep 1\nkeep 2\n"


# --- timeouts --------------------------------------------------------------------------------------

def test_timeout_kills_the_process_group(tmp_home):
    marker = tmp_home / "late"
    start = time.monotonic()
    with pytest.raises(ShellTimeout) as err:
        run_shell("sh", tmp_home, 'echo before; (sleep 2; touch "%s") & sleep 30' % marker, timeout=1)
    assert time.monotonic() - start < 6
    assert err.value.result.out == "before\n" and err.value.result.rc == -9
    assert "did not finish within 1.0s" in str(err.value)
    time.sleep(2.5)
    assert not marker.exists(), "the background child died with the group"


def test_timeout_reports_pipe_holders(tmp_home):
    with pytest.raises(ShellTimeout) as err:
        run_shell("bash", tmp_home, "sleep 30 & echo started", timeout=1)
    assert "exited (rc=0) but a process it started still holds stdout/stderr open" in str(err.value)
    r = run_shell("bash", tmp_home, "sleep 30 >/dev/null 2>&1 & echo started", timeout=5)
    assert r.out == "started\n", "a redirected background job does not block"


def test_secs(tmp_home):
    r = run_shell("sh", tmp_home, "sleep 0.3 2>/dev/null || sleep 1")
    assert r.secs >= 0.25


# --- shell discovery -------------------------------------------------------------------------------

def test_require_shell_skips_or_raises(monkeypatch):
    monkeypatch.setattr(layout, "shell_path", lambda kind: None)
    monkeypatch.delenv("MU2EDAQ_TEST_REQUIRE_SHELLS", raising=False)
    with pytest.raises(pytest.skip.Exception):
        layout.require_shell("dash")
    monkeypatch.setenv("MU2EDAQ_TEST_REQUIRE_SHELLS", "bash dash tcsh")
    with pytest.raises(layout.ShellUnavailable):
        layout.require_shell("dash")


def test_find_bash_honours_mu2edaq_test_bash(monkeypatch, tmp_path):
    fake = tmp_path / "bash"
    fake.write_text('#!/bin/sh\nprintf "5 2 21"\n')
    fake.chmod(0o755)
    monkeypatch.setenv("MU2EDAQ_TEST_BASH", str(fake))
    layout.find_bash.cache_clear()
    try:
        assert layout.find_bash() == (str(fake), (5, 2, 21))
    finally:
        monkeypatch.delenv("MU2EDAQ_TEST_BASH")
        layout.find_bash.cache_clear()
        layout.shell_path.cache_clear()
    path, version = layout.find_bash()
    assert os.access(path, os.X_OK) and len(version) == 3


def test_bash_kind_fixture(bash_kind, tmp_home):
    assert bash_kind == "bash" and bash_kind.path == layout.find_bash()[0]
    r = run_shell(bash_kind, tmp_home, 'echo "${BASH_VERSINFO[0]}"')
    assert r.out.strip() == str(bash_kind.version[0])


@pytest.mark.needs_bash5
def test_needs_bash5_runs_only_with_bash4_or_later(bash_kind, tmp_home):
    r = run_shell(bash_kind, tmp_home, 'declare -A m=([k]=v); echo "${m[k]} ${BASH_VERSINFO[0]}"')
    assert r.out.split()[0] == "v" and int(r.out.split()[1]) >= 4


# --- run_pty ---------------------------------------------------------------------------------------

@pytest.mark.pty
@pytest.mark.parametrize("kind", SH_FAMILY)
def test_pty_sh_family(kind, tmp_home):
    t = run_pty(kind, tmp_home, [(None, "echo MARK-$((40+2)); [ -t 0 ] && echo IS-A-TTY\n"),
                                  (r"MARK-42", None), (r"IS-A-TTY", "exit 4\n")], timeout=15)
    assert t.rc == 4
    assert "MARK-42" in t and "\r" not in t
    assert t.secs < 15


@pytest.mark.pty
@pytest.mark.csh
def test_pty_tcsh_login(home):
    t = run_pty("tcsh", home, [(None, "echo MARK-`expr 40 + 2` $?loginsh $?prompt\n"),
                               (r"MARK-42 1 1", "exit\n")], login=True, timeout=15)
    assert "READ.cshrc" in t and "READ.login" in t
    assert t.rc == 0


@pytest.mark.pty
def test_pty_login_and_term(home):
    t = run_pty("bash", home, [(None, 'echo "T=$TERM"; shopt -q login_shell && echo LOGIN-$((1))\n'),
                               (r"LOGIN-1", "exit\n")], login=True)
    assert "READ.bash_profile" in t and "T=xterm" in t
    t = run_pty("bash", home, [(None, 'echo "T=$TERM"\n'), (r"T=\w+\n", "exit\n")], env={"TERM": "dumb"})
    assert "T=dumb" in t and "READ.bashrc" in t


@pytest.mark.pty
@pytest.mark.parametrize("kind", ["bash", "dash", "tcsh"])
def test_pty_ctrl_c_interrupts_the_foreground_job(kind, tmp_home):
    # Wait for the shell to answer before sending a signal character: typed input is buffered
    # by the terminal, but a ^C that arrives during start-up kills the shell. Likewise the
    # foreground job announces itself before it is interrupted (else the ^C can reach the
    # shell between reading the line and handing the terminal to the job).
    ready = "echo READY-`expr 0 + 1`\n"
    job = "sh -c 'echo SLEEPING-`expr 0 + 1`; exec sleep 30'\n"
    start = time.monotonic()
    t = run_pty(kind, tmp_home, [(None, ready), (r"READY-1", job), (r"SLEEPING-1\n", "\x03"),
                                 (None, "echo after-`expr 0 + 1`-int\n"),
                                 (r"after-1-int", "exit\n")], timeout=20)
    assert time.monotonic() - start < 15
    assert "after-1-int" in t


@pytest.mark.pty
def test_pty_timeout_raises_with_transcript(tmp_home):
    start = time.monotonic()
    with pytest.raises(PtyTimeout) as err:
        run_pty("sh", tmp_home, [(None, "echo visible-$((2))\n"), (r"never-printed", "exit\n")], timeout=2)
    assert time.monotonic() - start < 6
    assert "visible-2" in err.value.transcript
    assert "step 1" in str(err.value) and "never-printed" in str(err.value)


@pytest.mark.pty
def test_pty_large_send_to_a_busy_shell_cannot_hang(tmp_home):
    start = time.monotonic()
    with pytest.raises(PtyTimeout):
        run_pty("sh", tmp_home, [(None, "echo READY-`expr 0 + 1`\n"), (r"READY-1", "sleep 30\n"),
                                 (None, "x" * 200000), (r"never", None)], timeout=3)
    assert time.monotonic() - start < 10


@pytest.mark.pty
def test_pty_shell_exit_before_expect(tmp_home):
    with pytest.raises(PtyTimeout) as err:
        run_pty("bash", tmp_home, [(None, "exit 0\n"), (r"never", None)], timeout=10)
    assert "the shell exited" in str(err.value)


@pytest.mark.pty
def test_pty_shell_must_exit_after_script(tmp_home):
    with pytest.raises(PtyTimeout) as err:
        run_pty("bash", tmp_home, [(None, "echo x-$((1))\n"), (r"x-1", None)], timeout=2)
    assert "did not exit" in str(err.value)


def test_strip_ansi():
    raw = "\x1b[?2004h\x1b[34mblue\x1b[0m \x1b]0;title\x07text\r\nnext\rover\x07"
    assert layout.strip_ansi(raw) == "blue text\nnextover"
