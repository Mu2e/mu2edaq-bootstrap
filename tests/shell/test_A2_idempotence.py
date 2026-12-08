"""Stream A2: idempotence (DESIGN B.14 item 7; INTERFACES section 4).

PATH and MANPATH are unchanged after three re-sources of ~/.cshrc (and of ~/.login in a login
shell) and across three nested shells, interactive or not; aliases are the same after
re-sourcing; the once-per-process helpers stay once per process.
"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A2"))
import a2_helpers as a2  # noqa: E402
from helpers.layout import run_pty, run_shell  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.csh]

SNAP = "printenv PATH > ~/.a2-%(n)s.path; printenv MANPATH > ~/.a2-%(n)s.man; alias > ~/.a2-%(n)s.alias"


@pytest.fixture
def home(tmp_path):
    h = a2.a2_home(tmp_path)
    a2.write(h / ".config" / "mu2edaq" / "cluster-tools" / "mu2e_daq.yaml", "hosts: {}\n")
    return h


def _snap(home, n):
    return tuple((home / (".a2-%s.%s" % (n, k))).read_text() for k in ("path", "man", "alias"))


@pytest.mark.pty
@pytest.mark.parametrize("login", [False, True], ids=["non-login", "login"])
def test_resourcing_three_times_changes_nothing(login, home, tmp_path):
    env = a2.stub_env(tmp_path)
    again = "source ~/.cshrc; source ~/.cshrc; source ~/.cshrc"
    if login:
        again += "; source ~/.login; source ~/.login; source ~/.login"
    cmd = "; ".join([SNAP % {"n": 0}, again, SNAP % {"n": 1}])
    a2.run_interactive("tcsh", home, cmd, env=env, login=login)
    assert _snap(home, 0) == _snap(home, 1)
    assert len(a2.stub_calls(env, "session")) == 1 and len(a2.stub_calls(env, "tail")) == 1


@pytest.mark.pty
def test_three_nested_interactive_shells(home, tmp_path):
    """Each level snapshots, then starts the next interactive tcsh on the same terminal (typed
    input waits in the terminal for the nested shell). On the way back each exit is sent only
    after the parent printed a marker: tcsh discards typeahead when it takes the terminal back
    from a job (seen on EL)."""
    env = a2.stub_env(tmp_path)
    script = []
    for n in range(4):
        line = SNAP % {"n": n} + "; echo A2-SNAP-`expr %d + 1`" % n
        line += "; tcsh; echo A2-BACK-`expr %d + 0`\n" % n if n < 3 else "\n"
        script.append((None if n == 0 else r"A2-SNAP-%d\b" % n, line))
    script.append((r"A2-SNAP-4\b", "exit\n"))
    script += [(r"A2-BACK-%d\b" % n, "exit\n") for n in (2, 1, 0)]
    run_pty("tcsh", home, script, env=env, timeout=40)
    first = _snap(home, 0)
    for n in (1, 2, 3):
        assert _snap(home, n) == first, "level %d" % n
    assert len(a2.stub_calls(env, "session")) == 4, "once per process"


def test_three_nested_non_interactive_shells(home, tmp_path):
    """tcsh -c runs a script that runs a script that runs a script: each one reads ~/.cshrc."""
    env = a2.stub_env(tmp_path)
    inner = "printenv PATH; printenv MANPATH"
    a2.write(home / "n3.csh", inner + "\n")
    a2.write(home / "n2.csh", "tcsh ~/n3.csh\n")
    a2.write(home / "n1.csh", "tcsh ~/n2.csh\n")
    one = run_shell("tcsh", home, inner, env=env)
    nested = run_shell("tcsh", home, "tcsh ~/n1.csh", env=env)
    assert one.err == nested.err == ""
    assert nested.out == one.out
    assert a2.stub_calls(env) == []


def test_login_env_reapplication_is_a_no_op(home, tmp_path):
    """~/.login re-applies the ENV fragments: in a (non-interactive) login shell the result
    equals sourcing init/login.csh once more."""
    env = a2.stub_env(tmp_path)
    cmd = ("printenv PATH; printenv MANPATH; source ~/.mu2edaq/current/init/login.csh; "
           "printenv PATH; printenv MANPATH")
    res = run_shell("tcsh", home, cmd, login=True, env=env)
    base = run_shell("tcsh", a2.empty_home(tmp_path), "true", login=True, env=env)
    lines = res.out.splitlines()
    assert res.err == base.err, "nothing beyond what the system login files print (EL10 in a container)"
    assert len(lines) == 4 and lines[:2] == lines[2:]
    assert re.match(r"^%s/\.local/bin:" % re.escape(str(home)), lines[0])
