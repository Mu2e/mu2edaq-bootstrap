"""Stream A1: logins on a real terminal (tests/helpers/layout.run_pty).

* The SAFE MODE line appears exactly once; the normal login runs the session helper with the
  terminal on stdin/stderr (stdout is the code it prints) and the tail with the terminal on all
  three; the bash prompt is the legacy coloured one.
* exit in a local file is ignored with a warning, and afterwards exit works.
* Ctrl-C during a slow local file stops that command only: the login completes, the tail runs,
  no guard is left behind (re-sourcing works, exit is the builtin, the INT trap is the default).
* Ctrl-C while mu2edaq-session runs (it ignores SIGINT, like the real one) cannot discard what it
  prints: the code is still evaluated.
"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A1"))
import a1_helpers as a1  # noqa: E402
from helpers.layout import run_pty  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.pty]

HOST = {"HOSTNAME": "mu2e-a1test-01.fnal.gov"}


@pytest.fixture
def home(tmp_path):
    return a1.install(tmp_path)


def test_safe_mode_line_once_on_a_terminal(home, tmp_path):
    (home / ".mu2edaq" / "disable").write_text("")
    env = a1.stub_env(tmp_path, HOST)
    t = run_pty("bash", home, [(r"SAFE MODE \(file\)", "echo READY-$((1+1))\n"), (r"READY-2", "exit\n")],
                env=env, login=True)
    assert str(t).count("mu2edaq-dotfiles: SAFE MODE") == 1, str(t)
    assert (a1.SAFE_LINE % "file") in str(t)
    assert a1.stub_calls(env) == []


def test_login_on_a_terminal(home, tmp_path):
    env = a1.stub_env(tmp_path, HOST)
    t = run_pty("bash", home, [(r"TAIL-STUB --shell=bash --login=1", "echo READY-$((1+1))\n"),
                               (r"READY-2", "exit\n")], env=env, login=True)
    assert t.rc == 0, str(t)
    assert a1.stub_calls(env) == ["mu2edaq-session --sh --login tty=02",
                                  "mu2edaq-tail --shell=bash --login=1 tty=012"]
    # the legacy prompt: \u and \h are the real user and host (not $USER/$HOSTNAME), \W is "~"
    assert re.search(r"\[\x1b\[34m[^@\x1b]+@[^\x1b]+\x1b\[0m: \x1b\[32m~\x1b\[0m\]: ", t.raw), repr(t.raw[-300:])


def test_dash_on_a_terminal(home, tmp_path):
    env = a1.stub_env(tmp_path, dict(HOST, ENV="%s/.mu2edaq/current/init/shrc.sh" % home))
    t = run_pty("dash", home, [(r"TAIL-STUB --shell=sh --login=0", "echo READY-$((1+1))\n"),
                               (r"READY-2", "exit\n")], env=env)
    assert "[mu2etest@mu2e-a1test-01: mu2etest]: " in str(t)
    assert a1.stub_calls(env) == ["mu2edaq-session --sh tty=02", "mu2edaq-tail --shell=sh --login=0 tty=012"]


@pytest.mark.parametrize("kind", ["bash", "dash"])
def test_exit_in_a_local_file_is_ignored(kind, home, tmp_path):
    a1.local(home, "interactive.sh", "echo A1-BEFORE-EXIT\nexit 9\necho A1-AFTER-EXIT\n")
    env = a1.stub_env(tmp_path, HOST)
    if kind == "dash":
        env["ENV"] = "%s/.mu2edaq/current/init/shrc.sh" % home
    t = run_pty(kind, home, [(r"TAIL-STUB", "echo READY-$((1+1))\n"), (r"READY-2", "exit 3\n")], env=env)
    assert 'mu2edaq-dotfiles: local/interactive.sh: "exit" ignored: login files must not end the shell' in str(t)
    assert "A1-AFTER-EXIT" in str(t)
    assert t.rc == 3, "after the login, exit is exit again"


def test_ctrl_c_during_a_slow_local_file(home, tmp_path):
    # The slow command prints the marker itself (then becomes sleep), so the Ctrl-C reaches it and
    # not the shell before the command started (see run_pty).
    a1.local(home, "interactive.sh", '[ -n "${A1_SLEPT:-}" ] || { A1_SLEPT=1; '
                                     'sh -c "echo A1-SLOW-START; exec sleep 10"; echo A1-SLOW-END; }\n')
    env = a1.stub_env(tmp_path, HOST)
    probe = ('echo "R=${_mu2edaq_rc-unset} D=${_mu2edaq_drv-unset} T=$(type -t exit) I=[$(trap -p INT)]"; '
             '. ~/.bashrc; echo RS-$((2+3))\n')
    t = run_pty("bash", home, [(r"A1-SLOW-START", "\x03"), (r"TAIL-STUB", probe), (r"RS-5", "exit\n")],
                env=env, login=True, timeout=30)
    text = str(t)
    assert "A1-SLOW-END" in text, "the login continued after the interrupted command"
    assert "R=unset D=unset T=builtin I=[]" in text, text[-800:]
    assert t.secs < 9, "sleep was interrupted, not waited for"
    tails = [c for c in a1.stub_calls(env) if c.startswith("mu2edaq-tail")]
    assert len(tails) == 1, "re-sourcing does not run the tail again: %r" % tails


def test_ctrl_c_while_the_session_helper_runs(home, tmp_path):
    env = a1.stub_env(tmp_path, dict(HOST, A1_SESSION_SLEEP="2"))
    t = run_pty("bash", home, [(r"A1-SESSION-SLEEPING", "\x03"), (r"TAIL-STUB", 'echo "S=[$A1_SESSION]"\n'),
                               (r"S=\[", "exit\n")], env=env, login=True, timeout=30)
    assert "S=[login=1]" in str(t), "the helper's code was evaluated in spite of the Ctrl-C"


def test_user_int_trap_survives_a_resource(home, tmp_path):
    """The driver restores an INT trap the user had before re-sourcing ~/.bashrc."""
    env = a1.stub_env(tmp_path, HOST)
    cmds = "trap 'echo user-trap' INT; . ~/.bashrc; trap -p INT; echo TP-$((3+4))\n"
    t = run_pty("bash", home, [(r"TAIL-STUB", cmds), (r"TP-7", "exit\n")], env=env)
    assert "trap -- 'echo user-trap' SIGINT" in str(t)
